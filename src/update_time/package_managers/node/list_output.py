"""Read the versions that the list commands of npm and pnpm print."""

from update_time.formats.json import JSON, JSONObject, member_objects
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString


def listed_versions(value: JSON) -> dict[DependencyName, VersionString]:
    """Return the versions a list command reports, raising a `ValueError` where its dependencies are not objects."""
    dependencies = listed_dependencies(value)
    return {name: version for name, entry in dependencies.items() if isinstance(version := entry.get("version"), str)}


def listed_dependencies(value: JSON) -> dict[DependencyName, JSONObject]:
    """Return the dependencies a list command reports, raising a `ValueError` where they are not objects."""
    if (dependencies := member_objects(value)) is None:
        not_objects = "its dependencies are not objects"
        raise ValueError(not_objects)
    return dependencies
