"""Model a Node package manager and its workspace, and read the catalogs a file holds."""

from dataclasses import dataclass, field
from functools import cache, partial
from typing import Final
lazy from collections.abc import Callable, Iterable, Mapping
lazy from pathlib import Path

from update_time.io.filesystem import is_scanned, matching_paths
from update_time.io.log import FileContent, Logger, NotRunCause, ToolTask, get_logger
from update_time.io.process import run
from update_time.lock_files.node_lock import ROOT_PROJECT, LinkingLock, LockedVersions, WorkspaceLinks
from update_time.manifests.catalogs_yaml import CatalogsYaml
from update_time.manifests.npm_declaration import Catalogs, Declaration
from update_time.manifests.package_json import PackageJson, is_workspace_member, without_braces
from update_time.package_managers.manager_version import rules_out_the_update
from update_time.primitives.command import Command, Result
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString
lazy from update_time.package_managers.manager_cooldown import ManagerCooldown

from .project_update import ProjectBeforeUpdate, ProjectUpdate, log_updates
lazy from .marker_policy import CheckedFile
lazy from .young_pins import Exemption

_LOG: Final[Logger] = get_logger("package.json")
# The warning that the lock recording links to members cannot be read, naming what was looked for.
_UNREADABLE_LOCK: Final[partial[None]] = partial(_LOG.unreadable_file, content=FileContent.WORKSPACE_LINKS)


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
    exemption: Exemption | None = None  # None where the manager keeps a pin younger than the cooldown by itself
    # Name the packages to update, or return None where there are none. An update that names none updates them all.
    updated_packages: Callable[[LockedVersions], tuple[DependencyName, ...] | None] = lambda _locked: ()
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

    def update_package_json(self, package_json: PackageJson) -> ManagedPackageJson | None:
        """Update the package.json with this manager, log what it moved and rewrote, and return the file as left.

        The update moves the dependencies of the workspace's members as well, so a member is left to the run for its
        workspace root. Where the manager is not on the path, or too old to update the workspace, return None.
        """
        path = package_json.path
        workspace = self.workspace_of(path.parent)
        if not workspace.runs_for(path):
            return ManagedPackageJson(package_json)
        if not workspace.can_update():
            return None
        if not workspace.is_root_of(path):
            _LOG.manager_not_run(path, self.name, NotRunCause.UPDATED_BY_THE_WORKSPACE_ROOT, workspace.root_file())
            return ManagedPackageJson(package_json)
        return workspace.update(package_json)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Workspace:
    """A workspace of a Node package manager, and its root, where the workspace's lock and catalogs sit.

    A project outside a workspace is a workspace of its own, rooted in the project's directory.
    """

    manager: PackageManager
    root: Path

    def runs_for(self, path: Path) -> bool:
        """Return whether the manager runs for the package.json at the path, logging why where it does not.

        The manager runs only where the scan reaches the root and a lock file that Update-time reads sits there,
        since the update would otherwise write one, or leave its versions unread. The warning about a lock Update-time
        cannot read names the root, so a member points at it.
        """
        manager = self.manager
        if not is_scanned(self.root):
            _LOG.manager_not_run(path, manager.name, NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, self.root_file())
            return False
        if self.has_a_lock():
            return True
        if manager.lock.binary is not None and (binary_lock := self.root / manager.lock.binary).exists():
            _warn_about_the_binary_lock(self, binary_lock)
            if not self.is_root_of(path):
                _LOG.manager_not_run(path, manager.name, NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, self.root_file())
            return False
        _LOG.manager_not_run(path, manager.name, NotRunCause.NO_LOCK_FILE, self.root / manager.lock.files[0])
        return False

    def root_file(self) -> Path:
        """Return the file naming the members: the workspace file where the root holds one, else the package.json."""
        if self.manager.workspace_file and (workspace_file := self.root / self.manager.workspace_file).exists():
            return workspace_file
        return self.root / "package.json"

    def has_a_lock(self) -> bool:
        """Return whether a lock file that Update-time reads sits at the root."""
        return self.manager.lock.path(self.root) is not None

    def is_root_of(self, path: Path) -> bool:
        """Return whether the package.json at the path sits at the workspace's root."""
        return path.parent.resolve() == self.root.resolve()

    def can_update(self) -> bool:
        """Return whether the version of the manager that runs at the root can update the workspace."""
        return _can_update(self)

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

    def update(self, package_json: PackageJson | None) -> ManagedPackageJson:
        """Update the workspace's projects at its root, log what moved, and return the root's package.json as left.

        A pnpm workspace root can hold a pnpm-workspace.yaml without a package.json.
        """
        manager = self.manager
        path = self.root_file() if package_json is None else package_json.path
        directory = path.parent
        cooldown = manager.cooldown.arguments_for(path, manager.name, _LOG)
        listed_before = manager.lock.versions(directory)
        catalogs_before = self.catalogs()
        root_path = directory / "package.json"
        projects = [ProjectBeforeUpdate(ROOT_PROJECT, root_path, package_json, listed_before.get(ROOT_PROJECT, {}))]
        for member, locked in listed_before.items():
            if member != ROOT_PROJECT:
                member_path = directory / member / "package.json"
                projects.append(ProjectBeforeUpdate(member, member_path, PackageJson.readable(member_path), locked))
        if (packages := manager.updated_packages(listed_before)) is None:
            return ManagedPackageJson(package_json)
        exemptions = self._exemption_options(package_json, catalogs_before, path) if cooldown.options else []
        update_command = Command(*manager.update, *cooldown.options, *exemptions, *packages)
        if not manager.run_command(update_command, directory, cooldown.environment).succeeded:
            _LOG.tool_failed(path, ToolTask.UPDATE, manager.name)
            return ManagedPackageJson(package_json, {project.path: project.locked for project in projects})
        listed_after = manager.lock.versions(directory)
        updates = [ProjectUpdate.of(project, listed_after) for project in projects]
        log_updates(manager.name, updates, catalogs_before, self.catalogs())
        return ManagedPackageJson(updates[0].after, {update.before.path: update.locked_after for update in updates})

    def catalogs(self) -> Catalogs:
        """Return the catalogs the file at the root holds, or none where the manager has no catalogs."""
        read = self.manager.catalogs
        return Catalogs() if read is None else read(self.root)

    def _exemption_options(self, root: PackageJson | None, catalogs: Catalogs, path: Path) -> list[str]:
        """Return the options that exempt the young pins in the root's package.json, the members', and the catalogs.

        A pin that the lock links to a member of the workspace is left out, since the registry may not serve the member.
        """
        manager = self.manager
        if manager.exemption is None:
            return []
        members = _members(self)
        package_jsons = members if root is None else (root, *members)
        declarations = [each for each in catalogs.declarations() if not self._links_a_member(each, package_jsons)]
        for package_json in package_jsons:
            declared = [*package_json.declarations(), *package_json.peer_pins()]
            declarations += [each for each in declared if not self._links_a_member(each, [package_json])]
        return manager.exemption.options(declarations, path, manager.name, _LOG)

    def _links_a_member(self, pin: Declaration, package_jsons: Iterable[PackageJson]) -> bool:
        """Return whether the pin names a member's version, and the lock links it to the member in a package.json."""
        versions = {member.package_name(): member.package_version() for member in _members(self)}
        if versions.get(pin.declared_name) != pin.current_version or (lock := _lock_before_update(self)) is None:
            return False
        return any(lock.links(package_json).holds(pin) for package_json in package_jsons)


