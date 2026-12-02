"""Read the versions that the list commands of npm and pnpm print."""

from typing import TYPE_CHECKING

from update_time.formats.json import member_objects

if TYPE_CHECKING:
    from collections.abc import Mapping

    from update_time.domain.name import DependencyName
    from update_time.domain.version import VersionString
    from update_time.formats.json import JSON, JSONObject


def listed_dependencies(value: JSON) -> dict[DependencyName, JSONObject]:
    """Return the dependencies a list command reports, raising a `ValueError` where they are not objects."""
    # Why dependencies of another shape than a list command prints cannot be read.
    not_objects: str = "its dependencies are not objects"
    if (dependencies := member_objects(value)) is None:
        raise ValueError(not_objects)
    return dependencies


def listed_versions(dependencies: Mapping[DependencyName, JSONObject]) -> dict[DependencyName, VersionString]:
    """Return the version of each dependency that a list command reports from the lock file."""
    return {name: version for name, entry in dependencies.items() if isinstance(version := entry.get("version"), str)}
