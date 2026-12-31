"""The locks of Poetry and PDM, which list the packages they lock without the projects that depend on them."""

from dataclasses import dataclass
from typing import ClassVar, Self, override
lazy from pathlib import Path

from update_time.domain.dependency import PinnedDependency
from update_time.formats.toml import TOMLTable, load
from update_time.io.file import File, read_text
from update_time.primitives.iterables import all_or_none

from .python_lock import UNREADABLE_VALUE, PythonLock, RecordedVersions, grouped, package_tables


@dataclass(frozen=True, slots=True, kw_only=True)
class _FlatLock(PythonLock):
    """A lock that records the same versions for every project it locks."""

    @override
    def recorded_versions(self, project_directory: str | None) -> RecordedVersions | None:
        """Return each version the lock records for each package, in lock order.

        A package locked at a version per Python has several. Return None where there is no lock, or it cannot be
        read.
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
        tables = package_tables(load(read_text(path)))
        read_packages = None if tables is None else all_or_none(_package(table) for table in tables)
        if read_packages is None:
            raise ValueError(UNREADABLE_VALUE)
        return cls(path=path, packages=read_packages)


def _package(table: TOMLTable) -> PinnedDependency | None:
    """Return the package a `[[package]]` table locks, at its version, or None where the table cannot be read."""
    name, version = table.get("name"), table.get("version")
    return PinnedDependency(name, version) if isinstance(name, str) and isinstance(version, str) else None


@dataclass(frozen=True)
class PoetryLock(_FlatLock):
    """A lock Poetry writes for a project."""

    file_name: ClassVar[str] = "poetry.lock"


@dataclass(frozen=True)
class PdmLock(_FlatLock):
    """A lock PDM writes for a project or a workspace."""

    file_name: ClassVar[str] = "pdm.lock"
