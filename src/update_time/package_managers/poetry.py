"""Poetry: the commands that lock a Poetry project, its cooldown, its version, and the update of its pins."""

import re
from dataclasses import replace
from typing import Final
lazy from collections.abc import Iterable
lazy from pathlib import Path

from update_time.domain.cooldown import COOLDOWN
from update_time.io.process import is_installed, tool_version
from update_time.lock_files.poetry_lock import PoetryLock
from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml
from update_time.primitives.command import Command
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.io.log import Logger
lazy from update_time.manifests.pyproject_toml import PyprojectToml

from .configured_cooldown import ConfiguredCooldown, holds_a_cooldown
from .cooldown_arguments import CooldownArguments
from .lock_update import LockBeforeUpdate, LockingManager, LockTarget, update
from .manager_version import FirstVersionWithACooldown

# The setting that holds Poetry's cooldown, which Poetry reports as 0 where nothing sets it.
_COOLDOWN: Final[ConfiguredCooldown] = ConfiguredCooldown(
    config_command=Command("poetry", "config"), keys=("solver.min-release-age",), unset="0"
)
# The first version of Poetry that knows solver.min-release-age.
_FIRST_POETRY_WITH_A_COOLDOWN: Final[FirstVersionWithACooldown] = FirstVersionWithACooldown(
    "poetry", (2, 4), "poetry self update to switch to a version that can"
)
# The version Poetry reports, as `Poetry (version 2.5.3)` or, in Poetry 1.1, as `Poetry version 1.1.15`.
_VERSION: Final[re.Pattern[str]] = re.compile(r"version (?P<version>[^)\s]+)")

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


def _read_poetry_project(pyproject_toml: PyprojectToml, log: Logger) -> LockBeforeUpdate | None:
    """Return the Poetry project, as it is before Poetry runs, or None where its lock is unreadable."""
    path = pyproject_toml.path
    target = LockTarget.read(_POETRY, ("--directory", str(path.parent)), PoetryLock.beside(path), log=log)
    if target is None:
        return None
    return LockBeforeUpdate.read(_with_cooldown(target, path, log), {pyproject_toml: None}, log)


def _with_cooldown(target: LockTarget, file: Path, log: Logger) -> LockTarget:
    """Return what Poetry locks with the run's cooldown, unless Poetry's settings hold a cooldown already.

    Without Poetry on the path, Poetry is not asked. Poetry takes the cooldown in its environment, as a number of days.
    """
    if is_installed(_POETRY.name) and holds_a_cooldown(_COOLDOWN.setting(file.parent), file, _POETRY.name, log):
        return target
    return replace(
        target, cooldown=CooldownArguments(environment={"POETRY_SOLVER_MIN_RELEASE_AGE": str(COOLDOWN.get())})
    )


def poetry_can_update(pyproject_toml: Path, log: Logger) -> bool:
    """Return whether Poetry can update the pyproject.toml, warning why where it cannot.

    Without Poetry on the path, Poetry is not asked, and the update reports that Poetry is missing.
    """
    if not is_installed(_POETRY.name):
        return True
    directory = pyproject_toml.parent
    if (printed := tool_version(_POETRY.name, directory)) is None:
        return False
    version = match["version"] if (match := _VERSION.search(printed)) else printed
    return _FIRST_POETRY_WITH_A_COOLDOWN.admits(version, pyproject_toml, directory, log)
