"""Which Python package manager manages a pyproject.toml, and the projects that a manager does not run for."""

from dataclasses import dataclass
from functools import cache
from typing import Final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from update_time.io.filesystem import is_scanned
from update_time.io.log import Logger, NotRunCause, get_logger
from update_time.lock_files.uv_lock import UvLock
from update_time.manifests.pyproject_config import PyprojectConfig, read
from update_time.package_managers.manager_version import rules_out_the_update
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.manifests.python_dependency_toml import Declaration

from .marker_policy import (
    LATER_RUN_POLICY,
    MARKER_POLICY,
    UNKEPT_LOCK_POLICY,
    UNMANAGED_FILE_POLICY,
    kept_lock_policy,
)
from .pdm import PDM
from .poetry import POETRY
from .uv.lock import UV
lazy from .lock_update import LockingManager

_LOG: Final[Logger] = get_logger("pyproject.toml")

# The Python package managers that Update-time runs for a pyproject.toml.
MANAGERS: Final[tuple[LockingManager, ...]] = (UV, POETRY, PDM)


def manager_choice(pyproject_toml: Path, config: PyprojectConfig) -> LockingManager | MarkerPolicy[Declaration] | None:
    """Return the manager that runs for a pyproject.toml, or else the policy for the markers of a project left as it is.

    Where the lock files or the tables name a manager other than uv alone, the choice among the others decides.
    Elsewhere, it logs why uv does not run. Return None where the manager is not on the path or older than its
    minimum version.
    """
    root, root_config = _workspace_root_config(pyproject_toml, config)
    names = _manager_names(root, root_config)
    if names.managers() and not names.name_uv_alone:
        return _other_manager_choice(pyproject_toml, config, root, names)
    if not config.declares_a_dependency:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        return MARKER_POLICY
    if not is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)
        return LATER_RUN_POLICY if UvLock.beside(root).path.is_file() else UNKEPT_LOCK_POLICY
    if names.name_uv_alone:
        return None if _rules_out_the_update_at(UV, root) else UV
    if root_config.uv.managed:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NOT_A_UV_PROJECT, UvLock.beside(root).path)
    else:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.MARKED_UNMANAGED, root)
    return UNMANAGED_FILE_POLICY


def _workspace_root_config(pyproject_toml: Path, config: PyprojectConfig) -> tuple[Path, PyprojectConfig]:
    """Return the root of the project's workspace and its config, the project's own where it is the root.

    Where the project belongs to a workspace of more than one manager, the first of `MANAGERS` decides.
    """
    roots = (manager.workspace_root(pyproject_toml) for manager in MANAGERS)
    root = next((root for root in roots if root != pyproject_toml), pyproject_toml)
    return root, config if root == pyproject_toml else read(root)


def _manager_names(pyproject_toml: Path, config: PyprojectConfig) -> _ManagerNames:
    """Return what names the project's managers, without uv's lock and table where the config sets `managed = false`.

    A `[tool.uv]` or `[tool.pdm]` table that holds its build backend's settings alone does not name a manager.
    """
    managers = [manager for manager in MANAGERS if manager != UV or config.uv.managed]
    lock_files = {manager: manager.lock_type.beside(pyproject_toml).path for manager in managers}
    tools = config.tools - config.build_backend_tables
    return _ManagerNames(
        lock_files={manager: lock_file for manager, lock_file in lock_files.items() if lock_file.exists()},
        tables=tuple(manager for manager in managers if manager.name in tools),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class _ManagerNames:
    """The managers whose lock file sits beside a project, and the managers whose table its pyproject.toml holds."""

    lock_files: Mapping[LockingManager, Path]
    tables: tuple[LockingManager, ...]

    @property
    def name_uv_alone(self) -> bool:
        """Return whether the lock files and tables name uv, and no other manager."""
        return self.managers() == (UV,)

    def managers(self) -> tuple[LockingManager, ...]:
        """Return the managers that the lock files name, or else uv where it has a table, or else the tables' managers.

        A `[tool.uv]` table among them holds more than `[tool.uv.build-backend]`. A build backend reads the others.
        """
        return tuple(self.lock_files) or ((UV,) if UV in self.tables else self.tables)


def _other_manager_choice(
    pyproject_toml: Path, config: PyprojectConfig, root: Path, names: _ManagerNames
) -> LockingManager | MarkerPolicy[Declaration] | None:
    """Return the choice where the lock files or the tables of the project's root name a manager other than uv alone.

    Where they name one manager, that manager decides. Where they name more than one manager, they are warned about,
    whether or not the project declares a dependency. A member is pointed at its root's warning. A member whose
    workspace root lies outside the scan gets the warning itself, since the root gets none.
    """
    managers = names.managers()
    if len(managers) == 1:
        return _locking_choice(managers[0], pyproject_toml, config)
    if pyproject_toml != root and is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "a package manager", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root)
    else:
        tables = [manager.name for manager in names.tables]
        _LOG.signals_of_more_than_one_manager(pyproject_toml, tuple(names.lock_files.values()), tables)
    if UV not in managers:
        return UNMANAGED_FILE_POLICY
    # A later run may run a manager that locks the dependencies in Poetry's own tables as well.
    return kept_lock_policy(None) if any(manager.locks_poetry_tables for manager in managers) else LATER_RUN_POLICY


def _locking_choice(
    manager: LockingManager, pyproject_toml: Path, config: PyprojectConfig
) -> LockingManager | MarkerPolicy[Declaration] | None:
    """Return the manager where it has a dependency to lock and a lock beside its workspace root, or else the policy.

    It logs why the manager does not run. Return None where the manager is not on the path or older than its minimum
    version.
    """
    if not manager.locks_a_dependency_of(config):
        _LOG.manager_not_run(pyproject_toml, manager.name, NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        return MARKER_POLICY
    root = manager.workspace_root(pyproject_toml)
    lock_file = manager.lock_type.beside(root).path
    if not lock_file.is_file():
        _LOG.manager_not_run(pyproject_toml, manager.name, NotRunCause.NO_LOCK_FILE, lock_file)
        return UNMANAGED_FILE_POLICY
    if not is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, manager.name, NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)
        return LATER_RUN_POLICY
    return None if _rules_out_the_update_at(manager, root) else manager


@cache
def _rules_out_the_update_at(manager: LockingManager, root: Path) -> bool:
    """Return whether the manager rules out updating the workspace, reporting why once, at its root."""
    return rules_out_the_update(manager.name, root, _LOG)


def names_no_manager(pyproject_toml: Path) -> bool:
    """Return whether neither the lock files nor the tables of the project's workspace root name a package manager."""
    return not _manager_names(*_workspace_root_config(pyproject_toml, read(pyproject_toml))).managers()


def unscanned_uv_workspace_root(pyproject_toml: Path) -> Path | None:
    """Return the root of the uv workspace the project belongs to where the scan leaves that root out, or else None."""
    root, root_config = _workspace_root_config(pyproject_toml, read(pyproject_toml))
    return root if _manager_names(root, root_config).name_uv_alone and not is_scanned(root) else None
