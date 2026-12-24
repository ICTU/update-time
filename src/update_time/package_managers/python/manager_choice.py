"""Which Python package manager manages a pyproject.toml, and the projects that a manager does not run for."""

from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from typing import Final
lazy from pathlib import Path

from update_time.io.filesystem import is_scanned
from update_time.io.log import Logger, NotRunCause, get_logger
from update_time.lock_files.pdm_lock import PdmLock
from update_time.lock_files.poetry_lock import PoetryLock
from update_time.lock_files.uv_lock import UvLock
from update_time.manifests.pyproject_config import PyprojectConfig, pdm_workspace_root, read, uv_workspace_root
from update_time.package_managers.manager_version import rules_out_the_update
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.lock_files.python_lock import PythonLock
lazy from update_time.manifests.python_dependency_toml import Declaration

from .marker_policy import (
    LATER_RUN_POLICY,
    MARKER_POLICY,
    UNKEPT_LOCK_POLICY,
    UNMANAGED_FILE_POLICY,
    kept_lock_policy,
)

_LOG: Final[Logger] = get_logger("pyproject.toml")

# What names the Python package manager of a pyproject.toml: its lock file, by name, and its table under
# `[tool]`, which carries the manager's name. A build backend reads its settings from the tool's table as well, so the
# lock file decides before the table, and uv's table before the others.
_LOCK_FILES: Final[frozendict[str, str]] = frozendict(
    {UvLock.file_name: "uv", PoetryLock.file_name: "poetry", PdmLock.file_name: "pdm"}
)
_MANAGERS: Final[tuple[str, ...]] = tuple(_LOCK_FILES.values())


def manager_choice(pyproject_toml: Path, config: PyprojectConfig) -> PythonManager | MarkerPolicy[Declaration] | None:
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
        return None if _rules_out_the_update_at(PythonManager.UV, root) else PythonManager.UV
    if root_config.uv.managed:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NOT_A_UV_PROJECT, UvLock.beside(root).path)
    else:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.MARKED_UNMANAGED, root)
    return UNMANAGED_FILE_POLICY


def _workspace_root_config(pyproject_toml: Path, config: PyprojectConfig) -> tuple[Path, PyprojectConfig]:
    """Return the root of the project's uv or PDM workspace and its config, the project's own where it is the root."""
    if (root := uv_workspace_root(pyproject_toml)) == pyproject_toml:
        root = pdm_workspace_root(pyproject_toml)
    return root, config if root == pyproject_toml else read(root)


