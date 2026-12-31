"""The requirements.txt files a run finds, sorted into plain ones, compiled ones, and the sources the run reaches."""

from dataclasses import dataclass, replace
from typing import Final
lazy from collections.abc import Callable, Iterable, Sequence
lazy from pathlib import Path

from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.redundancy import Cause
from update_time.io.file import readable_text
from update_time.io.filesystem import is_scanned
from update_time.io.log import FileContent, Logger
from update_time.lock_files.compiled_requirements_txt import (
    CompiledBy,
    CompiledRequirementsTxt,
    is_compiled,
    source_declarations,
)
from update_time.manifests.pyproject_toml import is_pyproject_toml
from update_time.package_managers.manager_version import rules_out_the_update
lazy from update_time.domain.reference import Reference
lazy from update_time.domain.version import VersionString
lazy from update_time.manifests.python_dependency_toml import Declaration

from .manager_choice import names_no_manager, unscanned_uv_workspace_root
from .pip_tools import PipCompile
from .uv.requirements_compiler import UvPipCompile
lazy from .requirements_compiler import RequirementsCompiler


def requirements_txt_files(
    paths: Iterable[Path], log: Logger, *, compiled_from: Callable[[Path], bool] | None = None
) -> _RequirementsTxtFiles:
    """Return the requirements.txt files at the paths, sorted, logging why a compiled file or a source is left as is.

    A compiled file is recompiled, and its sources checked at the versions it pins, only where the run reaches every
    source it names. A compiled file whose tool is not on the path or too old is left out, and so are its sources. So
    is a compiled file none of whose sources `compiled_from` accepts, before its tool is asked for its version.
    """
    declaring_files: dict[Path, None] = {}
    sources_left_alone: list[Path] = []
    compiled_files: list[CompiledRequirementsTxt] = []
    pins_from_missing_sources: list[Reference] = []
    for requirements_txt in set(paths):
        if (is_compiled_file := _is_compiled(requirements_txt, log)) is None:
            continue
        if not is_compiled_file:
            declaring_files[requirements_txt] = None
            continue
        compiled = CompiledRequirementsTxt.read(requirements_txt)
        if compiled_from is not None and not any(map(compiled_from, compiled.sources)):
            continue
        if _rules_out_the_recompile(compiled, log):
            sources_left_alone.extend(compiled.sources)
            continue
        sources, missing = _sources(compiled, log)
        pins_from_missing_sources.extend(compiled.pins_from(missing))
        if compiled.sources and len(sources) == len(compiled.sources):
            compiled_files.append(compiled)
        declaring_files.update(dict.fromkeys(sources))
    compilers = tuple(_compiler_for(compiled) for compiled in compiled_files if compiled.recompile_command)
    return _RequirementsTxtFiles(
        declaring_files=tuple(declaring_files),
        pyproject_tomls_without_a_manager=tuple(
            path for path in declaring_files if is_pyproject_toml(path) and names_no_manager(path)
        ),
        compiled_files=tuple(compiled_files),
        compilers=compilers,
        pyproject_tomls_left_alone=tuple(
            path for path in sources_left_alone if is_pyproject_toml(path) and names_no_manager(path)
        ),
        pins_from_missing_sources=tuple(pins_from_missing_sources),
    )


def _is_compiled(requirements_txt: Path, log: Logger) -> bool | None:
    """Return whether the requirements.txt file is compiled, or None where it cannot be read, after warning why."""
    contents = readable_text(requirements_txt, log, FileContent.DEPENDENCIES)
    return None if contents is None else is_compiled(requirements_txt, contents)


def _rules_out_the_recompile(compiled: CompiledRequirementsTxt, log: Logger) -> bool:
    """Return whether the tool that recompiles the file is not on the path or too old, and log why."""
    if not (command := compiled.recompile_command):
        return False
    return rules_out_the_update(command.executable, compiled.path, log, directory=compiled.compile_directory)


def _sources(compiled: CompiledRequirementsTxt, log: Logger) -> tuple[list[Path], list[str]]:
    """Return the sources of the compiled file the run reaches, and the names of those it misses, which it logs."""
    if not compiled.sources:
        log.compiled_file_without_a_source(compiled.path)
        return [], []
    sources, missing = [], []
    for source_name, source in zip(compiled.source_names, compiled.sources, strict=True):
        if not is_scanned(source):
            log.source_outside_the_scan(compiled.path, source)
        elif not source.is_file():
            log.source_not_found(compiled.path, source)
            missing.append(source_name)
        elif is_pyproject_toml(source) and (root := unscanned_uv_workspace_root(source)) is not None:
            log.source_workspace_root_outside_the_scan(compiled.path, source, root)
        else:
            sources.append(source)
    readable = {
        source: is_compiled_source
        for source in sources
        if (is_compiled_source := _is_compiled(source, log)) is not None
    }
    if compiled_source := next((source for source in readable if readable[source]), None):
        log.compiled_source_unsupported(compiled.path, compiled_source)
        return [], missing
    sources = list(readable)
    if sources and (reason := compiled.unrecompilable) is not None:
        log.compiled_file_left_as_it_is(compiled.path, sources, reason)
    return sources, missing


