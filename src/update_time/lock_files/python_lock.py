"""Python locks: the versions they record, and the helpers their readers gather them with."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar, Final, Self
lazy from collections.abc import Iterable
lazy from pathlib import Path

from update_time.domain.dependency import PinnedDependency
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.version import PEP_440, VersionString
from update_time.formats.toml import TOMLTable, is_array, is_table
from update_time.io.file import read_text, write_text
from update_time.primitives.iterables import all_or_none

# Each version a lock records for each dependency, in the lock's order.
type RecordedVersions = dict[DependencyName, list[VersionString]]

# Why a lock that holds a value of another type than its manager writes cannot be read.
UNREADABLE_VALUE: Final[str] = "it holds a value Update-time cannot read"


@dataclass(frozen=True)
class PythonLock(ABC):
    """A lock that a Python package manager writes, read per operation, so a lock it rewrote reads back as it now is."""

    file_name: ClassVar[str]  # The manager writes its lock under this name, beside the pyproject.toml
    path: Path

    @classmethod
    def beside(cls, pyproject_toml: Path) -> Self:
        """Return the lock the manager writes beside the pyproject.toml."""
        return cls(pyproject_toml.parent / cls.file_name)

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

        Return None where there is no lock, or it cannot be read.
        """
        recorded = self.recorded_versions(project_directory)
        return None if recorded is None else lowest_versions(recorded)

    @abstractmethod
    def recorded_versions(self, project_directory: str | None) -> RecordedVersions | None:
        """Return each version the lock records for each dependency of the project in the directory, in lock order.

        Return None where there is no lock, or it cannot be read.
        """


def lowest_versions(recorded: RecordedVersions) -> list[PinnedDependency]:
    """Return the lowest of the versions recorded for each dependency."""
    return [PinnedDependency(name, PEP_440.lowest(versions)) for name, versions in recorded.items()]


def recorded_versions_of(recorded: RecordedVersions, dependency: DependencyName) -> list[VersionString]:
    """Return each version recorded for the dependency, under whichever spelling of its name the lock writes."""
    by_name = {normalized_python_name(name): versions for name, versions in recorded.items()}
    return by_name.get(normalized_python_name(dependency), [])


def package_tables(lock: TOMLTable) -> tuple[TOMLTable, ...] | None:
    """Return the lock's `[[package]]` tables, or None where its packages are not an array of tables."""
    packages = lock.get("package", [])
    return all_or_none(package if is_table(package) else None for package in packages) if is_array(packages) else None


def grouped(pins: Iterable[PinnedDependency]) -> RecordedVersions:
    """Return the versions of the pins, grouped by name, in the order of the pins."""
    versions: RecordedVersions = {}
    for pin in pins:
        versions.setdefault(pin.name, []).append(pin.version)
    return versions
