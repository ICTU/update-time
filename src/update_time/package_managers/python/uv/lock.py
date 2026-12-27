"""Lock a uv workspace or a script, and move their exact pins to the versions uv locks."""

from dataclasses import replace
from typing import Final
lazy from collections.abc import Iterable, Sequence
lazy from pathlib import Path

from update_time.domain.cooldown import cooldown_cutoff
from update_time.domain.redundancy import Cause
from update_time.lock_files.compiled_requirements_txt import EXCLUDE_NEWER_OPTION
from update_time.lock_files.uv_lock import UvLock
from update_time.manifests.pyproject_config import uv_workspace_root
from update_time.manifests.pyproject_toml import PyprojectToml, declarations_of
from update_time.package_managers.manager_cooldown import CooldownArguments, ManagerCooldown
from update_time.package_managers.manager_version import rules_out_the_update
from update_time.package_managers.python.lock_update import (
    LockBeforeUpdate,
    LockingManager,
    LockNotRead,
    LockResult,
    LockTarget,
    update,
)
from update_time.package_managers.python.marker_policy import package_cooldown_redundancy
from update_time.package_managers.python.pin_cutoff import packages_pinned_undated, young_pin_cutoffs
from update_time.primitives.command import Command
lazy from update_time.domain.name import DependencyName
lazy from update_time.io.log import Logger
lazy from update_time.manifests.inline_script import InlineScript
lazy from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml

from .cooldown import (
    configure_cooldown,
    configure_package_cutoffs,
    exclude_newer_setting,
    holds_managed_cooldown,
    packages_with_a_user_cutoff,
)
from .workspace import by_workspace, locked_declarations


def _update_workspaces(pyproject_tomls: Iterable[PyprojectToml], log: Logger) -> dict[PythonDependencyToml, LockResult]:
    """Update the uv workspaces of the projects, and return what the update leaves for each project.

    Each workspace is read, and gets its cooldown, before uv locks any of them. A workspace with an unreadable lock is
    left as it is.
    """
    return update(
        [
            [_read_workspace(root, members, log) for root, members in group.items()]
            for group in by_workspace(pyproject_tomls)
        ]
    )


def _read_workspace(
    root: Path, pyproject_tomls: Iterable[PyprojectToml], log: Logger
) -> LockBeforeUpdate | LockNotRead:
    """Return the uv workspace with the root pyproject.toml, each member named by its directory relative to the root.

    A workspace with a lock gets the cooldown, and the cutoffs of young pins, in its root's config before its files are
    read, since uv reads them from there. One without gets them on uv's command line, as a script does. Return the lock
    not read where the workspace's lock is unreadable.
    """
    members = list(pyproject_tomls)
    if (target := LockTarget.read(UV, ("--directory", str(root.parent)), UvLock.beside(root), log=log)) is None:
        return LockNotRead(manager=UV, files=tuple(members), log=log)
    locked = [declaration for declaration in locked_declarations(root) if UV.locks(declaration)]
    if target.keeps_the_lock:
        target = replace(target, kept_packages=_configure_cutoffs(root, locked))
    else:
        target = _with_cutoffs(target, PyprojectToml(root), locked, log)
    project_directories: dict[PythonDependencyToml, str | None] = {
        pyproject_toml: pyproject_toml.path.parent.relative_to(root.parent).as_posix() for pyproject_toml in members
    }
    return LockBeforeUpdate.read(target, project_directories, log)


def _configure_cutoffs(root: Path, locked: Sequence[Declaration]) -> frozenset[DependencyName]:
    """Configure the cooldown and the cutoffs of young pins in the workspace root, and return the packages so pinned.

    Where the environment holds the cooldown, the cutoffs stay as they are beside the cooldown Update-time manages.
    """
    if configure_cooldown(root):
        cutoffs = _young_pin_cutoffs(PyprojectToml(root), locked)
        configure_package_cutoffs(root, cutoffs, packages_pinned_undated(locked))
        return frozenset(cutoffs)
    if not holds_managed_cooldown(root):
        configure_package_cutoffs(root, {})
    return frozenset()


def _young_pin_cutoffs(file: PythonDependencyToml, locked: Iterable[Declaration]) -> dict[DependencyName, str]:
    """Return the cutoff of each package that the declarations pin at a version younger than the cooldown.

    A package that the user gives a cutoff in the file is left out.
    """
    users = packages_with_a_user_cutoff(file)
    cutoffs = young_pin_cutoffs(locked)
    return {name: cutoff for name, cutoff in cutoffs.items() if name not in users}


def _with_cutoffs(
    target: LockTarget, file: PythonDependencyToml, locked: Iterable[Declaration], log: Logger
) -> LockTarget:
    """Return what uv locks with the cooldown as a cutoff, unless uv's settings hold an `exclude-newer` already.

    A package with a pin younger than the cooldown gets a cutoff of its own, unless the user gives it one in the file.
    """
    cooldown = ManagerCooldown(
        setting=lambda directory: exclude_newer_setting(target.command, directory),
        arguments=lambda days: CooldownArguments((EXCLUDE_NEWER_OPTION, cooldown_cutoff(days))),
    )
    arguments = cooldown.arguments_for(file.path, "uv", log)
    cutoffs = _young_pin_cutoffs(file, locked) if arguments.options else {}
    options = [*("--exclude-newer-package", f"{name}={cutoff}") for name, cutoff in cutoffs.items()]
    return replace(target, cooldown=CooldownArguments((*arguments.options, *options)), kept_packages=frozenset(cutoffs))


def updatable_scripts(scripts: Iterable[InlineScript], log: Logger) -> list[InlineScript]:
    """Return the scripts that uv is on the path for and new enough to update, and log why it is not for the others."""
    return [script for script in scripts if not rules_out_the_update(UV.name, script.path, log)]


def update_scripts(scripts: Iterable[InlineScript], log: Logger) -> dict[PythonDependencyToml, LockResult]:
    """Update each script on its own, and return what the update leaves for each script.

    A script with an unreadable lock is left as it is.
    """
    return update([[_read_script(script, log)] for script in scripts])


def _read_script(script: InlineScript, log: Logger) -> LockBeforeUpdate | LockNotRead:
    """Return the script as uv locks it on its own, before uv runs, or the lock not read where it is unreadable.

    The script gets the cooldown as a cutoff, unless uv's settings for it hold an `exclude-newer` already.
    """
    path = script.path
    target = LockTarget.read(UV, ("--script", str(path)), UvLock(path.with_name(f"{path.name}.lock")), log=log)
    if target is None:
        return LockNotRead(manager=UV, files=(script,), log=log)
    return LockBeforeUpdate.read(
        _with_cutoffs(target, script, UV.locked_declarations([script]), log), {script: None}, log
    )


UV: Final[LockingManager] = LockingManager(
    command=Command("uv", "lock"),
    lock=(),
    upgrade=("--upgrade",),
    options=("--quiet", "--no-progress"),
    declarations=declarations_of,
    lock_type=UvLock,
    update_projects=_update_workspaces,
    workspace_root=uv_workspace_root,
    cooldown_redundancy=lambda declaration: (
        package_cooldown_redundancy(declaration) or Cause.UV_PACKAGE_COOLDOWN_SETTING
    ),
)
