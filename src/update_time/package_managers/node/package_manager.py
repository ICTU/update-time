"""Model a Node package manager and its workspace, and look up what the managers share: roots, cooldowns, catalogs."""

import re
from dataclasses import dataclass, field
from functools import cache, partial
from typing import TYPE_CHECKING, Final

from update_time.domain.cooldown import COOLDOWN
from update_time.io.filesystem import is_scanned
from update_time.io.log import FileContent, NotRunCause, ToolFailure, ToolTask, get_logger
from update_time.io.process import is_installed, result_or_failure, run
from update_time.lock_files.locked_versions import ROOT_PROJECT, WorkspaceLinks
from update_time.manifests.catalogs_yaml import CatalogsYaml
from update_time.manifests.npm_declaration import Catalogs
from update_time.manifests.package_json import PackageJson
from update_time.primitives.command import Command

from .marker_policy import BINARY_LOCK_POLICY, MARKER_POLICY, NO_LOCK_FILE_POLICY, CheckedFile
from .project_update import ProjectBeforeUpdate, ProjectUpdate, log_updates

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from update_time.domain.marker_policy import MarkerPolicy
    from update_time.domain.name import DependencyName
    from update_time.io.log import Logger
    from update_time.lock_files.locked_versions import LinkingLock, LockedVersions
    from update_time.manifests.npm_declaration import Declaration
    from update_time.primitives.command import Result


_LOG: Final[Logger] = get_logger("package.json")
# The warning that the lock recording links to members cannot be read, naming what was looked for.
_UNREADABLE_LOCK: Final[partial[None]] = partial(_LOG.unreadable_file, content=FileContent.WORKSPACE_LINKS)
# The innermost braces of a workspace pattern, and the choices between them.
_BRACES: Final[re.Pattern[str]] = re.compile(r"\{(?P<choices>[^{}]*)\}")


@dataclass(frozen=True)
class ConfiguredCooldown:
    """The config keys that hold a manager's cooldown, and the command that reads them."""

    config_get: Command
    keys: tuple[str, ...]
    unset: str  # What the command reports for a key that is not set

    def setting(self, directory: Path) -> str | UnreadableSettings | None:
        """Return the first of the keys that the config in the directory sets, if any, or why the manager cannot say.

        `<manager> config get` reports the effective value from the whole config cascade, so a key that the project or
        the user sets counts.
        """
        for key in self.keys:
            result = result_or_failure(Command(*self.config_get, key), directory)
            if isinstance(result, str):
                return UnreadableSettings(key, result)
            if result.stdout.strip() != self.unset:
                return key
        return None


@dataclass(frozen=True, slots=True)
class UnreadableSettings:
    """A manager's settings that do not say whether they hold a cooldown, and why."""

    setting: str  # The setting that would hold the cooldown
    reason: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ManagerCooldown:
    """How a manager takes Update-time's cooldown, and where a project sets a cooldown of its own."""

    # The setting that holds the project's own cooldown, None where none does, or why the settings cannot say
    setting: Callable[[Path], str | UnreadableSettings | None]
    arguments: Callable[[int], CooldownArguments]


@dataclass(frozen=True, slots=True, kw_only=True)
class ManagerLock:
    """The lock files a manager writes, and how Update-time reads what they record."""

    # The first is the one the manager writes where none exists. Of the ones a folder holds, it reads the last.
    files: tuple[str, ...]
    binary: str | None = None  # Update-time cannot read this lock, which the manager may write instead
    versions: Callable[[Path], LockedVersions]
    # Read the lock at the path, which records links to members, or report why it cannot and return None.
    read_lock: Callable[[Path, Callable[[Path, OSError | ValueError], None]], LinkingLock | None]

    def path(self, folder: Path) -> Path | None:
        """Return the path of the lock the manager reads in the folder, or None where the folder holds none."""
        return next((path for name in reversed(self.files) if (path := folder / name).exists()), None)