def _manager_names(pyproject_toml: Path, config: PyprojectConfig) -> _ManagerNames:
    """Return what names the project's managers, without uv's lock and table where the config sets `managed = false`.

    A `[tool.uv]` or `[tool.pdm]` table that holds its build backend's settings alone does not name a manager.
    """
    managers = [manager for manager in _MANAGERS if manager != "uv" or config.uv.managed]
    lock_files = tuple(
        lock_file for lock_file in _lock_files(pyproject_toml.parent) if _LOCK_FILES[lock_file.name] in managers
    )
    tools = config.tools - config.build_backend_tables
    return _ManagerNames(lock_files=lock_files, tables=tuple(table for table in managers if table in tools))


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

        A `[tool.uv]` table among them holds more than `[tool.uv.build-backend]`. A build backend reads the others.
        """
        if self.lock_files:
            return tuple(_LOCK_FILES[lock_file.name] for lock_file in self.lock_files)
        return ("uv",) if "uv" in self.tables else self.tables


def _other_manager_choice(
    pyproject_toml: Path, config: PyprojectConfig, root: Path, names: _ManagerNames
) -> PythonManager | MarkerPolicy[Declaration] | None:
    """Return the choice where the lock files or the tables of the project's root name a manager other than uv alone.

    Where they name Poetry alone or PDM alone, that manager decides. Where they name more than one manager, they are
    warned about, whether or not the project declares a dependency. A member is pointed at its root's warning. A
    member whose workspace root lies outside the scan gets the warning itself, since the root gets none.
    """
    managers = names.managers()
    if managers == ("poetry",):
        return _poetry_choice(pyproject_toml, config)
    if managers == ("pdm",):
        return _pdm_choice(pyproject_toml, config)
    if pyproject_toml != root and is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "a package manager", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root)
    else:
        _LOG.signals_of_more_than_one_manager(pyproject_toml, names.lock_files, names.tables)
    if "uv" not in managers:
        return UNMANAGED_FILE_POLICY
    # A later run may run Poetry, which locks the dependencies in its own tables as well.
    return kept_lock_policy(None) if "poetry" in managers else LATER_RUN_POLICY


def _poetry_choice(pyproject_toml: Path, config: PyprojectConfig) -> PythonManager | MarkerPolicy[Declaration] | None:
    """Return Poetry where the project declares a dependency and has a poetry.lock of its own, or else the policy.

    It logs why Poetry does not run: the project does not declare a dependency Update-time reads, Poetry would
    write the lock, or Poetry is not on the path or older than its minimum version, which returns None.
    """
    if not (config.declares_a_dependency or config.declares_a_poetry_dependency):
        _LOG.manager_not_run(pyproject_toml, "poetry", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        return MARKER_POLICY
    if not _has_its_lock(pyproject_toml, PythonManager.POETRY, PoetryLock.beside(pyproject_toml)):
        return UNMANAGED_FILE_POLICY
    return None if rules_out_the_update(PythonManager.POETRY, pyproject_toml, _LOG) else PythonManager.POETRY


def _has_its_lock(pyproject_toml: Path, manager: PythonManager, lock: PythonLock) -> bool:
    """Return whether the manager's lock for the project exists, and log where it does not."""
    path = lock.path
    if path.is_file():
        return True
    _LOG.manager_not_run(pyproject_toml, manager, NotRunCause.NO_LOCK_FILE, path)
    return False


def _pdm_choice(pyproject_toml: Path, config: PyprojectConfig) -> PythonManager | MarkerPolicy[Declaration] | None:
    """Return PDM where the project declares a dependency and PDM locks its PDM workspace root, or else the policy.

    It logs why PDM does not run: the project does not declare a dependency, PDM would write the lock, the root lies
    outside the scan, or PDM is not on the path or older than its minimum version, which returns None.
    """
    if not config.declares_a_dependency:
        _LOG.manager_not_run(pyproject_toml, "pdm", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        return MARKER_POLICY
    root = pdm_workspace_root(pyproject_toml)
    if not _has_its_lock(pyproject_toml, PythonManager.PDM, PdmLock.beside(root)):
        return UNMANAGED_FILE_POLICY
    if not is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "pdm", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)
        return LATER_RUN_POLICY
    return None if _rules_out_the_update_at(PythonManager.PDM, root) else PythonManager.PDM


@cache
def _rules_out_the_update_at(manager: PythonManager, root: Path) -> bool:
    """Return whether the manager rules out updating the workspace, reporting why once, at its root."""
    return rules_out_the_update(manager, root, _LOG)


class PythonManager(StrEnum):
    """A Python package manager that Update-time runs for a pyproject.toml."""

    UV = "uv"
    POETRY = "poetry"
    PDM = "pdm"


def names_no_manager(pyproject_toml: Path) -> bool:
    """Return whether neither the lock files nor the tables of the project's workspace root name a package manager."""
    return not _manager_names(*_workspace_root_config(pyproject_toml, read(pyproject_toml))).managers()


def unscanned_uv_workspace_root(pyproject_toml: Path) -> Path | None:
    """Return the root of the uv workspace the project belongs to where the scan leaves that root out, or else None."""
    root, root_config = _workspace_root_config(pyproject_toml, read(pyproject_toml))
    return root if _manager_names(root, root_config).name_uv_alone and not is_scanned(root) else None
