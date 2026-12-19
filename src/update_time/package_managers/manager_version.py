"""How Update-time tells whether the version of a package manager can apply a cooldown."""

import re
from dataclasses import dataclass
from typing import Final
lazy from pathlib import Path

from update_time.io.process import is_installed, tool_version
lazy from update_time.io.log import Logger

# The version a manager prints, as `Poetry (version 2.5.3)`, `Poetry version 1.1.15`, or `PDM, version 2.29.8`.
_VERSION: Final[re.Pattern[str]] = re.compile(r"version (?P<version>[^)\s]+)")


@dataclass(frozen=True, slots=True)
class FirstVersionWithACooldown:
    """The first version of a package manager that can apply a cooldown, and how to switch to one."""

    manager: str
    numbers: tuple[int, ...]  # The first version, as the numbers it starts with
    upgrade: str  # The command that switches to a version that can, and what it does, as the warning advises

    def rules_out_the_update(self, file: Path, log: Logger) -> bool:
        """Return whether the installed manager's version rules out updating the file, warning why where it does."""
        if not is_installed(self.manager):
            return False
        directory = file.parent
        if (version := reported_version(self.manager, directory)) is None:
            return True
        return not self._admits(version, file, directory, log)

    def _admits(self, version: str, path: Path, directory: Path, log: Logger) -> bool:
        """Return whether the version the manager reports in the directory can apply a cooldown to the file.

        Update-time warns where the manager reports what is not a version, and where it reports an earlier version.
        """
        if _numbers(version, len(self.numbers)) is None:
            log.tool_version_unknown(self.manager, directory, f"it printed {version}, which is not a version")
            return False
        if reaches(version, self.numbers):
            return True
        log.manager_without_a_cooldown(path, self.manager, directory, version, self.upgrade)
        return False


def reported_version(manager: str, directory: Path) -> str | None:
    """Return the version the manager reports in the directory, or None where it reports none."""
    if (printed := tool_version(manager, directory)) is None:
        return None
    return match["version"] if (match := _VERSION.search(printed)) else printed


def _numbers(version: str, count: int) -> tuple[int, ...] | None:
    """Return the first numbers of the version, or None where they are not numbers."""
    numbers = version.split(".")[:count]
    return tuple(map(int, numbers)) if all(number.isdigit() for number in numbers) else None


def reaches(version: str, numbers: tuple[int, ...]) -> bool:
    """Return whether the version is at least the version the numbers start, and False where it is not a version."""
    return (read := _numbers(version, len(numbers))) is not None and read >= numbers
