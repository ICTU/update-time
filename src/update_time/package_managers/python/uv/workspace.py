"""A project's uv workspace: its root, its members, the dependencies it sources, and the order it is locked in."""

from dataclasses import replace
from graphlib import CycleError, TopologicalSorter
from typing import Final
lazy from collections.abc import Collection, Iterable, Mapping
lazy from pathlib import Path

from update_time.domain.name import DependencyName, normalized_python_name
from update_time.io.log import Logger, get_logger
from update_time.manifests.pyproject_config import read, uv_workspace_root
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.primitives.path import normalized_path
lazy from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml

_LOG: Final[Logger] = get_logger("pyproject.toml")


def by_workspace(pyproject_tomls: Iterable[PyprojectToml]) -> list[dict[Path, list[PyprojectToml]]]:
    """Return the projects by the pyproject.toml of the uv workspace root governing each, in groups of workspaces.

    A group holds the workspaces whose projects source each other by path in a cycle, or else one workspace. Each
    group comes after the groups whose projects its projects source by path.
    """
    workspaces: dict[Path, list[PyprojectToml]] = {}
    for pyproject_toml in pyproject_tomls:
        workspaces.setdefault(uv_workspace_root(pyproject_toml.path), []).append(pyproject_toml)
    return _ordered_workspaces(workspaces)


def _ordered_workspaces(workspaces: Mapping[Path, list[PyprojectToml]]) -> list[dict[Path, list[PyprojectToml]]]:
    """Return the workspaces in groups, each after the groups holding a project its projects source by path.

    The workspaces in a cycle of path sources form one group, in the order the scan found them in.
    """
    sourced_roots = {root: _path_sourced_roots(projects) & workspaces.keys() for root, projects in workspaces.items()}
    group_of = {root: frozenset({root}) for root in workspaces}
    while True:
        sourced_groups = {
            group: {group_of[sourced] for root in group for sourced in sourced_roots[root]} - {group}
            for group in dict.fromkeys(group_of.values())
        }
        try:
            order = list(TopologicalSorter(sourced_groups).static_order())
        except CycleError as error:
            cycle = frozenset(*group for group in error.args[1])
            _LOG.path_source_cycle(root for root in workspaces if root in cycle)
            group_of |= dict.fromkeys(cycle, cycle)
            continue
        return [{root: projects for root, projects in workspaces.items() if root in group} for group in order]


def _path_sourced_roots(projects: Iterable[PyprojectToml]) -> set[Path]:
    """Return the workspace root of each project that the projects source by path."""
    return {uv_workspace_root(path) for path in _path_sourced_by(projects)}


def _path_sourced_by(projects: Iterable[PyprojectToml]) -> set[Path]:
    """Return the pyproject.toml of each project that the projects source by path.

    uv passes over a source for a dependency that no project of the workspace declares, and so does the order.
    """
    pyproject_tomls = {*_sourcing_files(project) for project in projects}
    declared = _declared_names(map(PyprojectToml, pyproject_tomls))
    return {path for pyproject_toml in pyproject_tomls for path in _path_sourced_projects(pyproject_toml, declared)}


def _sourcing_files(file: PythonDependencyToml) -> set[Path]:
    """Return the pyproject.toml whose `[tool.uv] sources` apply to the file: its own and its workspace root's.

    A workspace member inherits the sources of the root. `uv lock --script` locks a script on its own, so a script
    does not inherit the sources of a workspace root.
    """
    if not isinstance(file, PyprojectToml):
        return set()
    return {file.path, uv_workspace_root(file.path)}


def _declared_names(files: Iterable[PythonDependencyToml]) -> set[DependencyName]:
    """Return the normalised name of each dependency that the files declare."""
    return {normalized_python_name(declaration.dependency) for file in files for declaration in file.declarations()}


def _path_sourced_projects(pyproject_toml: Path, declared: Collection[DependencyName]) -> list[Path]:
    """Return the pyproject.toml of each project the `[tool.uv] sources` of the project resolve from a path.

    A source counts where its dependency is one of the dependencies declared.
    """
    return [
        normalized_path(pyproject_toml.parent / source.path) / "pyproject.toml"
        for source in read(pyproject_toml).uv.path_sources
        if source.dependency in declared
    ]


def locked_declarations(root: Path) -> list[Declaration]:
    """Return the declarations of the projects that uv locks with the workspace root.

    Of a project outside the workspace, uv does not lock the dependency groups, nor an extra that no project requests.
    So those declarations are left out.
    """
    workspace = uv_workspace_pyproject_tomls(root)
    return [
        declaration
        for pyproject_toml in _locked_pyproject_tomls(root)
        for declaration in declarations_of(PyprojectToml(pyproject_toml))
        if pyproject_toml in workspace or not (declaration.extra or declaration.group)
    ]


def uv_workspace_pyproject_tomls(pyproject_toml: Path) -> list[Path]:
    """Return the pyproject.toml of each project in the uv workspace of the project, or the project's own alone."""
    root = uv_workspace_root(pyproject_toml)
    if (workspace := read(root).uv.workspace) is None:
        return [pyproject_toml]
    root_dir = root.parent
    members = {
        member / "pyproject.toml"
        for pattern in workspace.members
        for member in root_dir.glob(pattern)
        if (member / "pyproject.toml").exists() and workspace.includes(root_dir, member)
    }
    return [root, *sorted(members - {root})]


def _locked_pyproject_tomls(root: Path) -> list[Path]:
    """Return the pyproject.toml of each project with dependencies that uv locks with the workspace root.

    Those are the projects of the workspace, the projects they source from a path or from a workspace, and the ones
    those source in turn. A file that cannot be read, which can lie outside the scan, is left out.
    """
    projects: list[Path] = []
    found = {*uv_workspace_pyproject_tomls(root)}
    while added := sorted(path for path in found.difference(projects) if read(path).declares_a_dependency):
        projects += added
        sourcing = [PyprojectToml(path) for path in added]
        found = _path_sourced_by(sourcing) | _workspace_members_declared_by(sourcing)
    return projects


def _workspace_members_declared_by(projects: Collection[PyprojectToml]) -> set[Path]:
    """Return the pyproject.toml of each project that the projects declare as a dependency from their own workspace.

    uv refuses a dependency that has the name of a workspace member and does not take the workspace as its source. So
    the name alone tells that the member is the dependency.
    """
    declared = _declared_names(projects)
    return {
        member
        for root in {uv_workspace_root(project.path) for project in projects}
        for member in uv_workspace_pyproject_tomls(root)
        if read(member).name in declared
    }


def declarations_of(file: PythonDependencyToml) -> list[Declaration]:
    """Return the file's declarations, each uv-sourced where the file, or the root of its uv workspace, sources it."""
    inherited = frozenset().union(*(read(path).uv.sources for path in _sourcing_files(file)))
    return [
        replace(declaration, sourced=True)
        if normalized_python_name(declaration.dependency) in inherited
        else declaration
        for declaration in file.declarations()
    ]
