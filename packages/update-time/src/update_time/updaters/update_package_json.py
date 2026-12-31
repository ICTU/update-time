"""Find package.json files, update their dependencies with the project's Node package manager, and check them.

Check the catalogs of the pnpm-workspace.yaml and .yarnrc.yml files as well.
"""

from functools import partial
from typing import Final
lazy from collections.abc import Iterable, Mapping
lazy from pathlib import Path

from update_time.domain.file_type import PACKAGE_JSON, PNPM_WORKSPACE_YAML, YARNRC_YML
from update_time.domain.redundancy import Cause
from update_time.io.filesystem import glob_for
from update_time.io.log import FileContent, Logger, NotRunCause, get_logger
from update_time.manifests.catalogs_yaml import CatalogsYaml
from update_time.manifests.package_json import PackageJson
from update_time.package_managers.node.manager_choice import SUPPORTED_MANAGERS, ManagerChoice, manager_choice
from update_time.package_managers.node.marker_policy import MARKER_POLICY, CheckedFile
from update_time.package_managers.node.package_manager import ManagedPackageJson, PackageManager
from update_time.package_managers.node.pnpm_workspace import update_pnpm_workspace
from update_time.primitives.text import prose_list
from update_time.references.delegated import warn_about_delegated_checks
from update_time.references.marker_report import report_marker, report_markers, warn_about_redundant_directives
from update_time.sources.npmjs import SOURCE
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString
lazy from update_time.manifests.npm_declaration import Declaration
lazy from update_time.primitives.location import Location

_LOG: Final[Logger] = get_logger("package.json")

# The warnings that a package.json, or a file holding catalogs, cannot be read, naming what was looked for.
_UNREADABLE_PACKAGE_JSON: Final[partial[None]] = partial(_LOG.unreadable_file, content=FileContent.DEPENDENCY_LINES)
_UNREADABLE_CATALOGS: Final[partial[None]] = partial(_LOG.unreadable_file, content=FileContent.CATALOGS)


def _update_package_jsons() -> None:
    """Find all package.json files, update each with its package manager, and check them and the catalogs.

    pnpm also runs for a workspace root that does not hold a package.json. Where a manager would run but is not on the
    path, or too old, nothing of its workspace is checked.
    """
    unchecked_roots: set[Path] = set()
    pnpm_workspace_files = list(glob_for(PNPM_WORKSPACE_YAML))
    locked_versions: dict[Path, Mapping[DependencyName, VersionString]] = {}
    for path in pnpm_workspace_files:
        if (managed_root := update_pnpm_workspace(path)) is None:
            unchecked_roots.add(path.parent)
        else:
            locked_versions |= managed_root.locked_versions
    supported: list[CheckedFile[PackageJson]] = []
    # The run for a workspace root updates its members, so the roots go first, and a member is read as that run left it:
    for package_json in sorted(glob_for(PACKAGE_JSON), key=lambda path: len(path.parts)):
        _LOG.path(package_json)
        if (file := PackageJson.readable(package_json, _UNREADABLE_PACKAGE_JSON)) is None:
            continue
        choice = manager_choice(file)
        if (manager := SUPPORTED_MANAGERS.get(choice.name)) is None:
            _LOG.unsupported_package_manager(package_json, choice.name, prose_list(SUPPORTED_MANAGERS))
            continue
        if (managed := _managed_package_json(file, manager, choice)) is None or managed.file is None:
            unchecked_roots.add(manager.workspace_of(package_json.parent).root)
        else:
            locked_versions |= managed.locked_versions
            supported.append(_checked_package_json(managed.file, manager))
    workspace_files = _checked_workspace_files([*pnpm_workspace_files, *glob_for(YARNRC_YML)], unchecked_roots)
    _warn_about_dependencies(supported, workspace_files, locked_versions)
    _report_undeclared_references([each.file for each in supported])


def _managed_package_json(
    package_json: PackageJson, manager: PackageManager, choice: ManagerChoice
) -> ManagedPackageJson | None:
    """Return the package.json as its manager leaves it, or None where the manager cannot update it.

    The manager runs only for a package.json that declares a dependency or roots a workspace, since it writes a
    lockfile beside any package.json it runs for. It runs only where the project's files name one manager.
    """
    path = package_json.path
    if not (package_json.declares_a_dependency() or manager.roots_a_workspace(package_json)):
        _LOG.manager_not_run(path, manager.name, NotRunCause.NO_DEPENDENCIES_TO_INSTALL)
        return ManagedPackageJson(package_json)
    if choice.names_more_than_one_manager():
        _LOG.files_of_more_than_one_manager(path, choice.files)
        return ManagedPackageJson(package_json)
    return manager.update_package_json(package_json)


