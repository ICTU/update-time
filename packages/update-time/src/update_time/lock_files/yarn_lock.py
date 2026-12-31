"""The lock yarn writes for a project or a workspace, and the dependencies it links to its members."""

from dataclasses import dataclass
from typing import Final, Self, override
lazy from collections.abc import Callable
lazy from pathlib import Path

from update_time.formats.yaml import Document
from update_time.io.file import File, read_text
from update_time.primitives.text import comma_separated
lazy from update_time.manifests.package_json import PackageJson

from .node_lock import WorkspaceLinks, project_folder, yaml_lock

# The lock yarn writes for a project or a workspace.
YARN_LOCK: Final[str] = "yarn.lock"


def read_lock(lock: Path, report: Callable[[Path, OSError | ValueError], None]) -> _YarnLock | None:
    """Return the yarn.lock at the path, or None where it cannot be read, after reporting why."""
    return _YarnLock.readable(lock, report)


@dataclass(frozen=True, slots=True, kw_only=True)
class _YarnLock(File):
    """A yarn.lock and the packages it resolves, each keyed by the descriptors that resolve to it."""

    entries: Document

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the yarn.lock at the path, raising a `ValueError` where yarn 1 wrote it or its YAML does not parse."""
        if (text := read_text(path)).startswith("# yarn lockfile v1"):
            yarn_1 = "it is the lock of yarn 1, which Update-time does not read"
            raise ValueError(yarn_1)
        return cls(path=path, entries=yaml_lock(text, "yarn"))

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
        keys = (key for key in self.entries if descriptor in comma_separated(key))
        return next((self._entry_resolution(key) for key in keys), "")