@dataclass(frozen=True)
class PackageManager:
    """A supported Node package manager, the commands Update-time runs for it, and how Update-time reads its lock."""

    name: str
    update: Command
    find_workspace_root: Callable[[Path], Path]  # Find the root of the workspace the project in a directory belongs to
    lock: ManagerLock
    workspace_file: str | None
    cooldown: ManagerCooldown
    catalogs: Callable[[Path], Catalogs] | None  # Read the catalogs that the file at the workspace root holds
    # Name the packages to update, or return None where there are none. An update that names none updates them all.
    updated_packages: Callable[[LockedVersions], tuple[DependencyName, ...] | None] = lambda _locked: ()
    # The policy for a package.json whose manager, at the version that runs at the workspace root, cannot update it.
    version_policy: Callable[[Path, Path], MarkerPolicy[Declaration] | None] = lambda _path, _root: None
    # Run a command of the manager in a directory, with the variables added to its environment.
    run_command: Callable[[Command, Path, Mapping[str, str]], Result] = run

    def files(self) -> tuple[str, ...]:
        """Return the names of the files that name this manager: its locks, and its workspace file if it has one."""
        return tuple(name for name in (*self.lock.files, self.lock.binary, self.workspace_file) if name is not None)

    def roots_a_workspace(self, package_json: PackageJson) -> bool:
        """Return whether the package.json roots a workspace whose members the manager updates from it.

        A manager with a workspace file of its own takes the members from that file, beside the package.json, and does
        not read the package.json `workspaces` field. pnpm creates its file from that field instead.
        """
        if self.workspace_file is None:
            return package_json.declares_workspaces()
        return (package_json.path.parent / self.workspace_file).exists()

    def checked_catalogs(self, package_json: PackageJson) -> Catalogs:
        """Return the catalogs of the package.json's workspace, or none where the scan does not reach its root."""
        if self.catalogs is None:
            return Catalogs()
        workspace = self.workspace_of(package_json.path.parent)
        return workspace.catalogs() if is_scanned(workspace.root) else Catalogs()

    def workspace_of(self, directory: Path) -> _Workspace:
        """Return the workspace that the project in the directory belongs to."""
        return _Workspace(manager=self, root=self.find_workspace_root(directory))

    def cooldown_for(self, path: Path) -> CooldownArguments:
        """Return the arguments that apply Update-time's cooldown, or log the project's own and return none.

        Where the settings cannot say whether they hold a cooldown, Update-time warns and applies its own.
        """
        match self.cooldown.setting(path.parent):
            case str() as setting:
                _LOG.project_cooldown(path, f"{self.name} {setting}")
                return CooldownArguments()
            case UnreadableSettings(setting, reason):
                _LOG.settings_unreadable(path, self.name, setting, reason)
        return self.cooldown.arguments(COOLDOWN.get())

    def update_package_json(self, package_json: PackageJson) -> CheckedFile | None:
        """Update the package.json and its lockfile using this package manager, and log what it moved and rewrote.

        The update moves the dependencies of the workspace's members as well, so a member is left to the run for its
        workspace root.
        """
        path = package_json.path
        if not is_installed(executable := self.update.executable):
            _LOG.tool_failed(path, ToolTask.UPDATE, executable, ToolFailure.NOT_ON_PATH)
            return CheckedFile(package_json, MARKER_POLICY)
        workspace = self.workspace_of(path.parent)
        if (policy := workspace.policy_for_a_project_left_as_it_is(path)) is not None:
            return CheckedFile(package_json, policy)
        if not workspace.is_root_of(path):
            _LOG.updated_by_the_workspace_root(path, self.name, workspace.root_file())
            return CheckedFile(package_json, MARKER_POLICY)
        after = workspace.update(package_json)
        return None if after is None else CheckedFile(after, MARKER_POLICY)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Workspace:
    """A workspace of a Node package manager, and its root, where the workspace's lock and catalogs sit.

    A project outside a workspace is a workspace of its own, rooted in the project's directory.
    """

    manager: PackageManager
    root: Path

    def policy_for_a_project_left_as_it_is(self, path: Path) -> MarkerPolicy[Declaration] | None:
        """Return the policy for the markers of a package.json the manager does not run for, or None where it runs.

        The manager runs only where the scan reaches the root and a lock file that Update-time reads sits there,
        since the update would otherwise write one, or leave its versions unread. It also runs only where the version
        of the manager that runs at the root can update the project. The warning about a lock Update-time cannot read,
        or about the manager's version, names the root, so a member points at it.
        """
        manager = self.manager
        if not is_scanned(self.root):
            _LOG.manager_not_run(path, manager.name, NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, self.root_file())
            return MARKER_POLICY.policy_for_a_workspace_root_outside_the_scan
        if self.has_a_lock():
            policy = _version_policy(self)
        elif manager.lock.binary is not None and (binary_lock := self.root / manager.lock.binary).exists():
            policy = _binary_lock_policy(self, binary_lock)
        else:
            _LOG.manager_not_run(path, manager.name, NotRunCause.NO_LOCK_FILE, self.root / manager.lock.files[0])
            return NO_LOCK_FILE_POLICY
        if policy is not None and not self.is_root_of(path):
            _LOG.manager_not_run(path, manager.name, NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, self.root_file())
        return policy

    def root_file(self) -> Path:
        """Return the file at the root that names the members: the manager's workspace file, else the package.json."""
        return self.root / (self.manager.workspace_file or "package.json")

    def has_a_lock(self) -> bool:
        """Return whether a lock file that Update-time reads sits at the root."""
        return self.manager.lock.path(self.root) is not None

    def is_root_of(self, path: Path) -> bool:
        """Return whether the package.json at the path sits at the workspace's root."""
        return path.parent.resolve() == self.root.resolve()

    def links(self, checked: CheckedFile[PackageJson]) -> WorkspaceLinks:
        """Return the dependencies of the package.json that the lock at the root links to a member."""
        members = _member_names(self)
        declares_a_member = any(declaration.declared_name in members for declaration in checked.declarations)
        if not (declares_a_member and is_scanned(self.root)) or (path := self.manager.lock.path(self.root)) is None:
            return WorkspaceLinks()
        lock = _linking_lock(self, path)
        return WorkspaceLinks() if lock is None else WorkspaceLinks(lock.links(checked.file).names & members)

    def member_patterns(self) -> list[str]:
        """Return the glob patterns naming the members: in the manager's workspace file, or else in the package.json."""
        if self.manager.workspace_file is None:
            file: PackageJson | CatalogsYaml | None = PackageJson.readable(self.root / "package.json")
        else:
            file = CatalogsYaml.readable(self.root / self.manager.workspace_file)
        return [] if file is None else file.workspace_patterns()

    def has_a_package_json(self) -> bool:
        """Return whether a package.json sits at the root."""
        return (self.root / "package.json").exists()

    def update(self, package_json: PackageJson | None) -> PackageJson | None:
        """Update the workspace's projects at its root, log what moved, and return the root's package.json as left.

        A pnpm workspace root can hold a pnpm-workspace.yaml without a package.json.
        """
        manager = self.manager
        path = self.root_file() if package_json is None else package_json.path
        directory = path.parent
        cooldown = manager.cooldown_for(path)
        listed_before = manager.lock.versions(directory)
        catalogs_before = self.catalogs()
        root_path = directory / "package.json"
        projects = [ProjectBeforeUpdate(ROOT_PROJECT, root_path, package_json, listed_before.get(ROOT_PROJECT, {}))]
        for member, locked in listed_before.items():
            if member != ROOT_PROJECT:
                member_path = directory / member / "package.json"
                projects.append(ProjectBeforeUpdate(member, member_path, PackageJson.readable(member_path), locked))
        if (packages := manager.updated_packages(listed_before)) is None:
            return package_json
        update_command = Command(*manager.update, *cooldown.options, *packages)
        if not manager.run_command(update_command, directory, cooldown.environment).succeeded:
            _LOG.tool_failed(path, ToolTask.UPDATE, manager.name, ToolFailure.FAILED)
            return package_json
        listed_after = manager.lock.versions(directory)
        updates = [ProjectUpdate.of(project, listed_after) for project in projects]
        log_updates(manager.name, updates, catalogs_before, self.catalogs())
        return updates[0].after

    def catalogs(self) -> Catalogs:
        """Return the catalogs the file at the root holds, or none where the manager has no catalogs."""
        read = self.manager.catalogs
        return Catalogs() if read is None else read(self.root)


