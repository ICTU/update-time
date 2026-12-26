"""PDM: the commands that lock a PDM project, its cooldown, and the update of its pins."""

import sys
from dataclasses import replace
from typing import Final
lazy from collections.abc import Iterable
lazy from pathlib import Path

from update_time.lock_files.pdm_lock import PdmLock
from update_time.manifests.pyproject_config import pdm_workspace_root, read
from update_time.manifests.python_dependency_toml import PythonDependencyToml, declarations_naming_a_release
from update_time.package_managers.manager_cooldown import CooldownArguments, ManagerCooldown
from update_time.package_managers.manager_settings import ConfigKeys, UnreadableSettings
from update_time.primitives.command import Command
lazy from update_time.io.log import Logger
lazy from update_time.manifests.pyproject_toml import PyprojectToml

from .lock_update import LockBeforeUpdate, LockingManager, LockNotRead, LockResult, LockTarget, update
from .marker_policy import package_cooldown_redundancy
from .pin_cutoff import package_cutoffs

# The setting of PDM's config that holds a cutoff. PDM fails to report it where nothing sets it.
_CONFIGURED_CUTOFF: Final[ConfigKeys] = ConfigKeys(
    config_command=Command("pdm", "config"),
    keys=("strategy.exclude-newer",),
    unset="",
    unset_failure="No such config key",
)


def _update_pdm_projects(
    pyproject_tomls: Iterable[PyprojectToml], log: Logger
) -> dict[PythonDependencyToml, LockResult]:
    """Update each PDM workspace on its own, and return what the update leaves for each project.

    A project outside a workspace is its own root. A workspace with an unreadable lock is left as it is. A
    `.pdm-python` that PDM writes is removed afterwards.
    """
    workspaces: dict[Path, list[PyprojectToml]] = {}
    for pyproject_toml in pyproject_tomls:
        workspaces.setdefault(pdm_workspace_root(pyproject_toml.path), []).append(pyproject_toml)
    # PDM writes the Python it chose into a `.pdm-python` when it does not take the Python it was given.
    python_choices = [root.with_name(".pdm-python") for root in workspaces]
    absent_before = [python_choice for python_choice in python_choices if not python_choice.exists()]
    results = update([[_read_pdm_workspace(root, projects, log)] for root, projects in workspaces.items()])
    for python_choice in absent_before:
        try:
            python_choice.unlink(missing_ok=True)
        except OSError as error:
            log.file_not_removed(python_choice, error)
    return results


def _read_pdm_workspace(
    root: Path, pyproject_tomls: Iterable[PyprojectToml], log: Logger
) -> LockBeforeUpdate | LockNotRead:
    """Return the PDM workspace with the root, as it is before PDM runs, or the lock not read where it is unreadable."""
    projects = list(pyproject_tomls)
    target = LockTarget.read(PDM, ("-p", str(root.parent)), PdmLock.beside(root), log=log)
    if target is None:
        return LockNotRead(manager=PDM, files=tuple(projects), log=log)
    return LockBeforeUpdate.read(_with_cooldown(target, root, projects, log), dict.fromkeys(projects), log)


def _with_cooldown(target: LockTarget, root: Path, pyproject_tomls: Iterable[PyprojectToml], log: Logger) -> LockTarget:
    """Return what PDM locks with the run's cutoff, unless PDM's settings hold one, and with the package cutoffs.

    Where PDM's settings hold a cutoff, PDM re-resolves every package, even when it locks the files as written.
    """
    run_cutoff = _COOLDOWN.arguments_for(root, PDM.name, log).options
    declarations = declarations_naming_a_release(PDM.locked_declarations(pyproject_tomls))
    cutoffs = package_cutoffs(declarations, _duration, run_cooldown_applies=bool(run_cutoff))
    overrides = [*("--exclude-newer-override", f"{name}={cutoff}") for name, cutoff in cutoffs.by_package.items()]
    return replace(
        target,
        cooldown=CooldownArguments((*run_cutoff, *overrides)),
        locks_as_written_afresh=not run_cutoff,
        kept_packages=frozenset(cutoffs.young_pins),
    )


def _cutoff_setting(directory: Path) -> str | UnreadableSettings | None:
    """Return the setting that holds the workspace's cutoff, where one does: the root's table, or else PDM's config."""
    if "exclude-newer" in read(directory / "pyproject.toml").pdm.resolution:
        return "resolution.exclude-newer"
    return _CONFIGURED_CUTOFF.setting(directory)


def _duration(days: int) -> str:
    """Return the number of days as PDM reads a cutoff relative to now."""
    return f"{days}d"


_COOLDOWN: Final[ManagerCooldown] = ManagerCooldown(
    setting=_cutoff_setting, arguments=lambda days: CooldownArguments(("--exclude-newer", _duration(days)))
)


# A plain `pdm lock` re-resolves every package. With `--update-reuse`, PDM keeps the versions the lock records. PDM
# runs on the Python Update-time runs on, without a virtualenv, so it does not write a `.venv` into the project.
PDM: Final[LockingManager] = LockingManager(
    command=Command("pdm", "lock"),
    lock=("--update-reuse",),
    upgrade=(),
    options=("--quiet",),
    declarations=PythonDependencyToml.declarations,
    cooldown_re_resolves=True,
    cooldown_redundancy=package_cooldown_redundancy,
    environment=frozendict({"PDM_PYTHON": sys.executable, "PDM_USE_VENV": "false"}),
    lock_type=PdmLock,
    update_projects=_update_pdm_projects,
    workspace_root=pdm_workspace_root,
)
