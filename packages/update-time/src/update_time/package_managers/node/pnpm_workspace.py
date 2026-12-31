"""Update a pnpm workspace that a pnpm-workspace.yaml roots."""

lazy from pathlib import Path

from .manager_choice import choice_in_directory
from .package_manager import ManagedPackageJson
from .pnpm import PNPM


def update_pnpm_workspace(workspace_file: Path) -> ManagedPackageJson | None:
    """Update the pnpm workspace the file roots, and return what the update left, or None where pnpm cannot update it.

    pnpm runs only where the directory names it alone and holds a lock. Where a package.json sits at the root, the
    run for that package.json updates the workspace instead.
    """
    directory = workspace_file.parent
    if (choice := choice_in_directory(directory)) is not None and choice.names_more_than_one_manager():
        return ManagedPackageJson(None)
    workspace = PNPM.workspace_of(directory)
    if not workspace.has_a_lock() or workspace.has_a_package_json():
        return ManagedPackageJson(None)
    if not workspace.can_update():
        return None
    return workspace.update(None)
