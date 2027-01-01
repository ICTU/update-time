"""pnpm: its commands, its cooldown setting, and how Update-time finds its workspace root, lock, and catalogs."""

import os
from functools import partial
from pathlib import Path
from typing import Final

from update_time.formats.json import JSON, is_array, is_object
from update_time.io.filesystem import nearest_path
from update_time.io.process import json_output
from update_time.lock_files.node_lock import ROOT_PROJECT, LockedVersions
from update_time.lock_files.pnpm_lock_yaml import PNPM_LOCK, PnpmLock
from update_time.manifests.catalogs_yaml import CatalogsYaml
from update_time.manifests.package_json import DEPENDENCY_SECTIONS
from update_time.package_managers.manager_cooldown import CooldownArguments, ManagerCooldown
from update_time.package_managers.manager_settings import ConfigKeys, ExemptionsKey
from update_time.primitives.command import Command
from update_time.primitives.timestamp import MINUTES_PER_DAY
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString

from .list_output import listed_versions
from .package_manager import (
    ManagerLock,
    PackageManager,
    catalogs_of,
)
from .young_pins import Exemption

_PNPM_LIST: Final[Command] = Command("pnpm", "list", "--json", "--depth=0", "--lockfile-only")

# The file that marks the root of a pnpm workspace.
_PNPM_WORKSPACE_FILE: Final[str] = "pnpm-workspace.yaml"


def _pnpm_locked_versions(directory: Path) -> LockedVersions:
    """Return the top-level versions that `pnpm list` reports in the directory, per project, or none it can read."""
    return json_output(_PNPM_LIST, directory, partial(_pnpm_projects, directory)) or {}


def _pnpm_projects(directory: Path, listed: JSON) -> LockedVersions:
    """Return the top-level versions that the output of `pnpm list` in the directory reports, per project.

    At the root of a workspace, pnpm lists each project of the workspace, naming the project's directory as its `path`.
    A project listed without one is the project in the directory. pnpm splits the dependencies of a project over
    `dependencies`, `devDependencies`, and `optionalDependencies`, unlike npm's single `dependencies` object. Raise a
    `ValueError` where the output lists a project or its dependencies other than as objects.
    """
    # Why an array of projects of another shape than pnpm prints cannot be read.
    not_objects: str = "its projects are not objects"
    listed_projects = listed if is_array(listed) else []
    if len(read := [project for project in listed_projects if is_object(project)]) < len(listed_projects):
        raise ValueError(not_objects)
    projects: LockedVersions = {}
    for project in read:
        path = project.get("path")
        listed_path = Path(os.path.relpath(path, directory.resolve())) if isinstance(path, str) else ROOT_PROJECT
        versions: dict[DependencyName, VersionString] = {}
        for section in DEPENDENCY_SECTIONS:
            versions |= listed_versions(project.get(section, {}))
        projects[listed_path] = versions
    return projects


def _pnpm_workspace_root(directory: Path) -> Path:
    """Return the nearest directory, from the directory upwards, that holds a pnpm-workspace.yaml, else the directory.

    pnpm locks a project outside a workspace in the project's own directory.
    """
    return root.parent if (root := nearest_path(directory, _PNPM_WORKSPACE_FILE)) else directory


PNPM: Final[PackageManager] = PackageManager(
    name="pnpm",
    # `-r` updates every project of the workspace, and rewrites the ranges of its catalogs, from the root. Deliberately
    # without `--latest`, which would cross the version ranges declared in package.json; without it, pnpm stays within
    # the declared ranges, like `npm update` does.
    update=Command("pnpm", "update", "-r"),
    find_workspace_root=_pnpm_workspace_root,
    lock=ManagerLock(
        files=(PNPM_LOCK,),
        versions=_pnpm_locked_versions,
        read_lock=PnpmLock.readable,
    ),
    workspace_file=_PNPM_WORKSPACE_FILE,
    cooldown=ManagerCooldown(
        setting=ConfigKeys(
            Command("pnpm", "config", "get"),
            keys=("minimumReleaseAge",),
            unset="undefined",  # Rather than pnpm's built-in default
        ).setting,
        # pnpm refuses to update a lock that holds a version younger than the cooldown, unless it trusts the lock. It
        # applies the cooldown to the versions it picks either way.
        arguments=lambda days: CooldownArguments(
            (f"--config.minimumReleaseAge={days * MINUTES_PER_DAY}", "--config.trustLockfile=true")
        ),
    ),
    catalogs=lambda root: catalogs_of(CatalogsYaml.readable(root / _PNPM_WORKSPACE_FILE)),
    exemption=Exemption(
        option="--config.minimumReleaseAgeExclude",
        takes_a_version=True,
        configured=ExemptionsKey(Command("pnpm", "config", "get", "--json"), "minimumReleaseAgeExclude"),
    ),
)
