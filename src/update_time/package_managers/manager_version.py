"""How Update-time tells whether the version of a package manager can apply a cooldown."""

from dataclasses import dataclass
lazy from pathlib import Path

lazy from update_time.io.log import Logger


@dataclass(frozen=True, slots=True)
class FirstVersionWithACooldown:
    """The first version of a package manager that can apply a cooldown, and how to switch to one."""

    manager: str
    numbers: tuple[int, ...]  # The first version, as the numbers it starts with
    upgrade: str  # The command that switches to a version that can, and what it does, as the warning advises

    def admits(self, version: str, path: Path, directory: Path, log: Logger) -> bool:
        """Return whether the version the manager reports in the directory can apply a cooldown to the file.

        Update-time warns where the manager reports what is not a version, and where it reports an earlier version.
        """
        numbers = version.split(".")[: len(self.numbers)]
        if not all(number.isdigit() for number in numbers):
            log.tool_version_unknown(self.manager, directory, f"it printed {version}, which is not a version")
            return False
        if tuple(map(int, numbers)) >= self.numbers:
            return True
        log.manager_without_a_cooldown(path, self.manager, directory, version, self.upgrade)
        return False