# Functions rather than methods of `_Workspace`, so one cache serves the equal workspace that each member builds.
@cache
def _version_policy(workspace: _Workspace) -> MarkerPolicy[Declaration] | None:
    """Return the policy for a workspace whose manager's version cannot update it, warning at its root once."""
    return workspace.manager.version_policy(workspace.root_file(), workspace.root)


@cache
def _binary_lock_policy(workspace: _Workspace, binary_lock: Path) -> MarkerPolicy[Declaration]:
    """Return the policy for a workspace locked in a binary lock, warning at its root once how to convert the lock."""
    _LOG.binary_lock(workspace.root_file(), binary_lock, workspace.root / workspace.manager.lock.files[0])
    return BINARY_LOCK_POLICY


@cache
def _member_names(workspace: _Workspace) -> frozenset[DependencyName]:
    """Return the names of the packages that the workspace's members declare, whether or not the scan reaches them."""
    root, patterns = workspace.root, workspace.member_patterns()
    folders = {folder for pattern in patterns if not pattern.startswith("!") for folder in root.glob(pattern)}
    members = (
        PackageJson.readable(folder / "package.json")
        for folder in folders
        if _matches(folder.relative_to(root), patterns)
    )
    return frozenset(name for member in members if member is not None and (name := member.package_name()) is not None)