def _checked_package_json(package_json: PackageJson, manager: PackageManager) -> CheckedFile[PackageJson]:
    """Return the package.json to check, with the catalogs of its workspace and its links to the members."""
    checked_file = CheckedFile(package_json, MARKER_POLICY).judged_by(manager.checked_catalogs(package_json))
    return checked_file.linked_to(manager.workspace_of(package_json.path.parent).links(checked_file))


def _warn_about_dependencies(
    package_jsons: list[CheckedFile[PackageJson]],
    workspace_files: list[CheckedFile[CatalogsYaml]],
    locked_versions: Mapping[Path, Mapping[DependencyName, VersionString]],
) -> None:
    """Report the markers in the files, and warn about the dependencies at the versions the locks record."""
    catalog_versions = _catalog_versions(package_jsons, locked_versions)
    files: list[CheckedFile[PackageJson] | CheckedFile[CatalogsYaml]] = [*package_jsons, *workspace_files]
    checked_files = [
        checked_file.locked_at(
            _versions_to_check(checked_file, locked_versions.get(checked_file.file.path, {}), catalog_versions)
        )
        for checked_file in files
    ]
    for checked_file in checked_files:
        report_markers(checked_file.declarations, _LOG, checked_file.policy)
        warn_about_redundant_directives(checked_file.declarations, _LOG, checked_file.policy)
    locked_references: list[Declaration] = [*checked_file.locked_references for checked_file in checked_files]
    served = [*checked_file.registry_declarations for checked_file in checked_files]
    warn_about_delegated_checks(served, _LOG, SOURCE, locked_references=locked_references)


def _catalog_versions(
    checked_files: Iterable[CheckedFile[PackageJson]],
    locked_versions: Mapping[Path, Mapping[DependencyName, VersionString]],
) -> dict[Location, set[VersionString]]:
    """Return the versions the projects lock for each catalog entry, by the entry's location.

    An entry gets the versions of the projects whose `catalog:` dependencies take theirs from it, and none where no
    project does.
    """
    versions: dict[Location, set[VersionString]] = {}
    for checked_file in checked_files:
        for entry_reference in checked_file.catalogs.entries.values():
            versions.setdefault(entry_reference.location, set())
        project_versions = locked_versions.get(checked_file.file.path, {})
        for declaration in checked_file.declarations:
            entry = checked_file.catalogs.location_of(declaration)
            if entry is not None and declaration.declared_name in project_versions:
                versions.setdefault(entry, set()).add(project_versions[declaration.declared_name])
    return versions


def _versions_to_check(
    checked_file: CheckedFile[PackageJson] | CheckedFile[CatalogsYaml],
    project_versions: Mapping[DependencyName, VersionString],
    catalog_versions: Mapping[Location, set[VersionString]],
) -> dict[Declaration, list[VersionString]]:
    """Return the versions a lock records for each dependency without an exact pin: its project's, or its entry's."""
    return {
        declaration: versions
        for declaration in checked_file.registry_declarations
        if not declaration.current_version
        and (versions := _locked_versions_of(declaration, project_versions, catalog_versions))
    }


def _locked_versions_of(
    declaration: Declaration,
    project_versions: Mapping[DependencyName, VersionString],
    catalog_versions: Mapping[Location, set[VersionString]],
) -> list[VersionString]:
    """Return the versions locked for the catalog entry the declaration is, or else the version its project locks."""
    if (entry_versions := catalog_versions.get(declaration.location)) is not None:
        return sorted(entry_versions)
    return [project_versions[declaration.declared_name]] if declaration.declared_name in project_versions else []


def _checked_workspace_files(paths: list[Path], unchecked_roots: set[Path]) -> list[CheckedFile[CatalogsYaml]]:
    """Return each file holding catalogs outside the unchecked roots, warning about each that cannot be read."""
    files: list[CheckedFile[CatalogsYaml]] = []
    for path in paths:
        _LOG.path(path)
        if path.parent in unchecked_roots:
            continue
        if (workspace_file := CatalogsYaml.readable(path, _UNREADABLE_CATALOGS)) is not None:
            files.append(CheckedFile(workspace_file, MARKER_POLICY))
    return files


def _report_undeclared_references(files: list[PackageJson]) -> None:
    """Report the marker of each dependency that the `update-time` field names and its section does not declare."""
    for file in files:
        for reference in file.undeclared_references():
            marker = reference.marker
            report_marker(reference, _LOG, steers_the_update=False)
            if not marker.invalid_items and marker.raw:
                _LOG.redundant_directive(reference, marker.raw, Cause.UNDECLARED_DEPENDENCY)


if __name__ == "__main__":
    _update_package_jsons()
