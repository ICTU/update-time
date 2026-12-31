"""yarn: its commands, its cooldown, its version, its lock, and its catalogs."""

import re
from pathlib import Path
from typing import Final, NotRequired, TypedDict, cast
lazy from collections.abc import Mapping

from update_time.formats.json import json_lines, shape_problem
from update_time.io.process import parsed_output, run, run_reporting_on_stdout
from update_time.lock_files.yarn_lock import YARN_LOCK, read_lock
from update_time.manifests.catalogs_yaml import CatalogsYaml
from update_time.manifests.package_json import package_json_workspace_root
from update_time.package_managers.manager_cooldown import CooldownArguments, ManagerCooldown
from update_time.package_managers.manager_settings import UnreadableSettings
from update_time.primitives.command import Command, Result
from update_time.primitives.timestamp import MINUTES_PER_DAY
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString
lazy from update_time.lock_files.node_lock import LockedVersions

from .package_manager import (
    ManagerLock,
    PackageManager,
    catalogs_of,
)

_YARN_INFO: Final[Command] = Command("yarn", "info", "--all", "--json")
_YARNRC: Final[str] = ".yarnrc.yml"  # The file at the workspace root that holds yarn's catalogs
_YARN_CONFIG: Final[Command] = Command("yarn", "config", "--json")
# yarn colors its output wherever COLORTERM is set, even where its output goes to a pipe.
_NO_COLOR: Final[frozendict[str, str]] = frozendict({"NO_COLOR": "1"})
_YARN_COOLDOWN: Final[str] = "npmMinimalAgeGate"  # The setting that holds yarn's cooldown
_UNSET: Final[str] = "<default>"  # Where `yarn config` reports a setting that nothing sets to come from
_WORKSPACE: Final[str] = (
    "@workspace:"  # What separates a workspace's name from its path, in the line yarn reports for it
)
# A locator holds a registry version after `@npm:`. yarn gives a dependency with peer dependencies a virtual locator,
# which holds the version after `#npm:`.
_REGISTRY_VERSION: Final[re.Pattern[str]] = re.compile(r"[@#]npm:(?P<version>[^@#:]+)$")
# The locator of a built-in patch holds its version after `::version=`. yarn applies such a patch to typescript, say.
_BUILTIN_PATCH_VERSION: Final[re.Pattern[str]] = re.compile(r"#optional!builtin<.*::version=(?P<version>[^&]+)")


class _Dependency(TypedDict):
    """A dependency of a workspace, as a line of `yarn info` names it."""

    descriptor: str  # Holds the declared name and the range, as in `name@range`
    locator: str  # Says what the lock resolves the dependency to


class _Children(TypedDict, total=False):
    """What a line of `yarn info` reports about its package."""

    Dependencies: list[_Dependency]


class _Package(TypedDict):
    """A line that `yarn info` prints for a package, or for a workspace named `name@workspace:path`."""

    value: str
    children: NotRequired[_Children]


class _Setting(TypedDict):
    """A line that `yarn config` prints for a setting."""

    key: str
    source: str  # Says where the setting's value comes from


def _run_yarn(command: Command, directory: Path, environment: Mapping[str, str] | None = None) -> Result:
    """Run a yarn command without color, reporting what yarn printed where it failed."""
    return run_reporting_on_stdout(command, directory, _NO_COLOR | dict(environment or {}))


def _yarn_locked_versions(directory: Path) -> LockedVersions:
    """Return the top-level versions that `yarn info` reports in the directory, per workspace, or none it can read."""
    listing = _run_yarn(_YARN_INFO, directory)
    if not listing.succeeded:
        return {}
    return parsed_output(_YARN_INFO, listing.stdout, _yarn_projects) or {}


def _yarn_projects(listing: str) -> LockedVersions:
    """Return the top-level versions that the `yarn info` listing reports, per workspace.

    yarn reports a line per package, and names a workspace `name@workspace:path` in its line. That line names each
    dependency by its descriptor. It resolves the dependency to a locator, and leaves the dependencies out where the
    workspace declares none. The descriptor starts with the name the workspace declares, which an alias holds. A
    dependency on a workspace, a file, or a patch of the project's own resolves to a locator without a registry version.
    Raise a `ValueError` where the listing has another shape than yarn prints.
    """
    projects: LockedVersions = {}
    for line_number, value in enumerate(json_lines(listing), start=1):
        if problem := shape_problem(value, _Package):
            # Why a line of another shape than yarn prints cannot be read.
            unreadable_line: str = f"line {line_number} {problem}"
            raise ValueError(unreadable_line)
        package = cast("_Package", value)  # The check has just shown the value to have the shape
        _name, workspace, path = package["value"].partition(_WORKSPACE)
        if workspace:
            projects[Path(path)] = _workspace_versions(package, line_number)
    return projects


