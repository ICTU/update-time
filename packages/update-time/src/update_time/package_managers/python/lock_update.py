"""Lock what a package manager locks, and move the exact pins of its files to the versions the lock records."""

from dataclasses import dataclass, replace
from functools import partial
from typing import Self
lazy from collections.abc import Callable, Iterable, Mapping, Sequence
lazy from pathlib import Path

from update_time.domain.dependency import DependencyVersion, PinnedDependency
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.redundancy import Cause
from update_time.domain.reference import Reference
from update_time.domain.version import PEP_440, VersionString, is_another_build
from update_time.io.log import Logger, ToolTask, WriteFailureConsequence
from update_time.io.process import run
from update_time.manifests.python_dependency_toml import (
    Declaration,
    PythonDependencyToml,
    declarations_naming_a_release,
)
from update_time.package_managers.manager_cooldown import NO_COOLDOWN, CooldownArguments
from update_time.package_managers.moved_versions import log_new_version
from update_time.primitives.command import Command
from update_time.references.marker_report import report_markers, warn_if_the_bound_is_redundant
from update_time.sources.pypi import SOURCE
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.lock_files.python_lock import PythonLock, RecordedVersions, lowest_versions, recorded_versions_of
lazy from update_time.manifests.pyproject_config import PyprojectConfig
lazy from update_time.manifests.pyproject_toml import PyprojectToml

from .marker_policy import (
    UNKEPT_LOCK_POLICY,
    current_version,
    is_narrowable,
    kept_lock_policy,
    policy_leaving_poetry_tables,
)
from .moved_versions import log_moved_versions


@dataclass(frozen=True, slots=True, kw_only=True)
class LockingManager:
    """A package manager that locks: its command, the arguments that lock as written or upgrade, and their options.

    A command names its target first, then holds the arguments, and ends in the options every command takes. The
    declarations are those of a file as the manager reads them. A manager whose cooldown makes it re-resolve every
    package locks the files as written without the cooldown. `cooldown_redundancy` gives the reason the manager does not
    obey a marker's cooldown, or None where it does. `locks_poetry_tables` says whether the manager locks the
    dependencies in Poetry's own tables. Each command runs with the variables in `environment`.

    `lock_type` is the lock the manager writes beside the `workspace_root` of a project. A manager without workspaces
    locks each project on its own.
    """

    command: Command
    lock: tuple[str, ...]
    upgrade: tuple[str, ...]
    options: tuple[str, ...]
    declarations: Callable[[PythonDependencyToml], list[Declaration]]
    lock_type: type[PythonLock]
    update_projects: Callable[[Iterable[PyprojectToml], Logger], dict[PythonDependencyToml, LockResult]]
    workspace_root: Callable[[Path], Path] = lambda pyproject_toml: pyproject_toml
    cooldown_re_resolves: bool = False
    cooldown_redundancy: Callable[[Declaration], Cause | None] = lambda _declaration: Cause.COOLDOWN_PER_RUN
    locks_poetry_tables: bool = False
    environment: Mapping[str, str] = frozendict()

    @property
    def name(self) -> str:
        """Return the manager's name: the executable its command runs."""
        return self.command.executable

    def locked_declarations(self, files: Iterable[PythonDependencyToml]) -> list[Declaration]:
        """Return the declarations of the files that the manager locks."""
        return [declaration for file in files for declaration in self.declarations(file) if self.locks(declaration)]

    def locks(self, declaration: Declaration) -> bool:
        """Return whether the manager locks the declaration, which no manager does for a build requirement."""
        return not declaration.build_requirement and (self.locks_poetry_tables or not declaration.poetry_table)

    def locks_a_dependency_of(self, config: PyprojectConfig) -> bool:
        """Return whether the config declares a dependency that the manager locks."""
        return config.declares_a_dependency or (self.locks_poetry_tables and config.declares_a_poetry_dependency)


