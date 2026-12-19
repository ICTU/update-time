"""Read whether the settings of a package manager hold a cooldown of its own."""

from dataclasses import dataclass
lazy from pathlib import Path

from update_time.io.process import result_or_failure
from update_time.primitives.command import Command
lazy from update_time.io.log import Logger


@dataclass(frozen=True)
class ConfiguredCooldown:
    """The config keys that hold a manager's cooldown, the command that reads them, and how it reports them unset."""

    config_command: Command
    keys: tuple[str, ...]
    unset: str  # What the command prints for a key that is not set
    unset_failure: str | None = None  # What the command fails with for a key that is not set, if it fails

    def setting(self, directory: Path) -> str | UnreadableSettings | None:
        """Return the first of the keys that the config in the directory sets, if any, or why the manager cannot say.

        The config command reports the effective value from the whole config cascade, so a key that the project or
        the user sets counts.
        """
        for key in self.keys:
            result = result_or_failure(Command(*self.config_command, key), directory)
            if isinstance(result, str):
                if self.unset_failure and self.unset_failure in result:
                    continue
                return UnreadableSettings(key, result)
            if result.stdout.strip() != self.unset:
                return key
        return None


@dataclass(frozen=True, slots=True)
class UnreadableSettings:
    """A manager's settings that do not say whether they hold a cooldown, and why."""

    setting: str  # The setting that would hold the cooldown
    reason: str


def holds_a_cooldown(configured: str | UnreadableSettings | None, path: Path, manager: str, log: Logger) -> bool:
    """Return whether the manager's settings hold the file's cooldown, logging the setting or why they cannot say."""
    match configured:
        case str():
            log.project_cooldown(path, f"{manager} {configured}")
            return True
        case UnreadableSettings(key, reason):
            log.settings_unreadable(path, manager, key, reason)
    return False
