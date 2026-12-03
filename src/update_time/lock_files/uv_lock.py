"""The lock uv writes for a workspace or a script, and the versions it records for their dependencies."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, TypeIs, override

from update_time.domain.dependency import PinnedDependency
from update_time.domain.version import PEP_440
from update_time.formats.toml import is_array, is_table, load
from update_time.io.file import File, read_text, write_text

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from update_time.domain.name import DependencyName
    from update_time.domain.version import VersionString
    from update_time.formats.toml import TOML, TOMLTable

# Each version a lock records for each dependency, in the lock's order.
type RecordedVersions = dict[DependencyName, list[VersionString]]


@dataclass(frozen=True)
class UvLock:
    """A lock uv writes, read per operation, so a lock uv has rewritten reads back as it now is."""

    path: Path

    @classmethod
    def beside(cls, pyproject_toml: Path) -> Self:
        """Return the lock uv writes beside the pyproject.toml."""
        return cls(pyproject_toml.parent / "uv.lock")

    def text(self) -> str | None:
        """Return the lock's text, or None where there is no lock."""
        return read_text(self.path) if self.path.is_file() else None

    def restore(self, text: str | None) -> None:
        """Write the text back to the lock, or remove the lock where there is no text."""
        if text is None:
            self.path.unlink(missing_ok=True)
        else:
            write_text(self.path, text)

    def locked_versions(self, project_directory: str | None) -> list[PinnedDependency] | None:
        """Return the lowest version the lock records for each dependency of the project in the directory.

        Return None where there is no lock to read.
        """
        if (recorded := self.recorded_versions(project_directory)) is None:
            return None
        return [PinnedDependency(name, PEP_440.lowest(versions)) for name, versions in recorded.items()]

    def recorded_versions(self, project_directory: str | None) -> RecordedVersions | None:
        """Return each version the lock records for each dependency of the project in the directory, in lock order.

        The directory is the project's relative to the lock's, or None for a script, whose lock lists its
        dependencies in `[manifest]`. uv names a version beside a dependency where the lock holds several versions of
        its package, one per Python version or platform. A dependency without one takes each version the lock holds,
        as a script's dependency does where uv forks its resolution. Return None where there is no lock to read.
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
        locked = _grouped(
            PinnedDependency(package.name, package.version) for package in lock.packages if package.version is not None
        )
        return _grouped(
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
        read_packages = _all_read(_package(package) for package in packages) if is_array(packages) else None
        manifest_dependencies = _dependencies(manifest) if is_table(manifest) else None
        if read_packages is None or manifest_dependencies is None:
            msg = "it holds a value Update-time cannot read"
            raise ValueError(msg)
        return cls(path=path, packages=read_packages, manifest=manifest_dependencies)


def _all_read[T](values: Iterable[T | None]) -> tuple[T, ...] | None:
    """Return the values, or None where one of them is None."""
    every = tuple(values)
    read_values = tuple(value for value in every if value is not None)
    return read_values if len(read_values) == len(every) else None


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
    if (group_tables := _all_read(table if is_table(table) else None for table in tables)) is None:
        return None
    groups = (group for table in group_tables for group in table.values())
    listed = (entry.get("dependencies", []), entry.get("requirements", []), *groups)
    if (arrays := _all_read(array if is_array(array) else None for array in listed)) is None:
        return None
    return _all_read(_dependency(dependency) for array in arrays for dependency in array)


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


def _grouped(pins: Iterable[PinnedDependency]) -> RecordedVersions:
    """Return the versions of the pins, grouped by name, in the order of the pins."""
    grouped: RecordedVersions = {}
    for pin in pins:
        grouped.setdefault(pin.name, []).append(pin.version)
    return grouped


def _versions_of(dependency: _Dependency, locked: RecordedVersions) -> list[VersionString]:
    """Return the version the lock names beside the dependency, or else each version it holds of the package."""
    return [dependency.version] if dependency.version is not None else locked.get(dependency.name, [])
