"""Find requirements files, bump the exact pins in them, and check the requirements that pin no exact version.

A requirements file uv or pip-compile compiled is recompiled once the pins in its sources are updated.
"""

from dataclasses import replace
from typing import TYPE_CHECKING, Final

from update_time.domain.file_type import REQUIREMENTS_TXT
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.name import normalized_python_name
from update_time.domain.redundancy import Cause
from update_time.io.file import WriteResult, overwrite
from update_time.io.filesystem import glob_for
from update_time.io.log import WriteFailureConsequence, get_logger
from update_time.lock_files.compiled_requirements_txt import CompiledRequirementsTxt
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.manifests.python_dependency_toml import Declaration
from update_time.manifests.requirements_txt import EXACT_PIN_REFERENCE, LOOSE_REQUIREMENT_REFERENCE, names_an_archive
from update_time.manifests.requirements_txt_source import declarations, is_pyproject_toml
from update_time.markers.report import (
    report_marker,
    warn_about_redundant_update_directives,
    warn_about_redundant_warning_directives,
)
from update_time.package_managers.requirements_txt_files import requirements_txt_files
from update_time.references.delegated import warn_about_pinned_versions
from update_time.references.file import update_file
from update_time.references.match import matched_references
from update_time.references.resolve import latest_version, report_project_checks
from update_time.references.vulnerability import warn_about_vulnerable_dependencies, warn_about_vulnerable_references
from update_time.sources.pypi import SOURCE, project

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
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


def _check_loose_requirements(lines: list[Line], compiler: RequirementsCompiler | None) -> None:
    """Check each requirement that pins no exact version.

    Such a requirement pins no version to resolve an update for, so it takes the project checks instead. The items of
    its marker that steer the update are reported here, whether or not those checks run.
    """
    policy = _UNCOMPILED_POLICY if compiler is None else compiler.steering_policy(_UNCOMPILED_POLICY)
    for reference in matched_references(lines, LOOSE_REQUIREMENT_REFERENCE):
        # No pass before this one reads these lines, so their markers are reported here.
        report_marker(reference, _LOG, steers_the_update=policy.steers_the_update(reference))
        if names_an_archive(reference.dependency):
            continue
        warn_about_redundant_update_directives(reference, _LOG, policy)
        report_project_checks(reference, _LOG, project)


def _update_pins(requirements_txt: Path, compiler: RequirementsCompiler | None) -> None:
    """Update the exact pins in a single requirements file, and check its other requirements."""
    exact_pin = EXACT_PIN_REFERENCE
    lines = update_file(requirements_txt, exact_pin, source=SOURCE, logger=_LOG)
    _check_loose_requirements(lines, compiler)
    warn_about_vulnerable_references(lines, exact_pin, SOURCE, _LOG)


def _update_pyproject_toml_pins(pyproject_toml: PyprojectToml, updates_the_pin: Callable[[Declaration], bool]) -> None:
    """Update the exact pins in a pyproject.toml source to the newest releases, and check the versions they land on."""
    text = pyproject_toml.text()
    pins = list(filter(updates_the_pin, pyproject_toml.declarations()))
    versions: dict[Declaration, VersionString] = {}
    for declaration in pins:
        if (latest := latest_version(declaration, SOURCE, _LOG)) and latest.version != declaration.current_version:
            _LOG.new_version(declaration, latest)
            versions[declaration] = latest.version
    if (new_text := pyproject_toml.with_pinned_versions(text, versions)) != text:
        result = overwrite(pyproject_toml.path, text, new_text, _LOG, WriteFailureConsequence.REFERENCES)
        if result is not WriteResult.WRITTEN:
            versions = {}  # The pins keep the versions they held
    landed = [replace(pin, current_version=versions.get(pin, pin.current_version)) for pin in pins]
    warn_about_vulnerable_dependencies(landed, SOURCE, _LOG)


def _update_requirements_txts() -> None:
    """Find all requirements files, update the pins in them or in their sources, and recompile the compiled ones."""
    files = requirements_txt_files(glob_for(REQUIREMENTS_TXT), _LOG)
    compiler_of = files.compiler_of()
    for declaring_file in files.declaring_files:
        if is_pyproject_toml(declaring_file):
            _update_pyproject_toml_pins(PyprojectToml(declaring_file), files.updates_the_pin)
        else:
            _update_pins(declaring_file, compiler_of.get(declaring_file))
    # The requirements are read before the recompile, since the recompile can write a line above them
    declared = {declaring_file: declarations(declaring_file) for declaring_file in files.declaring_files}
    for compiler in files.compilers:
        compiler.recompile()
    _check_pinned_versions(declared, files.compiled_files, files.pins_from_missing_sources)


def _check_pinned_versions(
    declared: Mapping[Path, Sequence[Reference]],
    compiled_files: Iterable[CompiledRequirementsTxt],
    pins_from_missing_sources: Sequence[Reference],
) -> None:
    """Check the versions compiled files pin for requirements without an exact pin, and the pins of missing sources."""
    pins_of = _pins_by_source(compiled_files)
    pinned: list[Reference] = []
    for declaring_file, declarations_of_file in declared.items():
        pins = pins_of.get(declaring_file, {})
        for declaration in declarations_of_file:
            if declaration.current_version or names_an_archive(declaration.dependency):
                continue
            if isinstance(declaration, Declaration) and not declaration.names_a_release:
                continue  # A source of its own serves it, so PyPI and OSV know a different package
            if versions := pins.get(normalized_python_name(declaration.dependency)):
                pinned.extend(replace(declaration, current_version=version) for version in sorted(versions))
            elif not is_pyproject_toml(declaring_file):  # The command may leave out the extra or group declaring it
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
