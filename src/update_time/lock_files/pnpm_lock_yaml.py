"""The lock pnpm writes for a project or a workspace, and the dependencies it links to the workspace's members."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, override

from update_time.io.file import File
from update_time.manifests.package_json import DEPENDENCY_SECTIONS

from .locked_versions import WorkspaceLinks, project_folder, yaml_lock

if TYPE_CHECKING:
    from pathlib import Path

    from update_time.formats.yaml import Document
    from update_time.manifests.package_json import PackageJson

# The lock pnpm writes for a project or a workspace.
PNPM_LOCK: Final[str] = "pnpm-lock.yaml"


@dataclass(frozen=True, slots=True, kw_only=True)
class PnpmLock(File):
    """A pnpm-lock.yaml and the importers it records, keyed by the folder of their project."""

    path: Path
    importers: Document

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the pnpm-lock.yaml at the path, raising a `ValueError` where its YAML does not parse."""
        return cls(path=path, importers=yaml_lock(path, "pnpm")["importers"])

    def links(self, package_json: PackageJson) -> WorkspaceLinks:
        """Return the dependencies of the package.json that the lock links to a member.

        For each dependency it links rather than fetches, the lock records a version that starts with `link:`.
        """
        importer = self.importers[project_folder(self.path, package_json).as_posix()]
        return WorkspaceLinks(
            frozenset(
                name
                for section in DEPENDENCY_SECTIONS
                for name in importer[section]
                if (importer[section][name]["version"].string() or "").startswith("link:")
            )
        )
