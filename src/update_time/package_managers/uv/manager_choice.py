"""Which Python package manager manages a pyproject.toml, and what happens to a project uv does not run for."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from update_time.io.filesystem import is_scanned
from update_time.io.log import NotRunCause, get_logger
from update_time.lock_files.uv_lock import UvLock
from update_time.manifests.pyproject_config import PyprojectConfig, read

from .marker_policy import MARKER_POLICY, UNMANAGED_FILE_POLICY
from .workspace import workspace_root

if TYPE_CHECKING:
    from pathlib import Path

    from update_time.domain.marker_policy import MarkerPolicy
    from update_time.io.log import Logger
    from update_time.manifests.python_dependency_toml import Declaration

_LOG: Final[Logger] = get_logger("pyproject.toml")

# What names the Python package manager of a pyproject.toml: its lock file, by name, and its table under
# `[tool]`, which carries the manager's name. A build backend reads its settings from the tool's table as well, so the
# lock file decides before the table, and uv's table before the others.
_LOCK_FILES: Final[MappingProxyType[str, str]] = MappingProxyType(
    {"uv.lock": "uv", "poetry.lock": "poetry", "pdm.lock": "pdm"}
)
_MANAGERS: Final[tuple[str, ...]] = tuple(_LOCK_FILES.values())


def policy_for_a_project_left_as_it_is(
    pyproject_toml: Path, config: PyprojectConfig
) -> MarkerPolicy[Declaration] | None:
    """Return the policy for the markers of a pyproject.toml uv does not run for, or None where it runs.

    It logs why uv does not run. A project that another manager manages, or more than one, gets its
    warning whether or not it declares a dependency.
    """
    root, root_config = _workspace_root_config(pyproject_toml, config)
    names = _manager_names(root, root_config)
    if (managers := names.managers()) and not names.name_uv_alone:
        _warn_about_the_managers(pyproject_toml, root, names)
        return MARKER_POLICY.policy_for_more_than_one_manager if len(managers) > 1 else UNMANAGED_FILE_POLICY
    if not config.declares_a_dependency:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        return MARKER_POLICY
    if not is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)
        return MARKER_POLICY.policy_for_a_workspace_root_outside_the_scan
    if names.name_uv_alone:
        return None
    if root_config.uv.managed:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NOT_A_UV_PROJECT, UvLock.beside(root).path)
    else:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.MARKED_UNMANAGED, root)
    return UNMANAGED_FILE_POLICY


def _workspace_root_config(pyproject_toml: Path, config: PyprojectConfig) -> tuple[Path, PyprojectConfig]:
    """Return the root of the project's workspace and its config, which is the project's own where it is the root."""
    root = workspace_root(pyproject_toml)
    return root, config if root == pyproject_toml else read(root)


def _manager_names(pyproject_toml: Path, config: PyprojectConfig) -> _ManagerNames:
    """Return what names the project's managers, without uv's lock and table where the config sets `managed = false`."""
    managers = [manager for manager in _MANAGERS if manager != "uv" or config.uv.managed]
    lock_files = tuple(
        lock_file for lock_file in _lock_files(pyproject_toml.parent) if _LOCK_FILES[lock_file.name] in managers
    )
    return _ManagerNames(lock_files=lock_files, tables=tuple(table for table in managers if table in config.tools))


def _lock_files(directory: Path) -> tuple[Path, ...]:
    """Return the lock file of each Python package manager that sits in the directory."""
    return tuple(lock_file for name in _LOCK_FILES if (lock_file := directory / name).exists())


@dataclass(frozen=True, slots=True, kw_only=True)
class _ManagerNames:
    """The lock files beside a project, and the tables of its pyproject.toml, that name a Python package manager."""

    lock_files: tuple[Path, ...]
    tables: tuple[str, ...]

    @property
    def name_uv_alone(self) -> bool:
        """Return whether the lock files and tables name uv, and no other manager."""
        return self.managers() == ("uv",)

    def managers(self) -> tuple[str, ...]:
        """Return the managers that the lock files name, or else uv where it has a table, or else the tables' managers.

        A `[tool.uv]` table is uv's alone, while a build backend reads the other tables as well.
        """
        if self.lock_files:
            return tuple(_LOCK_FILES[lock_file.name] for lock_file in self.lock_files)
        return ("uv",) if "uv" in self.tables else self.tables


def _warn_about_the_managers(pyproject_toml: Path, root: Path, names: _ManagerNames) -> None:
    """Warn where the lock files and tables name a manager other than uv, or more than one.

    A member is pointed at its root's warning. A member whose workspace root lies outside the scan gets the warning
    itself, since the root gets none.
    """
    if pyproject_toml != root and is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root)
    elif len(managers := names.managers()) > 1:
        _LOG.signals_of_more_than_one_manager(pyproject_toml, names.lock_files, names.tables)
    else:
        _LOG.unsupported_package_manager(pyproject_toml, managers[0], "uv")


def names_no_manager(pyproject_toml: Path) -> bool:
    """Return whether neither the lock files nor the tables of the project's workspace root name a package manager."""
    return not _manager_names(*_workspace_root_config(pyproject_toml, read(pyproject_toml))).managers()


def unscanned_uv_workspace_root(pyproject_toml: Path) -> Path | None:
    """Return the root of the uv workspace the project belongs to where the scan leaves that root out, or else None."""
    root, root_config = _workspace_root_config(pyproject_toml, read(pyproject_toml))
    return root if _manager_names(root, root_config).name_uv_alone and not is_scanned(root) else None
