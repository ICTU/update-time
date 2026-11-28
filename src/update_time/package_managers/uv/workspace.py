"""A project's uv workspace: its root, its members, the dependencies it sources, and the order it is locked in."""

import os
from dataclasses import replace
from graphlib import CycleError, TopologicalSorter
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from update_time.domain.dependency import normalized_python_name
from update_time.io.log import get_logger
from update_time.manifests.pyproject_config import read
from update_time.manifests.pyproject_toml import PyprojectToml

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping

    from update_time.domain.dependency import DependencyName
    from update_time.io.log import Logger
    from update_time.manifests.pyproject_config import UvWorkspace
    from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml

_LOG: Final[Logger] = get_logger("pyproject.toml")


def workspace_pyproject_tomls(pyproject_toml: Path) -> list[Path]:
    """Return the pyproject.toml of each project in the uv workspace of the project, or the project's own alone."""
    root = workspace_root(pyproject_toml)
    if (workspace := _workspace_table(root)) is None:
        return [pyproject_toml]
    root_dir = root.parent
    members = {
        member / "pyproject.toml"
        for pattern in workspace.members
        for member in root_dir.glob(pattern)
        if (member / "pyproject.toml").exists() and _workspace_includes(root_dir, workspace, member)
    }
    return [root, *sorted(members - {root})]


def workspace_root(pyproject_toml: Path) -> Path:
    """Return the pyproject.toml of the uv workspace root governing the project, or the project itself."""
    project_dir = pyproject_toml.parent
    for ancestor in (project_dir, *project_dir.parents):
        candidate = ancestor / "pyproject.toml"
        workspace = _workspace_table(candidate)
        if workspace is not None and _workspace_includes(ancestor, workspace, project_dir):
            return candidate
    return pyproject_toml


def _workspace_table(pyproject_toml: Path) -> UvWorkspace | None:
    """Return the `[tool.uv.workspace]` table of the pyproject.toml, or None if it has none or can't be read."""
    return read(pyproject_toml).uv.workspace


def _workspace_includes(root_dir: Path, workspace: UvWorkspace, project_dir: Path) -> bool:
    """Return whether the workspace rooted at `root_dir` includes the project in `project_dir`.

    uv treats the root project as a member of its own workspace, and every other project matched by a `members`
    glob and not excluded by an `exclude` glob (both relative to the root).
    """
    if project_dir == root_dir:
        return True
    # `root_dir` is always an ancestor of `project_dir` here (see `workspace_root`), so this never raises.
    relative = PurePosixPath(project_dir.relative_to(root_dir).as_posix())
    if any(relative.full_match(pattern) for pattern in workspace.exclude):
        return False
    return any(relative.full_match(pattern) for pattern in workspace.members)


def by_workspace(pyproject_tomls: Iterable[PyprojectToml]) -> list[dict[Path, list[PyprojectToml]]]:
    """Return the projects by the pyproject.toml of the uv workspace root governing each, in groups of workspaces.

    A group holds the workspaces whose projects source each other by path in a cycle, or else one workspace. Each
    group comes after the groups whose projects its projects source by path.
    """
    workspaces: dict[Path, list[PyprojectToml]] = {}
    for pyproject_toml in pyproject_tomls:
        workspaces.setdefault(workspace_root(pyproject_toml.path), []).append(pyproject_toml)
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
            cycle = frozenset(root for group in error.args[1] for root in group)
            _LOG.path_source_cycle(root for root in workspaces if root in cycle)
            group_of |= dict.fromkeys(cycle, cycle)
            continue
        return [{root: projects for root, projects in workspaces.items() if root in group} for group in order]


def _path_sourced_roots(projects: Iterable[PyprojectToml]) -> set[Path]:
    """Return the workspace root of each project that the projects source by path.

    uv passes over a source for a dependency that no project of the workspace declares, and so does the order.
    """
    pyproject_tomls = {path for project in projects for path in _sourcing_files(project)}
    declared = {
        normalized_python_name(declaration.dependency)
        for pyproject_toml in pyproject_tomls
        for declaration in PyprojectToml(pyproject_toml).declarations()
    }
    return {
        workspace_root(path)
        for pyproject_toml in pyproject_tomls
        for path in _path_sourced_projects(pyproject_toml, declared)
    }


def _sourcing_files(file: PythonDependencyToml) -> set[Path]:
    """Return the pyproject.toml whose `[tool.uv] sources` apply to the file: its own and its workspace root's.

    A workspace member inherits the sources of the root. `uv lock --script` locks a script on its own, so a script
    does not inherit the sources of a workspace root.
    """
    if not isinstance(file, PyprojectToml):
        return set()
    return {file.path, workspace_root(file.path)}


def _path_sourced_projects(pyproject_toml: Path, declared: Collection[DependencyName]) -> list[Path]:
    """Return the pyproject.toml of each project the `[tool.uv] sources` of the project resolve from a path.

    A source counts where its dependency is one of the dependencies declared.
    """
    return [
        Path(os.path.normpath(pyproject_toml.parent / source.path)) / "pyproject.toml"
        for source in read(pyproject_toml).uv.path_sources
        if source.dependency in declared
    ]


def declarations_of(file: PythonDependencyToml) -> list[Declaration]:
    """Return the file's declarations, each uv-sourced where the file, or the root of its uv workspace, sources it."""
    inherited = frozenset().union(*(read(path).uv.sources for path in _sourcing_files(file)))
    return [
        replace(declaration, uv_sourced=True)
        if normalized_python_name(declaration.dependency) in inherited
        else declaration
        for declaration in file.declarations()
    ]
