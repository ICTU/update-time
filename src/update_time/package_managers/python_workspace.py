"""The lookup of a Python project's workspace root."""

lazy from collections.abc import Callable
lazy from pathlib import Path

lazy from update_time.manifests.pyproject_config import WorkspaceTable


def nearest_workspace_root(pyproject_toml: Path, workspace_table: Callable[[Path], WorkspaceTable | None]) -> Path:
    """Return the pyproject.toml of the workspace root governing the project, or the project itself.

    The root is the nearest pyproject.toml, from the project's own upwards, whose workspace table includes the project.
    """
    project_dir = pyproject_toml.parent
    for ancestor in (project_dir, *project_dir.parents):
        candidate = ancestor / "pyproject.toml"
        if (workspace := workspace_table(candidate)) is not None and workspace.includes(ancestor, project_dir):
            return candidate
    return pyproject_toml
