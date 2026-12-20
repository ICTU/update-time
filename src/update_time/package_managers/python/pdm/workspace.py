"""A project's PDM workspace: its root."""

lazy from pathlib import Path

from update_time.manifests.pyproject_config import WorkspaceTable, nearest_workspace_root, read


def pdm_workspace_root(pyproject_toml: Path) -> Path:
    """Return the pyproject.toml of the PDM workspace root governing the project, or the project itself."""
    return nearest_workspace_root(pyproject_toml, _pdm_workspace_table)


def _pdm_workspace_table(pyproject_toml: Path) -> WorkspaceTable | None:
    """Return the `[tool.pdm.workspace]` table of the pyproject.toml, or None if it has none or can't be read."""
    return read(pyproject_toml).pdm.workspace
