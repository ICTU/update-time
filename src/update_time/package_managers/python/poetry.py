"""Poetry: the commands that lock a Poetry project, its cooldown, and the update of its pins."""

from dataclasses import replace
from typing import Final
lazy from collections.abc import Iterable

from update_time.lock_files.poetry_lock import PoetryLock
from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml
from update_time.package_managers.manager_cooldown import CooldownArguments, ManagerCooldown
from update_time.package_managers.manager_settings import ConfigKeys
from update_time.primitives.command import Command
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.io.log import Logger
lazy from update_time.manifests.pyproject_toml import PyprojectToml

from .lock_update import LockBeforeUpdate, LockingManager, LockNotRead, LockTarget, update

# Poetry takes the cooldown in its environment, as a number of days. It reports its setting as 0 where nothing sets it.
_COOLDOWN: Final[ManagerCooldown] = ManagerCooldown(
    setting=ConfigKeys(config_command=Command("poetry", "config"), keys=("solver.min-release-age",), unset="0").setting,
    arguments=lambda days: CooldownArguments(environment={"POETRY_SOLVER_MIN_RELEASE_AGE": str(days)}),
)

_POETRY: Final[LockingManager] = LockingManager(
    command=Command("poetry"),
    lock=("lock",),
    upgrade=("update", "--lock"),
    options=("--no-interaction", "--quiet"),
    declarations=PythonDependencyToml.declarations,
)


def update_poetry_projects(
    pyproject_tomls: Iterable[PyprojectToml], log: Logger
) -> dict[PythonDependencyToml, MarkerPolicy[Declaration]]:
    """Update each Poetry project on its own, and return the policy each project's markers are judged by.

    A project with an unreadable lock is left as it is.
    """
    return update([[_read_poetry_project(pyproject_toml, log)] for pyproject_toml in pyproject_tomls])


def _read_poetry_project(pyproject_toml: PyprojectToml, log: Logger) -> LockBeforeUpdate | LockNotRead:
    """Return the Poetry project, as it is before Poetry runs, or the lock not read where it is unreadable."""
    path = pyproject_toml.path
    target = LockTarget.read(_POETRY, ("--directory", str(path.parent)), PoetryLock.beside(path), log=log)
    if target is None:
        return LockNotRead(manager=_POETRY, files=(pyproject_toml,), log=log)
    target = replace(target, cooldown=_COOLDOWN.arguments_for(path, _POETRY.name, log))
    return LockBeforeUpdate.read(target, {pyproject_toml: None}, log)