@dataclass(frozen=True, slots=True, kw_only=True)
class LockTarget:
    """What a manager locks: the options that name it to the manager, and the lock file the manager writes for it.

    The cooldown arguments pass Update-time's cooldown to the locks that resolve versions. `locks_as_written_afresh`
    says whether the manager re-resolves every package when it locks the files as written. The exact pins of the kept
    packages are younger than the cooldown, so they stay on their version.
    """

    manager: LockingManager
    target_options: tuple[str, ...]
    lock_file: PythonLock
    lock_text: str | None
    cooldown: CooldownArguments = NO_COOLDOWN
    locks_as_written_afresh: bool = False
    kept_packages: frozenset[DependencyName] = frozenset()

    @classmethod
    def read(
        cls,
        manager: LockingManager,
        target_options: tuple[str, ...],
        lock_file: PythonLock,
        *,
        log: Logger,
    ) -> Self | None:
        """Return what the manager locks, with the text its lock holds, or None where the lock is unreadable.

        An unreadable lock is logged at error.
        """
        try:
            lock_text = lock_file.text()
        except (OSError, UnicodeDecodeError) as error:
            log.lock_not_read(lock_file.path, error)
            return None
        return cls(
            manager=manager,
            target_options=target_options,
            lock_file=lock_file,
            lock_text=lock_text,
        )

    @property
    def keeps_the_lock(self) -> bool:
        """Return whether the run keeps a lock: the one there was before the run."""
        return self.lock_text is not None

    def lock_as_written(self, files: Iterable[PythonDependencyToml], log: Logger) -> bool:
        """Lock the files as written, without a cooldown that upgrades, and return whether the manager locked."""
        return self._run(
            self.manager.lock, NO_COOLDOWN if self.manager.cooldown_re_resolves else self.cooldown, files, log
        )

    def _run(
        self,
        arguments: tuple[str, ...],
        cooldown: CooldownArguments,
        files: Iterable[PythonDependencyToml],
        log: Logger,
    ) -> bool:
        """Run the manager for the target with the arguments and the cooldown, and return whether the manager locked."""
        command = Command(*self.command, *arguments, *cooldown.options, *self.manager.options)
        if run(command, environment={**self.manager.environment, **cooldown.environment}).succeeded:
            return True
        for file in files:
            log.tool_failed(file.path, ToolTask.UPDATE, str(self.manager.command))
        return False

    @property
    def command(self) -> Command:
        """Return the manager's command, naming what it locks."""
        return Command(*self.manager.command, *self.target_options)

    def upgrade(self, files: Iterable[PythonDependencyToml], log: Logger) -> bool:
        """Upgrade the lock under the cooldown, and return whether the manager locked."""
        return self._run(self.manager.upgrade, self.cooldown, files, log)

    def lock(self, files: Iterable[PythonDependencyToml], log: Logger) -> bool:
        """Lock the files, keeping the versions the lock records, and return whether the manager locked."""
        return self._run(self.manager.lock, NO_COOLDOWN, files, log)


def update(
    groups: Sequence[Sequence[LockBeforeUpdate | LockNotRead]],
) -> dict[PythonDependencyToml, LockResult]:
    """Update what the managers lock for each group of locks, and return what the update leaves for each file.

    A manager locks the files of every lock as written before it upgrades any. So uv reads the pins of a project that
    another sources by path as the run found them, when it locks the other's files as written. The markers of a file
    whose lock is unreadable are reported as for a later run.
    """
    locks_not_read = [lock for group in groups for lock in group if isinstance(lock, LockNotRead)]
    left_for_a_later_run = {**lock.report_markers_for_a_later_run() for lock in locks_not_read}
    lock_update_groups = [
        [lock.steered_update() for lock in group if not isinstance(lock, LockNotRead)] for group in groups
    ]
    for lock_updates in lock_update_groups:
        _update_together(lock_updates)
    updated = {**lock_update.results for lock_updates in lock_update_groups for lock_update in lock_updates}
    return left_for_a_later_run | updated


@dataclass(frozen=True, slots=True, kw_only=True)
class LockNotRead:
    """What a manager would lock, where the run cannot read the lock: the files it locks."""

    manager: LockingManager
    files: tuple[PythonDependencyToml, ...]
    log: Logger

    def report_markers_for_a_later_run(self) -> dict[PythonDependencyToml, LockResult]:
        """Report the markers of the files, and return the result of each, with the policy of a later run."""
        policy = later_run_policy(self.manager)
        for file in self.files:
            report_markers(self.manager.declarations(file), self.log, policy)
        return dict.fromkeys(self.files, LockResult(self.manager, policy, None))


def later_run_policy(*managers: LockingManager) -> MarkerPolicy[Declaration]:
    """Return the policy for a project the run leaves as it is, and that one of the managers may lock in a later run.

    A directive that steers that run is not redundant. The policy judges the markers as for a kept lock, without the
    versions the lock records. So it does not report a directive that needs such a version, as a level does.
    """
    return managers_policy(kept_lock_policy(None), *managers)