def _matches(member: Path, workspace_patterns: list[str]) -> bool:
    """Return whether the workspace's patterns name the folder, relative to the workspace root, as a member.

    A pattern that starts with `!` takes out the directories it matches, wherever it sits among the patterns. A pattern
    with braces, such as `packages/{a,b}`, stands for each of the choices between them.
    """
    patterns = [expanded for pattern in workspace_patterns for expanded in _without_braces(pattern)]
    excluded = any(member.full_match(pattern.removeprefix("!")) for pattern in patterns if pattern.startswith("!"))
    return not excluded and any(member.full_match(pattern) for pattern in patterns if not pattern.startswith("!"))


def _without_braces(pattern: str) -> list[str]:
    """Return the patterns the braces in the pattern stand for, such as `a` and `b` for `{a,b}`, or else the pattern."""
    if (braces := _BRACES.search(pattern)) is None:
        return [pattern]
    head, tail = pattern[: braces.start()], pattern[braces.end() :]
    return [expanded for choice in braces["choices"].split(",") for expanded in _without_braces(head + choice + tail)]


@cache
def _linking_lock(workspace: _Workspace, path: Path) -> LinkingLock | None:
    """Return the workspace's lock at the path, which records links to members, warning once where it cannot be read."""
    return workspace.manager.lock.read_lock(path, _UNREADABLE_LOCK)


@dataclass(frozen=True)
class CooldownArguments:
    """What a manager's update takes to apply Update-time's cooldown: options, or variables in its environment."""

    options: tuple[str, ...] = ()
    environment: Mapping[str, str] = field(default_factory=dict)


def catalogs_of(catalog_file: PackageJson | CatalogsYaml | None) -> Catalogs:
    """Return the catalogs the file holds, or none where the file could not be read."""
    return Catalogs() if catalog_file is None else catalog_file.catalogs()


def package_json_workspace_root(directory: Path) -> Path:
    """Return the nearest ancestor whose package.json declares the directory a workspace member, else the directory."""
    return next((ancestor for ancestor in directory.parents if _declares_member(ancestor, directory)), directory)


def _declares_member(root: Path, directory: Path) -> bool:
    """Return whether the package.json in the root declares the directory a member of its workspace."""
    if (readable := PackageJson.readable(root / "package.json")) is None:
        return False
    return _matches(directory.relative_to(root), readable.workspace_patterns())