def _workspace_versions(workspace: _Package, line_number: int) -> dict[DependencyName, VersionString]:
    """Return the registry version of each dependency of the workspace, raising where a descriptor lacks a range."""
    versions: dict[DependencyName, VersionString] = {}
    for dependency in workspace.get("children", {}).get("Dependencies", []):
        if (name := _declared_name(descriptor := dependency["descriptor"])) is None:
            # Why a dependency whose descriptor lacks a range cannot be read.
            no_range: str = f'line {line_number} holds the descriptor "{descriptor}", which lacks a range'
            raise ValueError(no_range)
        if (version := _registry_version(dependency["locator"])) is not None:
            versions[name] = version
    return versions


def _declared_name(descriptor: str) -> str | None:
    """Return the name a descriptor, `name@range`, gives the dependency, scope included, or None where it lacks one."""
    return None if (at := descriptor.find("@", 1)) < 0 else descriptor[:at]


def _registry_version(locator: str) -> str | None:
    """Return the registry version that the locator resolves a dependency to, or None where it resolves to another."""
    match = _REGISTRY_VERSION.search(locator) or _BUILTIN_PATCH_VERSION.search(locator)
    return None if match is None else match["version"]


def _every_locked_package(locked: LockedVersions) -> tuple[DependencyName, ...] | None:
    """Return the name of each package the lock records, in any of its projects, or None where it records none."""
    return tuple(sorted({*versions for versions in locked.values()})) or None


def _yarn_cooldown_setting(directory: Path) -> str | UnreadableSettings | None:
    """Return the setting that holds yarn's cooldown where a file or the environment sets it, or why yarn cannot say."""
    try:
        sources = _setting_sources(run(_YARN_CONFIG, directory, _NO_COLOR))
    except ValueError as error:
        return UnreadableSettings(_YARN_COOLDOWN, str(error))
    return None if sources.get(_YARN_COOLDOWN, _UNSET) == _UNSET else _YARN_COOLDOWN


def _setting_sources(config: Result) -> dict[str, str]:
    """Return where each setting that `yarn config` reports comes from.

    yarn reports a line per setting, and reports an error on stdout. Raise a `ValueError` where yarn failed, or where
    a line has another shape than yarn prints.
    """
    if not config.succeeded:
        raise ValueError(config.error or "yarn failed without saying why")
    sources: dict[str, str] = {}
    for line_number, value in enumerate(json_lines(config.stdout), start=1):
        if problem := shape_problem(value, _Setting):
            # Why a line of another shape than yarn prints cannot be read.
            unreadable_line: str = f"line {line_number} {problem}"
            raise ValueError(unreadable_line)
        setting = cast("_Setting", value)  # The check has just shown the value to have the shape
        sources[setting["key"]] = setting["source"]
    return sources


YARN: Final[PackageManager] = PackageManager(
    name="yarn",
    # `-R` resolves each package named again, within the ranges the workspaces declare, and leaves the ranges as they
    # are. Without it, `yarn up` moves a package to its latest version, and rewrites the ranges. `--mode` updates the
    # lock without installing.
    update=Command("yarn", "up", "-R", "--mode=update-lockfile"),
    find_workspace_root=package_json_workspace_root,
    lock=ManagerLock(files=(YARN_LOCK,), versions=_yarn_locked_versions, read_lock=read_lock),
    workspace_file=None,
    cooldown=ManagerCooldown(
        setting=_yarn_cooldown_setting,
        arguments=lambda days: CooldownArguments(
            environment={"YARN_NPM_MINIMAL_AGE_GATE": str(days * MINUTES_PER_DAY)}
        ),
    ),
    catalogs=lambda root: catalogs_of(CatalogsYaml.readable(root / _YARNRC)),
    updated_packages=_every_locked_package,
    run_command=_run_yarn,
)
