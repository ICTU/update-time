"""The settings of a package manager that Update-time reads."""

import re
from dataclasses import dataclass
from typing import Final
lazy from pathlib import Path

from update_time.io.process import result_or_failure
from update_time.primitives.command import Command
lazy from update_time.io.log import Logger

# An exemption in the JSON array that a manager prints.
_JSON_EXEMPTION: Final[re.Pattern[str]] = re.compile(r'"([^"]+)"')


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


@dataclass(frozen=True)
class ExemptionsKey:
    """The key of a manager's config that holds the packages exempt from a cooldown, and the command that reads it."""

    config_command: Command
    key: str
    exemption_pattern: re.Pattern[str] = _JSON_EXEMPTION  # An exemption in what the command prints

    def exemptions(self, pins: list[str], path: Path, manager: str, log: Logger) -> list[str]:
        """Return the packages that the manager's settings exempt and the pins, warning where it does not report them.

        The exemptions that Update-time passes to a manager replace the ones its settings hold.
        """
        result = result_or_failure(Command(*self.config_command, self.key), path.parent)
        if isinstance(result, str):
            log.settings_unreadable(path, manager, self.key, result)
            return pins
        return list(dict.fromkeys([*self.exemption_pattern.findall(result.stdout), *pins]))
