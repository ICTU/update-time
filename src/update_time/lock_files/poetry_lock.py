"""The lock Poetry writes for a project, and the versions it records for the packages it locks."""

from dataclasses import dataclass
from typing import ClassVar, Self, override
lazy from pathlib import Path

from update_time.domain.dependency import PinnedDependency
from update_time.formats.toml import TOML, is_array, is_table, load
from update_time.io.file import File, read_text

from .python_lock import UNREADABLE_VALUE, PythonLock, RecordedVersions, all_read, grouped


@dataclass(frozen=True)
class PoetryLock(PythonLock):
    """A lock Poetry writes."""

    file_name: ClassVar[str] = "poetry.lock"

    @override
    def recorded_versions(self, project_directory: str | None) -> RecordedVersions | None:
        """Return each version the lock records for each package, in lock order.

        Poetry locks one project, so the lock records the same versions whatever the directory. Poetry locks a package
        once per version, so a package it locks at a version per Python has several. Return None where there is no
        lock, or it cannot be read.
        """
        lock = _Lock.readable(self.path)
        return None if lock is None else grouped(lock.packages)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Lock(File):
    """What a lock holds: each package at the version it locks."""

    packages: tuple[PinnedDependency, ...]

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the lock at the path, raising a `ValueError` where it holds a value Update-time cannot read."""
        packages = load(read_text(path)).get("package", [])
        read_packages = all_read(_package(package) for package in packages) if is_array(packages) else None
        if read_packages is None:
            raise ValueError(UNREADABLE_VALUE)
        return cls(path=path, packages=read_packages)


def _package(value: TOML) -> PinnedDependency | None:
    """Return the package a `[[package]]` table locks, at its version, or None where the table cannot be read."""
    if not is_table(value):
        return None
    name, version = value.get("name"), value.get("version")
    return PinnedDependency(name, version) if isinstance(name, str) and isinstance(version, str) else None
