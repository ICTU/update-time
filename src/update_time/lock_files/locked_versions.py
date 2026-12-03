"""Hold what a lock records per project: the versions it locks, and the dependencies it links to members."""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from update_time.formats.yaml import parse_last
from update_time.io.file import read_text

if TYPE_CHECKING:
    from update_time.domain.name import DependencyName
    from update_time.domain.version import VersionString
    from update_time.formats.yaml import Document
    from update_time.manifests.npm_declaration import Declaration
    from update_time.manifests.package_json import PackageJson

    class LinkingLock(Protocol):
        """A lock that records which dependencies of each project it links to a member of the workspace."""

        def links(self, package_json: PackageJson) -> WorkspaceLinks:
            """Return the dependencies of the package.json that the lock links."""
            ...


# The path of the root project relative to the workspace root. The locked versions of each project are keyed by the
# project's path relative to the workspace root, as the list commands of npm and pnpm report them and bun's lock
# records them.
ROOT_PROJECT: Final[Path] = Path()

# The top-level versions of each project that a lock file records, keyed by the path of the project.
type LockedVersions = dict[Path, dict[DependencyName, VersionString]]


@dataclass(frozen=True)
class WorkspaceLinks:
    """The dependencies of a project that its lock links to a member of the workspace, by the names it declares."""

    names: frozenset[DependencyName] = frozenset()

    def holds(self, declaration: Declaration) -> bool:
        """Return whether the lock links the declaration to a member of the workspace."""
        return declaration.declared_name in self.names


def yaml_lock(path: Path, manager: str) -> Document:
    """Return the manager's lock at the path, its last YAML document, raising a `ValueError` where it does not parse.

    pnpm writes a document about its own installation ahead of the lock where a package.json names pnpm's version.
    """
    # Why a lock that does not parse cannot be read.
    unparsed = f"it does not hold the YAML {manager} writes"
    if (document := parse_last(read_text(path))) is None:
        raise ValueError(unparsed)
    return document


def project_folder(lock: Path, package_json: PackageJson) -> Path:
    """Return the folder of the package.json's project, relative to the folder of the lock."""
    return package_json.path.parent.relative_to(lock.parent)