def managers_policy(policy: MarkerPolicy[Declaration], *managers: LockingManager) -> MarkerPolicy[Declaration]:
    """Return the policy, adapted to what at least one of the managers supports.

    A manager can lock the dependencies in Poetry's own tables, and it can obey a marker's cooldown.
    The managers that lock a dependency give the reason its cooldown is redundant, and all of them do where none locks
    it. A reason of one manager's own goes before the reason that the cooldown applies per run.
    """

    def cooldown_redundancy(declaration: Declaration) -> Cause | None:
        locking = [manager for manager in managers if manager.locks(declaration)]
        causes = [manager.cooldown_redundancy(declaration) for manager in locking or managers]
        if None in causes:
            return None
        return next((cause for cause in causes if cause != Cause.COOLDOWN_PER_RUN), Cause.COOLDOWN_PER_RUN)

    policy = replace(policy, cooldown_redundancy=cooldown_redundancy)
    return policy if any(manager.locks_poetry_tables for manager in managers) else policy_leaving_poetry_tables(policy)


@dataclass(frozen=True, slots=True)
class LockResult:
    """What updating a lock leaves for a file: its manager, the policy for its markers, and the locked versions.

    The versions are those the lock records for each dependency of the file after the run. They are None where no
    lock remains after the run, or the run cannot read it.
    """

    manager: LockingManager
    policy: MarkerPolicy[Declaration]
    recorded_versions: RecordedVersions | None

    def versions_locked_for(self, declaration: Declaration) -> list[VersionString]:
        """Return each version the lock records for a declaration the manager locks, and none for another."""
        if not self.manager.locks(declaration):
            return []
        return recorded_versions_of(self.recorded_versions or {}, declaration.dependency)


def _update_together(lock_updates: Sequence[_LockUpdate]) -> None:
    """Move the pins of what the manager locks for each lock update, and report them.

    Several lock updates are the workspaces of projects that source each other by path. Their requirements are all
    relaxed before uv upgrades any, so each upgrade sees the others relaxed. Each lock but the last is locked once
    more, so it records the pins the others moved to after it. Where uv cannot lock one of them, they all get their
    files back.
    """
    together = len(lock_updates) > 1
    if together:
        for lock_update in lock_updates:
            lock_update.relax()
    steps = [(lock_update, lock_update.move_pins) for lock_update in lock_updates]
    steps += [(lock_update, lock_update.lock) for lock_update in lock_updates[:-1]]
    for lock_update, step in steps:
        if not step():
            if together:
                _roll_back(lock_updates, lock_update)
            return
    for lock_update in lock_updates:
        lock_update.report()


def _roll_back(lock_updates: Iterable[_LockUpdate], failed: _LockUpdate) -> None:
    """Give each lock update its files back, and report the files of each but the failed one, whose lock failed."""
    for lock_update in lock_updates:
        lock_update.roll_back()
        if lock_update is not failed:
            for path in lock_update.paths:
                lock_update.before.log.rolled_back_with_cycle(path, failed.paths)


