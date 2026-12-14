"""Update a pnpm workspace that a pnpm-workspace.yaml roots."""

lazy from pathlib import Path

from update_time.io.process import is_installed

from .manager_choice import choice_in_directory
from .pnpm import PNPM


def update_pnpm_workspace(workspace_file: Path) -> None:
    """Update the pnpm workspace the file roots.

    pnpm runs only where the directory names it alone and holds a lock. Where a package.json sits at the root, the
    run for that package.json updates the workspace instead. Each member reports a pnpm that is not on the path.
    """
    directory = workspace_file.parent
    if (choice := choice_in_directory(directory)) is not None and choice.names_more_than_one_manager():
        return
    workspace = PNPM.workspace_of(directory)
    if workspace.has_a_lock() and not workspace.has_a_package_json() and is_installed(PNPM.update.executable):
        workspace.update(None)
