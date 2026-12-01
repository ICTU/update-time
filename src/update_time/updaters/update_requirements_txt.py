"""Find requirements files, bump the exact pins in them, and check the requirements that pin no exact version.

A requirements file uv or pip-compile compiled is recompiled once the pins in its sources are updated.
"""

from dataclasses import replace
from typing import TYPE_CHECKING, Final

from update_time.domain.file_type import REQUIREMENTS_TXT
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.name import normalized_python_name
from update_time.domain.redundancy import Cause
from update_time.io.file import readable_text
from update_time.io.filesystem import glob_for, is_scanned
from update_time.io.log import FileContent, get_logger
from update_time.lock_files.compiled_requirements_txt import CompiledBy, CompiledRequirementsTxt, is_compiled
from update_time.manifests.requirements_txt import (
    EXACT_PIN_REFERENCE,
    LOOSE_REQUIREMENT_REFERENCE,
    declarations,
    names_an_archive,
)
from update_time.markers.report import (
    report_marker,
    warn_about_redundant_update_directives,
    warn_about_redundant_warning_directives,
)
from update_time.package_managers.pip_tools import PipCompile
from update_time.package_managers.uv.requirements_compiler import UvPipCompile
from update_time.references.delegated import warn_about_pinned_versions
from update_time.references.file import update_file
from update_time.references.match import matched_references
from update_time.references.resolve import report_project_checks
from update_time.references.vulnerability import warn_about_vulnerable_references
from update_time.sources.pypi import SOURCE, project

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from update_time.domain.name import DependencyName
    from update_time.domain.reference import Reference
    from update_time.domain.version import VersionString
    from update_time.io.log import Logger
    from update_time.package_managers.requirements_compiler import RequirementsCompiler
    from update_time.primitives.line import Line

_LOG: Final[Logger] = get_logger("requirements.txt")


# Update-time leaves a requirement without an exact pin as it is where a compiler does not recompile its file. So this
# policy finds that the requirement's marker steers nothing.
_UNCOMPILED_POLICY: Final[MarkerPolicy[Reference]] = MarkerPolicy(
    hold_back_redundancy=lambda _reference: Cause.NO_VERSION_TO_UPDATE,
    bound_redundancy=lambda _reference: Cause.NO_VERSION_TO_UPDATE,
    cooldown_redundancy=lambda _reference: Cause.NO_VERSION_TO_UPDATE,
)


def _marker_policy(compiler: RequirementsCompiler | None) -> MarkerPolicy[Reference]:
    """Return the policy for the markers of a requirement without an exact pin, in a source of the compiler, if any.

    A bound and an `ignore[update]` steer the recompile. So does a cooldown, where the compiler takes the cooldown of a
    package.
    """
    if compiler is None:
        return _UNCOMPILED_POLICY
    cooldown_reason = None if compiler.package_cooldown_option else Cause.COOLDOWN_PER_RUN
    return MarkerPolicy(
        hold_back_redundancy=lambda _reference: None,
        bound_redundancy=lambda _reference: None,
        cooldown_redundancy=lambda _reference: cooldown_reason,
    )


def _check_loose_requirements(lines: list[Line], compiler: RequirementsCompiler | None) -> None:
    """Check each requirement that pins no exact version.

    Such a requirement pins no version to resolve an update for, so it takes the project checks instead. The items of
    its marker that steer the update are reported here, whether or not those checks run.
    """
    policy = _marker_policy(compiler)
    for reference in matched_references(lines, LOOSE_REQUIREMENT_REFERENCE):
        # No pass before this one reads these lines, so their markers are reported here.
        report_marker(reference, _LOG, steers_the_update=policy.steers_the_update(reference))
        if names_an_archive(reference.dependency):
            continue
        warn_about_redundant_update_directives(reference, _LOG, policy)
        report_project_checks(reference, _LOG, project)


def _sources(compiled: CompiledRequirementsTxt) -> tuple[list[Path], list[str]]:
    """Return the sources of the compiled file the run reaches, and the names of those it misses, which it logs."""
    if not compiled.sources:
        _LOG.compiled_file_without_a_source(compiled.path)
        return [], []
    sources, missing = [], []
    for source_name, source in zip(compiled.source_names, compiled.sources, strict=True):
        if not is_scanned(source):
            _LOG.source_outside_the_scan(compiled.path, source)
        elif not source.is_file():
            _LOG.source_not_found(compiled.path, source)
            missing.append(source_name)
        else:
            sources.append(source)
    readable = {
        source: is_compiled_source for source in sources if (is_compiled_source := _is_compiled(source)) is not None
    }
    if compiled_source := next((source for source in readable if readable[source]), None):
        _LOG.compiled_source_unsupported(compiled.path, compiled_source)
        return [], missing
    sources = list(readable)
    if sources and (reason := compiled.unrecompilable) is not None:
        _LOG.compiled_file_left_as_it_is(compiled.path, sources, reason)
    return sources, missing