@dataclass(frozen=True, slots=True, kw_only=True)
class LockBeforeUpdate:
    """What a manager locks, with what its members held before it ran: the pyproject.tomls it locks, or the script."""

    target: LockTarget
    members: list[_MemberBeforeUpdate]
    log: Logger

    @classmethod
    def read(
        cls, target: LockTarget, project_directories: Mapping[PythonDependencyToml, str | None], log: Logger
    ) -> Self:
        """Read each file, and the versions the lock records for its project at the directory the lock names it by."""
        members = [
            _MemberBeforeUpdate(
                file=file,
                project_directory=project_directory,
                text=file.text(),
                recorded_versions=target.lock_file.recorded_versions(project_directory),
            )
            for file, project_directory in project_directories.items()
        ]
        return cls(target=target, members=members, log=log)

    def steered_update(self) -> _LockUpdate:
        """Lock the files as written, report the markers and redundant bounds, and return the update of the pins.

        A declaration without an exact pin takes its current version from the versions locked for the files as written,
        or from the lock before the run where the manager re-resolves every package when it locks as written.
        """
        locked = self._lock_as_written()
        members = []
        for before in self.members:
            locked_as_written = self._versions_to_anchor_at(before, locked=locked)
            policy = kept_lock_policy(locked_as_written) if self.target.keeps_the_lock else UNKEPT_LOCK_POLICY
            policy = managers_policy(policy, self.target.manager)
            declarations = self.target.manager.declarations(before.file)
            report_markers(declarations, self.log, policy)
            member = _Member(
                before=before, declarations=declarations, locked_as_written=locked_as_written, policy=policy
            )
            member.warn_about_redundant_bounds(self.log)
            members.append(member)
        return _LockUpdate(before=self, members=members, lock_as_written_succeeded=locked)

    def _lock_as_written(self) -> bool:
        """Lock the files as written, and return whether the manager locked them.

        Where the manager fails to lock, each file gets an error.
        """
        return self.target.lock_as_written([member.file for member in self.members], self.log)

    def _versions_to_anchor_at(self, before: _MemberBeforeUpdate, *, locked: bool) -> RecordedVersions | None:
        """Return the versions the member's declarations without an exact pin take their current version from.

        Those are the versions the lock records before the run where the manager locked afresh. Elsewhere they are the
        versions locked for the files as written, of which there are none where the manager did not lock them.
        """
        if self.target.locks_as_written_afresh:
            return before.recorded_versions
        return self.target.lock_file.recorded_versions(before.project_directory) if locked else None


@dataclass(frozen=True, slots=True, kw_only=True)
class _MemberBeforeUpdate:
    """One of the files a manager locks, as it was before the manager ran: a pyproject.toml, or the script.

    The member holds what its file held, and every version the lock recorded for it.
    """

    file: PythonDependencyToml
    # The member's directory relative to the uv workspace root, as the uv.lock names it, or else None.
    project_directory: str | None
    text: str
    recorded_versions: RecordedVersions | None

    @property
    def locked(self) -> list[PinnedDependency] | None:
        """Return the lowest version the lock recorded for each dependency, or None where there was no lock."""
        return None if self.recorded_versions is None else lowest_versions(self.recorded_versions)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Member:
    """One of the files a manager locks, with its declarations and the policy their markers are judged by.

    The versions locked for the files as written give a declaration without an exact pin its current version.
    """

    before: _MemberBeforeUpdate
    declarations: list[Declaration]
    locked_as_written: RecordedVersions | None
    policy: MarkerPolicy[Declaration]

    @property
    def updatable_pins(self) -> list[Declaration]:
        """Return the pins Update-time moves to a locked version: those without an environment marker it may update.

        A manager can lock a package at another version for each Python. A pin without an environment marker takes
        the lowest of them. A pin with one would need the version locked for its own Pythons, which need not be lowest.
        """
        return [declaration for declaration in self.narrowable_declarations if declaration.pins_a_version]

    @property
    def narrowable_declarations(self) -> list[Declaration]:
        """Return the declarations whose requirement a bound narrows, or an `ignore[update]` keeps, in the lock."""
        bounded = self.bounded_declarations
        return [
            declaration
            for declaration in self.declarations
            if declaration in bounded or (is_narrowable(declaration) and self.policy.keeps_the_version(declaration))
        ]

    @property
    def bounded_declarations(self) -> list[Declaration]:
        """Return the declarations whose requirement a bound narrows in the lock, as the policy judges them."""
        return [declaration for declaration in self.declarations if self.policy.bound_redundancy(declaration) is None]

    @property
    def bounds(self) -> dict[Declaration, str]:
        """Return the specifier of the bound each narrowable declaration's marker sets."""
        return {declaration: self._bound_specifier(declaration) for declaration in self.narrowable_declarations}

    def _bound_specifier(self, declaration: Declaration) -> str:
        """Return the specifier of the bound the declaration's marker sets, anchored at the declaration's version.

        Where the marker holds the update back, the specifier keeps the declaration on that version, where there is one.
        """
        version = current_version(declaration, self.locked_as_written)
        if not version:
            return declaration.marker.version_bound.specifier_in_allow_form(version) or ""
        specifier = declaration.marker.update_specifier(version, declaration.max_update_level)
        return f"=={version}" if specifier is None else specifier

    def warn_about_redundant_bounds(self, log: Logger) -> None:
        """Warn about each bound that never has an effect, or blocks every update, at its declaration's version."""
        for declaration in self.bounded_declarations:
            if version := current_version(declaration, self.locked_as_written):
                warn_if_the_bound_is_redundant(replace(declaration, current_version=version), log)


