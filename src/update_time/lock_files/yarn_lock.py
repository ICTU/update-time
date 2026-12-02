"""The lock yarn writes for a project or a workspace, and the dependencies it links to its members."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, override

from update_time.formats.yaml import Document
from update_time.io.file import File

from .locked_versions import WorkspaceLinks, project_folder, yaml_lock

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from update_time.manifests.package_json import PackageJson

# The lock yarn writes for a project or a workspace.
YARN_LOCK: Final[str] = "yarn.lock"


def read_lock(lock: Path, report: Callable[[Path, OSError | ValueError], None]) -> _YarnLock | _ClassicYarnLock | None:
    """Return the yarn.lock at the path, or None where it cannot be read, after reporting why."""
    return (_ClassicYarnLock if _is_classic(lock) else _YarnLock).readable(lock, report)


@dataclass(frozen=True, slots=True, kw_only=True)
class _ClassicYarnLock(File):
    """A yarn.lock of yarn 1 and the descriptors it resolves to a release, such as `left-pad@^1.3.0`."""

    path: Path
    descriptors: frozenset[str]

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the yarn.lock at the path, which names the descriptors of each entry on a line that starts it."""
        entry_lines = [line for line in path.read_text().splitlines() if line[:1] not in ("", " ", "#")]
        descriptors = (each.strip().strip('"') for line in entry_lines for each in line.removesuffix(":").split(","))
        return cls(path=path, descriptors=frozenset(descriptors))

    def links(self, package_json: PackageJson) -> WorkspaceLinks:
        """Return the dependencies of the package.json whose range the lock does not resolve to a release.

        yarn 1 does not record a dependency it links to a member, so the lock leaves out the range it declares.
        """
        ranges = package_json.declared_ranges().values()
        return WorkspaceLinks(
            frozenset(
                each.dependency
                for each in ranges
                if f"{each.dependency}@{each.current_version}" not in self.descriptors
            )
        )


def _is_classic(path: Path) -> bool:
    """Return whether yarn 1 wrote the lock at the path."""
    # The line yarn 1 writes at the top of its lock. Modern yarn writes YAML instead, which yarn 1's lock is not.
    classic_header: str = "# yarn lockfile v1"
    try:
        return classic_header in path.read_text()
    except OSError:
        return False  # Reading the lock as modern yarn's meets the same error and reports it


@dataclass(frozen=True, slots=True, kw_only=True)
class _YarnLock(File):
    """A yarn.lock and the packages it resolves, each keyed by the descriptors that resolve to it."""

    path: Path
    entries: Document

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the yarn.lock at the path, raising a `ValueError` where its YAML does not parse."""
        return cls(path=path, entries=yaml_lock(path, "yarn"))

    def links(self, package_json: PackageJson) -> WorkspaceLinks:
        """Return the dependencies of the package.json that the lock links to a member.

        The project's own workspace entry names the range of each dependency. The lock links the dependency where the
        entry for its name and range resolves to a workspace.
        """
        project = project_folder(self.path, package_json)
        dependencies = self._resolved(f"@workspace:{project.as_posix()}")["dependencies"]
        return WorkspaceLinks(
            frozenset(
                name
                for name in dependencies
                if self._resolution(f"{name}@{dependencies[name].string()}").startswith(f"{name}@workspace:")
            )
        )

    def _resolved(self, locator_end: str) -> Document:
        """Return the entry whose resolution ends with the text, or an empty one where none does."""
        resolved = (self.entries[key] for key in self.entries if self._entry_resolution(key).endswith(locator_end))
        return next(resolved, Document())

    def _entry_resolution(self, key: str) -> str:
        """Return the resolution of the entry under the key."""
        return self.entries[key]["resolution"].string() or ""

    def _resolution(self, descriptor: str) -> str:
        """Return what the lock resolves the descriptor to, or an empty string where it does not record it."""
        keys = (key for key in self.entries if descriptor in (each.strip() for each in key.split(",")))
        return next((self._entry_resolution(key) for key in keys), "")