# Functions rather than methods of `_Workspace`, so one cache serves the equal workspace that each member builds.
@cache
def _warn_about_the_binary_lock(workspace: _Workspace, binary_lock: Path) -> None:
    """Warn at the root of a workspace locked in a binary lock, once, how to convert the lock."""
    _LOG.binary_lock(workspace.root_file(), binary_lock, workspace.root / workspace.manager.lock.files[0])


@cache
def _can_update(workspace: _Workspace) -> bool:
    """Return whether the manager is on the path and can update the workspace, reporting at its root once where not.

    A corepack shim, or the `yarnPath` of a .yarnrc.yml, hands a run over to another version of the manager, so the
    version that runs is the one the manager reports at the workspace root.
    """
    return not rules_out_the_update(workspace.manager.name, workspace.root_file(), _LOG)


@cache
def _member_names(workspace: _Workspace) -> frozenset[DependencyName]:
    """Return the package names that the workspace's members declare, whether or not the scan reaches them."""
    return frozenset(name for member in _members(workspace) if (name := member.package_name()) is not None)


@cache
def _linking_lock(workspace: _Workspace, path: Path) -> LinkingLock | None:
    """Return the workspace's lock at the path, which records links to members, warning once where it cannot be read."""
    return workspace.manager.lock.read_lock(path, _UNREADABLE_LOCK)


@cache
def _members(workspace: _Workspace) -> tuple[PackageJson, ...]:
    """Return the package.json of each member of the workspace, where it can be read."""
    folders = _workspace_members(workspace.root, workspace.member_patterns())
    members = (PackageJson.readable(folder / "package.json") for folder in folders)
    return tuple(member for member in members if member is not None)


def _workspace_members(root: Path, workspace_patterns: list[str]) -> list[Path]:
    """Return the folders that the workspace's patterns name as members, which can include the workspace root."""
    folders = matching_paths(root, [*without_braces(pattern) for pattern in workspace_patterns])
    return [folder for folder in folders if is_workspace_member(folder.relative_to(root), workspace_patterns)]


@cache
def _lock_before_update(workspace: _Workspace) -> LinkingLock | None:
    """Return the workspace's lock as the update finds it, or None where it cannot be read, which the checks report."""
    path = workspace.manager.lock.path(workspace.root)
    return None if path is None else workspace.manager.lock.read_lock(path, lambda _path, _error: None)


@dataclass(frozen=True)
class ManagedPackageJson:
    """A package.json as its package manager left it, and the versions the lock records for the projects it updated.

    The file is None where it cannot be read after the update, or where a workspace root holds none. The locked
    versions hold the version of each dependency of each project the update reached, by the path of its package.json.
    """

    file: PackageJson | None
    locked_versions: Mapping[Path, Mapping[DependencyName, VersionString]] = field(default_factory=dict)


def catalogs_of(catalog_file: PackageJson | CatalogsYaml | None) -> Catalogs:
    """Return the catalogs the file holds, or none where the file could not be read."""
    return Catalogs() if catalog_file is None else catalog_file.catalogs()