def _is_compiled(requirements_txt: Path) -> bool | None:
    """Return whether the requirements file is compiled, or None where it cannot be read, after warning why."""
    contents = readable_text(requirements_txt, _LOG, FileContent.DEPENDENCIES)
    return None if contents is None else is_compiled(requirements_txt, contents)


def _update_pins(requirements_txt: Path, compiler: RequirementsCompiler | None) -> None:
    """Update the exact pins in a single requirements file, and check its other requirements."""
    exact_pin = EXACT_PIN_REFERENCE
    lines = update_file(requirements_txt, exact_pin, source=SOURCE, logger=_LOG)
    _check_loose_requirements(lines, compiler)
    warn_about_vulnerable_references(lines, exact_pin, SOURCE, _LOG)


def _compiler_for(compiled: CompiledRequirementsTxt) -> RequirementsCompiler:
    """Return the tool that recompiles the file: the one its header names."""
    if compiled.compiled_by is CompiledBy.PIP_COMPILE:
        return PipCompile(compiled)
    return UvPipCompile(compiled)


def _update_requirements_txts() -> None:
    """Find all requirements files, update the pins in them or in their sources, and recompile the compiled ones.

    A compiled file is recompiled, and its sources checked at the versions it pins, only where the run reaches every
    source it names.
    """
    plain_files: dict[Path, None] = {}
    compiled_files: list[CompiledRequirementsTxt] = []
    pins_from_missing_sources: list[Reference] = []
    for requirements_txt in set(glob_for(REQUIREMENTS_TXT)):
        if (is_compiled_file := _is_compiled(requirements_txt)) is None:
            continue
        if not is_compiled_file:
            plain_files[requirements_txt] = None
            continue
        compiled = CompiledRequirementsTxt.read(requirements_txt)
        sources, missing = _sources(compiled)
        pins_from_missing_sources.extend(compiled.pins_from(missing))
        if compiled.sources and len(sources) == len(compiled.sources):
            compiled_files.append(compiled)
        plain_files.update(dict.fromkeys(sources))
    recompilable = [compiled for compiled in compiled_files if compiled.recompile_command]
    compilers = [_compiler_for(compiled) for compiled in recompilable]
    compiler_of = {source: compiler for compiler in compilers for source in compiler.compiled.sources}
    for requirements_txt in plain_files:
        _update_pins(requirements_txt, compiler_of.get(requirements_txt))
    for compiler in compilers:
        compiler.recompile()
    _check_pinned_versions(plain_files, compiled_files, pins_from_missing_sources)


def _check_pinned_versions(
    requirements_files: Iterable[Path],
    compiled_files: Iterable[CompiledRequirementsTxt],
    pins_from_missing_sources: list[Reference],
) -> None:
    """Check the versions compiled files pin for requirements without an exact pin, and the pins of missing sources."""
    pins_of = _pins_by_source(compiled_files)
    pinned: list[Reference] = []
    for requirements_file in requirements_files:
        pins = pins_of.get(requirements_file, {})
        for declaration in declarations(requirements_file):
            if declaration.current_version or names_an_archive(declaration.dependency):
                continue
            if versions := pins.get(normalized_python_name(declaration.dependency)):
                pinned.extend(replace(declaration, current_version=version) for version in sorted(versions))
            else:
                warn_about_redundant_warning_directives(declaration, _LOG, {})
    for pin in pins_from_missing_sources:
        report_project_checks(pin, _LOG, project)
    warn_about_pinned_versions([*pinned, *pins_from_missing_sources], _LOG, SOURCE)


def _pins_by_source(
    compiled_files: Iterable[CompiledRequirementsTxt],
) -> dict[Path, dict[DependencyName, set[VersionString]]]:
    """Return the versions the compiled files pin, read anew, by the sources they name and by package."""
    pins_of: dict[Path, dict[DependencyName, set[VersionString]]] = {}
    for compiled in compiled_files:
        pins = CompiledRequirementsTxt.read(compiled.path).pins
        for source in compiled.sources:
            for pin in pins:
                pins_of.setdefault(source, {}).setdefault(normalized_python_name(pin.name), set()).add(pin.version)
    return pins_of


if __name__ == "__main__":
    _update_requirements_txts()
