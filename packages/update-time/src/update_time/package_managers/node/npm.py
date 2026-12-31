"""npm: its commands, its cooldown settings, and how Update-time reads its lock."""

import posixpath
import re
from pathlib import Path
from typing import Final

from update_time.formats.json import JSON, object_at
from update_time.io.process import json_output
from update_time.lock_files.node_lock import ROOT_PROJECT, LockedVersions
from update_time.lock_files.package_lock_json import PACKAGE_LOCK, SHRINKWRAP, PackageLock
from update_time.manifests.package_json import package_json_workspace_root
from update_time.package_managers.manager_cooldown import CooldownArguments, ManagerCooldown
from update_time.package_managers.manager_settings import ConfigKeys, ExemptionsKey
from update_time.primitives.command import Command

from .list_output import listed_dependencies, listed_versions
from .package_manager import (
    ManagerLock,
    PackageManager,
)
from .young_pins import Exemption

_COMMON_NPM_OPTIONS: Final[tuple[str, ...]] = ("--include=dev", "--silent")
_NPM_LIST: Final[Command] = Command("npm", "list", "--json", "--depth=0", *_COMMON_NPM_OPTIONS, "--package-lock-only")


def _npm_locked_versions(directory: Path) -> LockedVersions:
    """Return the top-level versions that `npm list` reports in the directory, per project, or none it can read."""
    return json_output(_NPM_LIST, directory, _npm_projects) or {}


def _npm_projects(listed: JSON) -> LockedVersions:
    """Return the top-level versions that the output of `npm list` reports, per project.

    In a workspace, npm lists each member as a dependency of the root, with the member's dependencies nested in its
    entry. The entry resolves the member to its directory, relative to the folder holding the member's link: the
    root's `node_modules`, or `node_modules/@scope` for a member named `@scope/b`. Raise a `ValueError` where the
    output does not list the dependencies as objects.
    """
    dependencies = object_at(listed, "dependencies")
    projects = {ROOT_PROJECT: listed_versions(dependencies)}
    for name, info in listed_dependencies(dependencies).items():
        if isinstance(resolved := info.get("resolved"), str) and resolved.startswith("file:"):
            link_folder = posixpath.dirname(f"node_modules/{name}")
            member = posixpath.normpath(posixpath.join(link_folder, resolved.removeprefix("file:")))
            projects[Path(member)] = listed_versions(info.get("dependencies", {}))
    return projects


NPM: Final[PackageManager] = PackageManager(
    name="npm",
    update=Command("npm", "update", "--save", *_COMMON_NPM_OPTIONS),
    find_workspace_root=package_json_workspace_root,
    lock=ManagerLock(
        files=(PACKAGE_LOCK, SHRINKWRAP),
        versions=_npm_locked_versions,
        read_lock=PackageLock.readable,
    ),
    workspace_file=None,
    cooldown=ManagerCooldown(
        setting=ConfigKeys(
            Command("npm", "config", "get"),
            # npm config keys that hold back fresh releases. If the project sets either, we leave its cooldown alone
            # (and `min-release-age` can't be combined with `before`, so a project-level `before` also means we add
            # nothing).
            keys=("min-release-age", "before"),
            unset="null",
        ).setting,
        arguments=lambda days: CooldownArguments((f"--min-release-age={days}",)),
    ),
    catalogs=None,  # npm has no catalogs
    exemption=Exemption(
        option="--min-release-age-exclude",
        takes_a_version=False,
        # npm prints the packages separated by commas.
        configured=ExemptionsKey(Command("npm", "config", "get"), "min-release-age-exclude", re.compile(r"[^,\s]+")),
    ),
)
