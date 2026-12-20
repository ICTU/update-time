"""The settings of a package manager that Update-time reads."""

from dataclasses import dataclass
lazy from pathlib import Path

from update_time.io.process import result_or_failure
from update_time.primitives.command import Command


@dataclass(frozen=True)
class ConfigKeys:
    """Keys of a manager's config, the command that reads them, and how it reports a key unset."""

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
    """A manager's settings that Update-time cannot read, and why."""

    setting: str  # The setting Update-time tried to read
    reason: str