def _compiler_for(compiled: CompiledRequirementsTxt) -> RequirementsCompiler:
    """Return the tool that recompiles the file: the one its header names."""
    if compiled.compiled_by is CompiledBy.PIP_COMPILE:
        return PipCompile(compiled)
    return UvPipCompile(compiled)


@dataclass(frozen=True, slots=True, kw_only=True)
class _RequirementsTxtFiles:
    """The requirements.txt files a run finds, sorted by what the run does with each."""

    declaring_files: tuple[Path, ...]  # The run reads the requirements of these files: plain ones, and sources
    # The pyproject.toml sources that no package manager manages, whose exact pins the requirements updater writes
    pyproject_tomls_without_a_manager: tuple[Path, ...]
    compiled_files: tuple[CompiledRequirementsTxt, ...]  # Each compiled file whose sources the run reaches
    compilers: tuple[RequirementsCompiler, ...]  # One for each of those compiled files that Update-time can recompile
    # The pyproject.toml sources without a manager of a compiled file whose tool cannot run, which the run leaves alone
    pyproject_tomls_left_alone: tuple[Path, ...]
    pins_from_missing_sources: tuple[Reference, ...]  # The compiled files' pins that a missing source declares

    def source_policy(self, path: Path, policy: MarkerPolicy[Declaration]) -> MarkerPolicy[Declaration]:
        """Return the policy, with the file's markers judged as the run recompiles, updates, and checks a source."""
        if (compiler := self.compiler_of().get(path)) is not None:
            policy = compiler.steering_policy(policy)
        return replace(
            policy,
            hold_back_redundancy=lambda declaration: (
                None if self.updates_the_pin(declaration) else policy.hold_back_redundancy(declaration)
            ),
            versions_checked_elsewhere=self._checks_the_versions_of,
        )

    def compiler_of(self) -> dict[Path, RequirementsCompiler]:
        """Return the compiler of each source that a compiler recompiles a file from."""
        return {source: compiler for compiler in self.compilers for source in compiler.compiled.sources}

    def updates_the_pin(self, declaration: Declaration) -> bool:
        """Return whether the run updates the declaration's exact pin, in a pyproject.toml source it reaches."""
        return declaration.location.path in self.pyproject_tomls_without_a_manager and _is_updated_pin(declaration)

    def _checks_the_versions_of(self, declaration: Declaration) -> bool:
        """Return whether a compiled file the run checks names the file of a declaration without an exact pin."""
        sources = {*compiled.sources for compiled in self.compiled_files}
        return declaration.location.path in sources and not declaration.current_version

    def requirements_by_file(self) -> dict[Path, Sequence[Reference]]:
        """Return the requirements that the declaring files declare, read anew, by file."""
        return {path: source_declarations(path) for path in self.declaring_files}

    def pins_by_source(self) -> dict[Path, dict[DependencyName, set[VersionString]]]:
        """Return the versions the compiled files pin, read anew, by the sources they name and by package."""
        pins_of: dict[Path, dict[DependencyName, set[VersionString]]] = {}
        for compiled in self.compiled_files:
            pins = CompiledRequirementsTxt.read(compiled.path).pins
            for source in compiled.sources:
                for pin in pins:
                    pins_of.setdefault(source, {}).setdefault(normalized_python_name(pin.name), set()).add(pin.version)
        return pins_of

    def loose_requirement_policy(self, path: Path) -> MarkerPolicy[Reference]:
        """Return the policy a requirement without an exact pin in the requirements file is judged by."""
        compiler = self.compiler_of().get(path)
        return _UNCOMPILED_POLICY if compiler is None else compiler.steering_policy(_UNCOMPILED_POLICY)


def _is_updated_pin(declaration: Declaration) -> bool:
    """Return whether Update-time updates the declaration's exact pin, in a pyproject.toml source.

    A build requirement keeps its pin, and so does a declaration that PyPI does not serve.
    """
    return declaration.pins_a_version and not declaration.build_requirement and declaration.names_a_release


# Update-time leaves a requirement without an exact pin as it is where a compiler does not recompile its file. So this
# policy finds that the requirement's marker steers nothing.
_UNCOMPILED_POLICY: Final[MarkerPolicy[Reference]] = MarkerPolicy(
    hold_back_redundancy=lambda _reference: Cause.NO_VERSION_TO_UPDATE,
    bound_redundancy=lambda _reference: Cause.NO_VERSION_TO_UPDATE,
    cooldown_redundancy=lambda _reference: Cause.NO_VERSION_TO_UPDATE,
)
