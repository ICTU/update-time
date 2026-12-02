"""The lock npm writes for a project or a workspace, and the dependencies it links to the workspace's members."""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self, override

from update_time.formats.json import JSONObject, json_object, member_objects
from update_time.io.file import File

from .locked_versions import WorkspaceLinks, project_folder

if TYPE_CHECKING:
    from collections.abc import Mapping

    from update_time.manifests.package_json import PackageJson

# The lock npm writes where a project has none, and the lock npm reads instead where a project has one.
PACKAGE_LOCK, SHRINKWRAP = "package-lock.json", "npm-shrinkwrap.json"


@dataclass(frozen=True, slots=True, kw_only=True)
class PackageLock(File):
    """A package-lock.json and the packages it installs, keyed by their folder."""

    path: Path
    packages: Mapping[str, JSONObject]

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the lock at the path, raising a `ValueError` where it does not hold the JSON npm writes."""
        # Why a lock holding an object of another shape, such as `{"packages": []}`, cannot be read as one.
        packages_not_objects: str = "its packages are not objects"
        if (packages := member_objects(json_object(path.read_text()).get("packages", {}))) is None:
            raise ValueError(packages_not_objects)
        return cls(path=path, packages=packages)

    def links(self, package_json: PackageJson) -> WorkspaceLinks:
        """Return the dependencies of the package.json that the lock links to a member.

        Node resolves a dependency in the nearest folder that installs it, from the project's own up to the lock's.
        The lock flags an installed dependency that links to a member with `link`.
        """
        project = project_folder(self.path, package_json)
        nearest: dict[str, JSONObject] = {}
        for folder in reversed((project, *project.parents)):
            nearest |= self._installed("" if folder == Path() else f"{folder}/")
        return WorkspaceLinks(frozenset(name for name, entry in nearest.items() if entry.get("link")))

    def _installed(self, folder: str) -> dict[str, JSONObject]:
        """Return the entry of each dependency the lock installs in the folder's `node_modules`, by its name."""
        # The folder npm installs a project's dependencies in, as the lock keys it.
        node_modules: str = "node_modules/"
        prefix = folder + node_modules
        return {key.removeprefix(prefix): entry for key, entry in self.packages.items() if key.startswith(prefix)}