@dataclass(frozen=True, slots=True, kw_only=True)
class _LockUpdate:
    """What a manager locks, as it was before the manager ran, with the members whose markers were reported.

    `lock_as_written_succeeded` says whether the manager locked the files as written.
    """

    before: LockBeforeUpdate
    members: list[_Member]
    lock_as_written_succeeded: bool

    @property
    def results(self) -> dict[PythonDependencyToml, LockResult]:
        """Return what the update leaves for each member."""
        lock_file = self.before.target.lock_file
        return {
            member.before.file: LockResult(
                self.before.target.manager,
                member.policy,
                lock_file.recorded_versions(member.before.project_directory),
            )
            for member in self.members
        }

    @property
    def paths(self) -> list[Path]:
        """Return the path of each file the manager locks."""
        return [file.path for file in self._files]

    @property
    def _files(self) -> list[PythonDependencyToml]:
        """Return the files the manager locks."""
        return [member.before.file for member in self.members]

    def move_pins(self) -> bool:
        """Move the exact pins to the locked versions, or give the files back; return whether the pins moved.

        Where the manager did not lock the files as written, nothing moves.
        """
        if not self.lock_as_written_succeeded:
            return False
        if self.before.target.keeps_the_lock:
            self.before.log.path(self.before.target.lock_file.path)
        self._report_pins_with_environment_markers()
        if not self._update_pins():
            self.roll_back()
            return False
        return True

    def _report_pins_with_environment_markers(self) -> None:
        """Log each locked pin in the files that Update-time leaves as it is, since it has an environment marker."""
        for member in self.members:
            for declaration in member.declarations:
                if (
                    declaration.pins_a_version
                    and declaration.has_environment_marker
                    and self.before.target.manager.locks(declaration)
                ):
                    self.before.log.pin_with_environment_marker_left_as_is(declaration)

    def _update_pins(self) -> bool:
        """Move the exact pins of the files to the locked versions; return whether the manager locked them."""
        if not self._upgrade():
            return False
        return self._pin_locked_versions() and (not self.before.target.keeps_the_lock or self.lock())

    def _upgrade(self, held: frozenset[Declaration] = frozenset()) -> bool:
        """Upgrade the lock with the held pins on their version, and return whether the manager locked.

        A pin locked at another build stays, and the versions locked beside that build may not install with the pin. So
        the lock is upgraded again with the pin held.
        """
        if not self.relax(held) or not self.before.target.upgrade(self._files, self.before.log):
            return False
        staying = {pin for member in self.members for pin in self._pins_without_a_locked_version(member)}
        return staying <= held or self._upgrade(held | staying)

    def relax(self, held: frozenset[Declaration] = frozenset()) -> bool:
        """Write the requirements for the manager to lock, and return whether every write succeeded.

        The bound of its declaration's marker narrows each requirement. A held pin, or a pin of a kept package, stays on
        its version.
        """
        kept_packages = self.before.target.kept_packages

        def text_to_lock(member: _Member) -> str:
            kept = {
                pin: f"=={pin.current_version}"
                for pin in member.updatable_pins
                if pin in held or normalized_python_name(pin.dependency) in kept_packages
            }
            return member.before.file.with_locked_requirements(member.before.text, member.bounds | kept)

        return self._rewrite(text_to_lock)

    def _rewrite(self, rewritten: Callable[[_Member], str]) -> bool:
        """Rewrite the text each file held before the manager ran, write it, and return whether every write succeeded.

        A file that cannot be written is logged, and the files after it are not written.
        """
        for member in self.members:
            try:
                member.before.file.write_if_changed(rewritten(member))
            except OSError as error:
                self.before.log.file_not_written(
                    member.before.file.path, error, WriteFailureConsequence.LOCKED_TOGETHER
                )
                return False
        return True

    def _pins_without_a_locked_version(self, member: _Member) -> list[Declaration]:
        """Return the member's updatable exact pins that the lock does not record a version of their build for."""
        recorded = self._recorded_versions(member)
        return [declaration for declaration in member.updatable_pins if not _locked_pin(declaration, recorded)]

    def _recorded_versions(self, member: _Member) -> RecordedVersions:
        """Return the versions the lock records for the member's project, empty for an unreadable lock."""
        return self.before.target.lock_file.recorded_versions(member.before.project_directory) or {}

    def _pin_locked_versions(self) -> bool:
        """Pin the updatable exact pins of the files to the versions the lock records."""

        def pinned(member: _Member) -> str:
            versions = {declaration: pin.version for declaration, pin in self._moved_pins(member).items()}
            return member.before.file.with_pinned_versions(member.before.text, versions)

        return self._rewrite(pinned)

    def _moved_pins(self, member: _Member) -> dict[Declaration, PinnedDependency]:
        """Return the version the lock moved each updatable exact pin of the member to.

        Where a pin spells the locked version less precisely, such as 1.0 for 1.0.0, the pin did not move.
        """
        recorded = self._recorded_versions(member)
        return {
            declaration: pin
            for declaration in member.updatable_pins
            if (pin := _locked_pin(declaration, recorded))
            and PEP_440.order(pin.version) != PEP_440.order(declaration.current_version)
        }

    def lock(self) -> bool:
        """Lock the files, keeping the versions the lock records, and return whether the manager locked."""
        return self.before.target.lock(self._files, self.before.log)

    def roll_back(self) -> None:
        """Give the lock and the files back the text they held, and log each one that cannot get it."""
        self._restore_lock()
        for member in self.members:
            self._give_back(
                member.before.file.path,
                partial(member.before.file.write_if_changed, member.before.text),
                self.before.log.file_not_restored,
            )

    def _restore_lock(self) -> None:
        """Give the lock back the text it held before the run, removing a lock that held none, and log a failure."""
        target, log = self.before.target, self.before.log
        failure = log.file_not_removed if target.lock_text is None else log.file_not_restored
        self._give_back(target.lock_file.path, partial(target.lock_file.restore, target.lock_text), failure)

    @staticmethod
    def _give_back(path: Path, restore: Callable[[], None], failure: Callable[[Path, OSError], object]) -> None:
        """Give the file at the path back its text with the restore, and log the failure where that fails."""
        try:
            restore()
        except OSError as error:
            failure(path, error)

    def report(self) -> None:
        """Report the new versions of the pins that moved.

        The reports read the versions the lock records, so the run removes a lock it created after them.
        """
        self._report_new_pins()
        self._report_moved_versions()
        if not self.before.target.keeps_the_lock:
            self._restore_lock()

    def _report_new_pins(self) -> None:
        """Log each updatable exact pin of the files that the lock moved to a new version.

        PyPI is asked for the changelog and the publication date of a version only where it serves the dependency.
        """
        log = self.before.log
        for member in self.members:
            moved_pins = self._moved_pins(member)
            served = declarations_naming_a_release(moved_pins)
            _log_new_pins({declaration: moved_pins[declaration] for declaration in served}, log)
            for declaration, pin in moved_pins.items():
                if declaration not in served:
                    log.new_version(Reference(pin.name, "", declaration.location), DependencyVersion(pin.version))

    def _report_moved_versions(self) -> None:
        """Log where the lock moved each dependency of the files without an exact pin.

        Without a lock before the run, no version is logged.
        """
        manager = self.before.target.manager
        for member in self.members:
            if member.before.locked is None:
                continue
            locked_after = self.before.target.lock_file.locked_versions(member.before.project_directory) or []
            reportable = [
                declaration
                for declaration in declarations_naming_a_release(member.declarations)
                if manager.locks(declaration)
            ]
            log_moved_versions(self.before.log, manager.name, member.before.locked, locked_after, reportable)


def _locked_pin(declaration: Declaration, recorded: RecordedVersions) -> PinnedDependency | None:
    """Return the lowest version recorded for the pin's package, leaving out other builds, or None without one."""
    package = normalized_python_name(declaration.dependency)
    for name, versions in recorded.items():
        same_build = [version for version in versions if not is_another_build(declaration.current_version, version)]
        if same_build and normalized_python_name(name) == package:
            return PinnedDependency(name, PEP_440.lowest(same_build))
    return None


def _log_new_pins(moved_pins: Mapping[Declaration, PinnedDependency], log: Logger) -> None:
    """Log each new version of the moved pins, at the declarations that pin it."""
    references: dict[PinnedDependency, list[Reference]] = {}
    for declaration, pin in moved_pins.items():
        # This message renders no version the reference is pinned to, so the reference names none.
        references.setdefault(pin, []).append(Reference(pin.name, "", declaration.location))
    for pin, pin_references in references.items():
        log_new_version(log, pin_references, pin.version, SOURCE)
