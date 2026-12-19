"""PDM: the commands that lock a PDM project, its cooldown, its version, and the update of its pins."""

import sys
from dataclasses import replace
from typing import Final
lazy from collections.abc import Iterable
lazy from pathlib import Path

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.reference import combined_marker
from update_time.io.process import is_installed
from update_time.lock_files.pdm_lock import PdmLock
from update_time.manifests.pyproject_config import WorkspaceTable, read
from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml
from update_time.primitives.command import Command
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.io.log import Logger
lazy from update_time.manifests.pyproject_toml import PyprojectToml

from .configured_cooldown import ConfiguredCooldown, holds_a_cooldown
from .cooldown_arguments import CooldownArguments
from .lock_update import LockBeforeUpdate, LockingManager, LockTarget, update
from .manager_version import FirstVersionWithACooldown, reaches, reported_version
from .python_marker_policy import package_cooldown_redundancy
from .python_workspace import nearest_workspace_root

# A plain `pdm lock` re-resolves every package. With `--update-reuse`, PDM keeps the versions the lock records. PDM
# runs on the Python Update-time runs on, without a virtualenv, so it does not write a `.venv` into the project.
_PDM: Final[LockingManager] = LockingManager(
    command=Command("pdm", "lock"),
    lock=("--update-reuse",),
    upgrade=(),
    options=("--quiet",),
    declarations=PythonDependencyToml.declarations,
    cooldown_re_resolves=True,
    environment=frozendict({"PDM_PYTHON": sys.executable, "PDM_USE_VENV": "false"}),
)

# The first version of PDM that takes a cutoff.
FIRST_PDM_WITH_A_COOLDOWN: Final[FirstVersionWithACooldown] = FirstVersionWithACooldown(
    "pdm", (2, 21), "pdm self update to switch to a version that can"
)
# The setting of PDM's config that holds a cutoff. PDM fails to report it where nothing sets it.
_COOLDOWN: Final[ConfiguredCooldown] = ConfiguredCooldown(
    config_command=Command("pdm", "config"),
    keys=("strategy.exclude-newer",),
    unset="",
    unset_failure="No such config key",
)


def update_pdm_projects(
    pyproject_tomls: Iterable[PyprojectToml], log: Logger
) -> dict[PythonDependencyToml, MarkerPolicy[Declaration]]:
    """Update each PDM workspace on its own, and return the policy each project's markers are judged by.

    A project outside a workspace is its own root. A workspace with an unreadable lock is left as it is. A
    `.pdm-python` that PDM writes is removed afterwards.
    """
    workspaces: dict[Path, list[PyprojectToml]] = {}
    for pyproject_toml in pyproject_tomls:
        workspaces.setdefault(pdm_workspace_root(pyproject_toml.path), []).append(pyproject_toml)
    # PDM writes the Python it chose into a `.pdm-python` when it does not take the Python it was given.
    python_choices = [root.with_name(".pdm-python") for root in workspaces]
    absent_before = [python_choice for python_choice in python_choices if not python_choice.exists()]
    policies = update([[_read_pdm_workspace(root, projects, log)] for root, projects in workspaces.items()])
    for python_choice in absent_before:
        try:
            python_choice.unlink(missing_ok=True)
        except OSError as error:
            log.file_not_removed(python_choice, error)
    return policies


def pdm_workspace_root(pyproject_toml: Path) -> Path:
    """Return the pyproject.toml of the PDM workspace root governing the project, or the project itself."""
    return nearest_workspace_root(pyproject_toml, _workspace_table)


def _workspace_table(pyproject_toml: Path) -> WorkspaceTable | None:
    """Return the `[tool.pdm.workspace]` table of the pyproject.toml, or None if it has none or can't be read."""
    return read(pyproject_toml).pdm.workspace


def _read_pdm_workspace(root: Path, pyproject_tomls: Iterable[PyprojectToml], log: Logger) -> LockBeforeUpdate | None:
    """Return the PDM workspace with the root, as it is before PDM runs, or None where its lock is unreadable."""
    target = LockTarget.read(_PDM, ("-p", str(root.parent)), PdmLock.beside(root), log=log)
    if target is None:
        return None
    projects = list(pyproject_tomls)
    target = replace(target, cooldown_per_package=_takes_package_cutoffs(root))
    package_cutoffs = _package_cutoffs(projects) if target.cooldown_per_package else ()
    return LockBeforeUpdate.read(_with_cooldown(target, root, package_cutoffs, log), dict.fromkeys(projects), log)


def _takes_package_cutoffs(root: Path) -> bool:
    """Return whether the PDM that locks the workspace takes a cutoff per package, as PDM does from 2.29.1 on."""
    return (
        is_installed(_PDM.name)
        and (version := reported_version(_PDM.name, root.parent)) is not None
        and reaches(version, (2, 29, 1))
    )


def _package_cutoffs(pyproject_tomls: Iterable[PyprojectToml]) -> tuple[str, ...]:
    """Return a cutoff for each package whose markers set a cooldown, the longest where its declarations differ.

    A declaration of the package without a cooldown of its own counts with the run's cooldown. A declaration that PDM
    does not lock from PyPI, such as a build requirement, does not count.
    """
    by_package: dict[DependencyName, list[Declaration]] = {}
    for pyproject_toml in pyproject_tomls:
        for declaration in pyproject_toml.declarations():
            if package_cooldown_redundancy(declaration):
                continue
            by_package.setdefault(normalized_python_name(declaration.dependency), []).append(declaration)
    cooldowns = ((name, combined_marker(declarations, "").cooldown.value) for name, declarations in by_package.items())
    return tuple(option for name, days in cooldowns if days is not None for option in _package_cutoff(name, days))


def _package_cutoff(name: DependencyName, days: int) -> tuple[str, str]:
    """Return the option that gives PDM the cutoff of the package."""
    return "--exclude-newer-override", f"{name}={days}d"


def _with_cooldown(target: LockTarget, file: Path, package_cutoffs: tuple[str, ...], log: Logger) -> LockTarget:
    """Return what PDM locks with the run's cutoff, unless PDM's settings hold one, and with the package cutoffs.

    Where PDM's settings hold a cutoff, PDM re-resolves every package, even when it locks the files as written.
    """
    run_cutoff = _run_cutoff(file, log)
    cooldown = CooldownArguments((*run_cutoff, *package_cutoffs))
    return replace(target, cooldown=cooldown, locks_as_written_afresh=not run_cutoff)


def _run_cutoff(file: Path, log: Logger) -> tuple[str, ...]:
    """Return the run's cooldown as PDM's cutoff, or nothing where PDM's settings hold a cutoff already.

    The file's `[tool.pdm.resolution]` overrules PDM's config, which PDM is not asked about without PDM on the path.
    PDM takes the cutoff as a number of days followed by `d`.
    """
    if "exclude-newer" in read(file).pdm.resolution:
        log.project_cooldown(file, "pdm resolution.exclude-newer")
        return ()
    if is_installed(_PDM.name) and holds_a_cooldown(_COOLDOWN.setting(file.parent), file, _PDM.name, log):
        return ()
    return "--exclude-newer", f"{COOLDOWN.get()}d"
