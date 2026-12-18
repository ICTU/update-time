"""The lock uv writes for a workspace or a script, and the versions it records for their dependencies."""

from dataclasses import dataclass
from typing import ClassVar, Self, TypeIs, override
lazy from pathlib import Path

from update_time.domain.dependency import PinnedDependency
from update_time.formats.toml import TOML, TOMLTable, is_array, is_table, load
from update_time.io.file import File, read_text
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString

from .python_lock import UNREADABLE_VALUE, PythonLock, RecordedVersions, all_read, grouped


@dataclass(frozen=True)
class UvLock(PythonLock):
    """A lock uv writes."""

    file_name: ClassVar[str] = "uv.lock"

    @override
    def recorded_versions(self, project_directory: str | None) -> RecordedVersions | None:
        """Return each version the lock records for each dependency of the project in the directory, in lock order.

        The directory is the project's relative to the lock's, or None for a script, whose lock lists its
        dependencies in `[manifest]`. uv names a version beside a dependency where the lock holds several versions of
        its package, one per Python version or platform. A dependency without one takes each version the lock holds,
        as a script's dependency does where uv forks its resolution. Return None where there is no lock, or it cannot
        be read.
        """
        if (lock := _Lock.readable(self.path)) is None:
            return None
        # The lock lists the dependency groups of a workspace root without `[project]` in `[manifest]`.
        entries = (
            package.dependencies
            for package in lock.packages
            if project_directory is not None and project_directory in package.source
        )
        dependencies = next(entries, lock.manifest)
        locked = grouped(
            PinnedDependency(package.name, package.version) for package in lock.packages if package.version is not None
        )
        return grouped(
            PinnedDependency(dependency.name, version)
            for dependency in dependencies
            for version in _versions_of(dependency, locked)
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Lock(File):
    """What a lock holds: its packages, and the dependencies of its manifest."""

    packages: tuple[_Package, ...]
    manifest: tuple[_Dependency, ...]

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the lock at the path, raising a `ValueError` where it holds a value Update-time cannot read."""
        lock = load(read_text(path))
        packages, manifest = lock.get("package", []), lock.get("manifest", {})
        read_packages = all_read(_package(package) for package in packages) if is_array(packages) else None
        manifest_dependencies = _dependencies(manifest) if is_table(manifest) else None
        if read_packages is None or manifest_dependencies is None:
            raise ValueError(UNREADABLE_VALUE)
        return cls(path=path, packages=read_packages, manifest=manifest_dependencies)


def _package(value: TOML) -> _Package | None:
    """Return the package a `[[package]]` table of a lock holds, or None where the table cannot be read."""
    if not is_table(value):
        return None
    name, version, source = value.get("name"), value.get("version"), value.get("source", {})
    dependencies = _dependencies(value)
    if not (_is_name(name) and _is_version(version) and is_table(source) and dependencies is not None):
        return None
    return _Package(name=name, version=version, source=tuple(source.values()), dependencies=dependencies)


def _is_name(value: TOML | None) -> TypeIs[DependencyName]:
    """Return whether the value names a package."""
    return isinstance(value, str)


def _is_version(value: TOML | None) -> TypeIs[VersionString | None]:
    """Return whether the value is a version, or absent."""
    return value is None or isinstance(value, str)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Package:
    """A locked package: its version, if any, the values of its source, and the dependencies of its entry."""

    name: DependencyName
    version: VersionString | None
    source: tuple[TOML, ...]
    dependencies: tuple[_Dependency, ...]


def _dependencies(entry: TOMLTable) -> tuple[_Dependency, ...] | None:
    """Return the dependencies a project's entry or the manifest of a lock lists, extras and groups included.

    Return None where they are not listed in arrays of tables that each name a dependency.
    """
    tables = (
        entry.get("optional-dependencies", {}),
        entry.get("dev-dependencies", {}),
        entry.get("dependency-groups", {}),
    )
    if (group_tables := all_read(table if is_table(table) else None for table in tables)) is None:
        return None
    groups = (*table.values() for table in group_tables)
    listed = (entry.get("dependencies", []), entry.get("requirements", []), *groups)
    if (arrays := all_read(array if is_array(array) else None for array in listed)) is None:
        return None
    return all_read(_dependency(dependency) for array in arrays for dependency in array)


def _dependency(value: TOML) -> _Dependency | None:
    """Return the dependency a table of a project's entry or a manifest names, or None where it names none."""
    if not is_table(value):
        return None
    name, version = value.get("name"), value.get("version")
    return _Dependency(name=name, version=version) if _is_name(name) and _is_version(version) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class _Dependency:
    """A dependency a project's entry or the manifest of a lock lists, and the version uv names beside it, if any."""

    name: DependencyName
    version: VersionString | None


def _versions_of(dependency: _Dependency, locked: RecordedVersions) -> list[VersionString]:
    """Return the version the lock names beside the dependency, or else each version it holds of the package."""
    return [dependency.version] if dependency.version is not None else locked.get(dependency.name, [])
