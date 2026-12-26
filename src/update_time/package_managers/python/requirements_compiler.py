"""Recompile a requirements file that a tool compiled, steered by the markers in its sources."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from functools import partial
from typing import ClassVar
lazy from collections.abc import Iterable, Mapping, Sequence

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.redundancy import Cause
from update_time.domain.reference import Reference, by_python_package, combined_marker, level_in_force
from update_time.domain.version import is_valid
from update_time.io.file import WriteResult, overwrite, read_text
from update_time.io.log import FileContent, Logger, ToolTask, WriteFailureConsequence, get_logger
from update_time.io.process import run
from update_time.lock_files import compiled_requirements_txt
from update_time.manifests.python_dependency_toml import Declaration
from update_time.manifests.requirements_txt_source import declarations
from update_time.primitives.command import Command
from update_time.primitives.text import line_ending
from update_time.references.marker_report import warn_if_the_bound_is_redundant
lazy from update_time.domain.dependency import PinnedDependency
lazy from update_time.domain.marker import Marker
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.lock_files.compiled_requirements_txt import CompiledRequirementsTxt

from .moved_versions import log_moved_versions
from .pin_cutoff import package_cutoffs

type _ByPackage = Mapping[DependencyName, Sequence[Reference]]


@dataclass(frozen=True)
class RequirementsCompiler(ABC):
    """A tool that recompiles a requirements file it compiled, with the option that sets its cutoff."""

    compiled: CompiledRequirementsTxt
    tool: ClassVar[str]  # The command, as the log names it
    setting: ClassVar[str]  # The tool and its cutoff option, as the log names them
    cutoff_option: ClassVar[str]
    package_cooldown_option: ClassVar[str | None]  # None for a tool that takes a cutoff for the whole run alone
    log: ClassVar[Logger] = get_logger("requirements.txt")

    def recompile(self) -> None:
        """Run the command the header records, in the directory the file was compiled in, upgrading what it may.

        Where the tool takes the cooldown of a package, the markers alone set it, in place of each package cooldown the
        header records.
        """
        if (command := self.compiled.recompile_command) and not self._recompiled(command):
            self.log.tool_failed(self.compiled.path, ToolTask.RECOMPILE, self.tool)

    def _recompiled(self, command: Command) -> bool:
        """Recompile the file with the command, and return whether the tool succeeded."""
        compiled = self.compiled
        # The cutoff of a compiled requirements file lives in its header, which a recompile rewrites. So Update-time
        # writes the managed-by comment on a line of its own at the top of the file's source instead. It recognises the
        # comment by its whole line, since a marker in a source holds `update-time` as well.
        line = self._managed_by_comment_line
        texts = {source: read_text(source) for source in compiled.sources}
        commented = any(line in text.splitlines() for text in texts.values())
        references = [*declarations(source) for source in compiled.sources]
        if option := self.package_cooldown_option:
            command = command.without_option(option)
        command, cooldown = self._managed_cutoff(command, commented=commented)
        cutoff = (self.cutoff_option, cooldown) if cooldown else ()
        run_cooldown_applies = cooldown is not None or (
            not command.has_option(self.cutoff_option) and self.settings_hold_managed_cooldown()
        )
        package_cutoffs = self._package_cutoffs(command, references, run_cooldown_applies=run_cooldown_applies)
        options = (*cutoff, *package_cutoffs, *self._upgrades(by_python_package(references)))
        result = run(Command(*command, "--quiet", *options), cwd=compiled.compile_directory)
        if not result.succeeded:
            return False
        if compiled.writes_to_standard_output and not self._write_compiled(result.stdout):
            return True
        if cooldown and not commented:
            self._write_managed_by_comment(cooldown, texts[compiled.first_source])
        self._report_moved_versions(command.executable, references)
        return True

    @property
    def _managed_by_comment_line(self) -> str:
        """Return the line in a source that says Update-time sets the cutoff the compiled file's header records."""
        cutoff = self.cutoff_option.removeprefix("--")
        return (
            f"# Update-time sets the {cutoff} in the compiled file's header; remove this line to set the {cutoff} "
            "yourself"
        )

    def _managed_cutoff(self, command: Command, *, commented: bool) -> tuple[Command, str | None]:
        """Return the command without the cutoff Update-time manages, and the cooldown to pass in its place.

        Where no source carries the managed-by comment, a cutoff the header records is the user's, and stays. Where the
        tool's settings hold a cutoff, Update-time does not pass a cooldown. Either is logged as the file's cooldown.
        """
        header_holds_users_cutoff = not commented and command.has_option(self.cutoff_option)
        if not header_holds_users_cutoff:
            command = command.without_option(self.cutoff_option)
        if header_holds_users_cutoff or self.settings_hold_cutoff(command):
            self.log.cooldown_already_set(self.compiled.path, self.setting)
            return command, None
        return command, self.duration(COOLDOWN.get())

    @abstractmethod
    def settings_hold_cutoff(self, command: Command) -> bool:
        """Return whether the tool's settings for the command hold a cutoff, from a config file or the environment."""

    @abstractmethod
    def duration(self, days: int) -> str:
        """Return the number of days as the tool reads a cutoff relative to now."""

    def settings_hold_managed_cooldown(self) -> bool:
        """Return whether the cutoff the tool's settings hold is the run's cooldown, which Update-time wrote there."""
        return False

    def _package_cutoffs(
        self, command: Command, declarations: Iterable[Reference], *, run_cooldown_applies: bool
    ) -> list[str]:
        """Return the tool's package cooldown option for each package that the run's cooldown does not suit.

        The tool does not look for the version of a pin that the command leaves out, so only the pin's marker counts.
        """
        if not (option := self.package_cooldown_option):
            return []
        compiled = [
            replace(declaration, current_version="") if _leaves_out(command, declaration) else declaration
            for declaration in declarations
            if not _is_build_requirement(declaration)
        ]
        cutoffs = package_cutoffs(compiled, self.duration, run_cooldown_applies=run_cooldown_applies)
        return [*(option, f"{name}={cutoff}") for name, cutoff in cutoffs.by_package.items()]

    def _upgrades(self, declarations: _ByPackage) -> list[str]:
        """Return an `--upgrade-package` option for each of the file's pins that its markers do not hold back.

        A pin whose version is not PEP 440 is held back with a warning, since a bound cannot be judged against it.
        """
        upgrades: list[str] = []
        for pin in self.compiled.pins:
            if not is_valid(pin.version):
                self.log.pinned_version_unreadable(self.compiled.path, pin.name, pin.version)
                continue
            for declaration in declarations.get(normalized_python_name(pin.name), ()):
                self._warn_if_the_bound_is_redundant(declaration, pin)
            if upgrade := _upgrade(pin, _marker_of(pin, declarations)):
                upgrades.extend(("--upgrade-package", upgrade))
        return upgrades

    def _warn_if_the_bound_is_redundant(self, declaration: Reference, pin: PinnedDependency) -> None:
        """Warn where the bound of a requirement without an exact pin decides nothing at the version pinned.

        The bound of an exact pin is judged where Update-time updates the pin.
        """
        if not declaration.current_version:
            warn_if_the_bound_is_redundant(replace(declaration, current_version=pin.version), self.log)

    def _write_compiled(self, text: str) -> bool:
        """Write the text the tool printed to the compiled file, and return whether the write succeeded."""
        result = overwrite(
            self.compiled.path, self.compiled.text, text, self.log, WriteFailureConsequence.COMPILED_PINS
        )
        return result is WriteResult.WRITTEN

    def _write_managed_by_comment(self, cooldown: str, text: str) -> None:
        """Write the managed-by comment above the first source's text, and report the cooldown it manages."""
        source, line = self.compiled.first_source, self._managed_by_comment_line
        new_text = f"{line}{line_ending(text)}{text}"
        if (
            overwrite(source, text, new_text, self.log, WriteFailureConsequence.COMPILED_COOLDOWN)
            is WriteResult.WRITTEN
        ):
            self.log.configured_cooldown(self.compiled.path, source, cooldown, self.setting)

    def _report_moved_versions(self, executable: str, declarations: Iterable[Reference]) -> None:
        """Report where the recompile moved a version, up or back: at each line in the sources declaring the package.

        A requirement pinning an exact version is left out, since its version moved in the source and was reported
        there. Where the compiled file cannot be read back, the report is a warning about that instead.
        """
        report = partial(self.log.unreadable_file, content=FileContent.LOCKED_VERSIONS)
        if after := compiled_requirements_txt.CompiledRequirementsTxt.readable(self.compiled.path, report):
            log_moved_versions(self.log, executable, self.compiled.pins, after.pins, declarations)

    def steering_policy[ReferenceT: Reference](self, policy: MarkerPolicy[ReferenceT]) -> MarkerPolicy[ReferenceT]:
        """Return the policy, with the markers of a requirement without an exact pin judged as steering the recompile.

        A bound, a level, and an `ignore[update]` steer the recompile. So does a cooldown, where the tool takes the
        cooldown of a package. A cooldown that the policy does not find redundant steers the lock of the source. In a
        source that a package manager locks, a redundant cooldown keeps the reason that manager gives.
        """

        def cooldown_redundancy(reference: ReferenceT) -> Cause | None:
            cause = policy.cooldown_redundancy(reference)
            if reference.current_version:
                return cause
            if self.package_cooldown_option:
                return None
            return Cause.COOLDOWN_PER_RUN if cause in {Cause.UNMANAGED_FILE, Cause.NO_VERSION_TO_UPDATE} else cause

        return replace(
            policy,
            hold_back_redundancy=lambda reference: (
                policy.hold_back_redundancy(reference) if reference.current_version else None
            ),
            bound_redundancy=lambda reference: (
                policy.bound_redundancy(reference) if reference.current_version else None
            ),
            level_redundancy=lambda reference: (
                policy.level_redundancy_of(reference) if reference.current_version else None
            ),
            cooldown_redundancy=cooldown_redundancy,
        )


