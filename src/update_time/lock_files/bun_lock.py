"""The lock bun writes for a project or a workspace, its versions, and the dependencies it links to members."""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, override

from update_time.formats.yaml import Document, parse
from update_time.io.file import File, read_text
from update_time.manifests.package_json import DEPENDENCY_SECTIONS

from .locked_versions import WorkspaceLinks, project_folder

if TYPE_CHECKING:
    from update_time.domain.name import DependencyName
    from update_time.domain.version import VersionString
    from update_time.manifests.package_json import PackageJson

    from .locked_versions import LockedVersions

# The lock bun writes as text, which Update-time reads.
BUN_LOCK: Final[str] = "bun.lock"


@dataclass(frozen=True, slots=True, kw_only=True)
class BunLock(File):
    """A bun.lock and the workspaces and packages it records."""

    workspaces: Document
    packages: Document

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the bun.lock at the path, raising a `ValueError` where it does not hold the JSON bun writes.

        bun writes the lock as JSON with trailing commas, which the YAML parser reads as a flow mapping.
        """
        document = parse(read_text(path))
        # Why a lock that does not parse, or does not name the version of its format, cannot be read.
        if document is None or "lockfileVersion" not in document:
            msg = "it does not hold the JSON bun writes"
            raise ValueError(msg)
        return cls(path=path, workspaces=document["workspaces"], packages=document["packages"])

    def versions(self) -> LockedVersions:
        """Return the version the lock records for each dependency of each workspace, keyed by the workspace's path."""
        return {
            Path(path): {
                dependency: version
                for dependency, entry in self._entries(path).items()
                if (version := _version(entry)) is not None
            }
            for path in self.workspaces
        }

    def _entries(self, path: str) -> dict[DependencyName, Document]:
        """Return the lock's entry for each dependency that the workspace at the path declares."""
        # The root's dependencies sit at the top of the lock. A key under the root's name, such as `elysia/cookie`,
        # belongs to a package of the same name that the root depends on.
        workspace = self.workspaces[path]
        member = workspace["name"].string() if path else None
        declared = [dependency for section in DEPENDENCY_SECTIONS for dependency in workspace[section]]
        return {dependency: _entry(self.packages, member, dependency) for dependency in declared}

    def links(self, package_json: PackageJson) -> WorkspaceLinks:
        """Return the dependencies of the package.json that the lock links to a member.

        The entry of a dependency that the lock links to a member resolves it to the member's workspace.
        """
        folder = project_folder(self.path, package_json)
        entries = self._entries("" if folder == Path() else folder.as_posix())
        return WorkspaceLinks(
            frozenset(
                dependency
                for dependency, entry in entries.items()
                if (_resolution(entry) or "").startswith(f"{dependency}@workspace:")
            )
        )


def _version(package: Document) -> VersionString | None:
    """Return the version from the package's entry, whose first element names the package and its version.

    The entry of a workspace member, a git repository, or a path does not name a version, as `b@workspace:packages/b`
    shows.
    """
    resolution = _resolution(package)
    version = None if resolution is None else resolution.rsplit("@", maxsplit=1)[-1]
    return None if version is None or ":" in version else version


def _entry(packages: Document, member: str | None, dependency: DependencyName) -> Document:
    """Return the lock's entry for the dependency of the member, or of the root where the member is None.

    The lock keys a version that only a member resolves to under the member's name, such as `a/is-number`, and a
    version the workspaces share under the dependency's name alone.
    """
    own = f"{member}/{dependency}"
    return packages[own] if member is not None and own in packages else packages[dependency]


def _resolution(package: Document) -> str | None:
    """Return the first element of the package's entry, which names the package and what it resolves to."""
    return next(iter(package.elements()), Document()).string()