def _leaves_out(command: Command, reference: Reference) -> bool:
    """Return whether an extra or a dependency group that the command does not name declares the reference.

    A command can name a group with the file declaring it, as in `--group pyproject.toml:docs`.
    """
    if not isinstance(reference, Declaration):
        return False
    if reference.extra:
        extras = map(normalized_python_name, command.option_values("--extra"))
        return not command.has_option("--all-extras") and reference.extra not in extras
    groups = (normalized_python_name(group.rpartition(":")[-1]) for group in command.option_values("--group"))
    return reference.group is not None and reference.group not in groups


def _is_build_requirement(reference: Reference) -> bool:
    """Return whether the reference is a build requirement of a pyproject.toml, which a tool does not compile."""
    return isinstance(reference, Declaration) and reference.build_requirement


def _upgrade(pin: PinnedDependency, marker: Marker) -> str:
    """Return the pin's package as `--upgrade-package` takes it, narrowed by bound and level, or "" to hold it back."""
    specifier = marker.update_specifier(pin.version, level_in_force(marker))
    return "" if specifier is None else f"{pin.name}{specifier}"


def _marker_of(pin: PinnedDependency, declarations: _ByPackage) -> Marker:
    """Return the markers of the declarations of the pin's package in the sources, combined into one."""
    return combined_marker(declarations.get(normalized_python_name(pin.name), ()), pin.version)
