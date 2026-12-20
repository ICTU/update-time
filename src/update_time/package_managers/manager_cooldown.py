"""The arguments that pass Update-time's cooldown to a package manager, unless its settings hold one."""

from dataclasses import dataclass, field
from typing import Final
lazy from collections.abc import Callable, Mapping
lazy from pathlib import Path

from update_time.domain.cooldown import COOLDOWN
lazy from update_time.io.log import Logger

from .manager_settings import UnreadableSettings


@dataclass(frozen=True)
class CooldownArguments:
    """What a manager's command takes to apply Update-time's cooldown: options, or variables in its environment."""

    options: tuple[str, ...] = ()
    environment: Mapping[str, str] = field(default_factory=dict)


# The arguments of a command that does not pass a cooldown, as where the manager's own settings hold one.
NO_COOLDOWN: Final[CooldownArguments] = CooldownArguments()


@dataclass(frozen=True, slots=True, kw_only=True)
class ManagerCooldown:
    """How a manager takes Update-time's cooldown, and where a project sets a cooldown of its own."""

    # The setting that holds the project's own cooldown, None where none does, or why the settings cannot say
    setting: Callable[[Path], str | UnreadableSettings | None]
    arguments: Callable[[int], CooldownArguments]

    def arguments_for(self, path: Path, manager: str, log: Logger) -> CooldownArguments:
        """Return the arguments that apply Update-time's cooldown, or log the project's own and return none.

        Where the settings cannot say whether they hold a cooldown, Update-time warns and applies its own.
        """
        match self.setting(path.parent):
            case str() as configured:
                log.project_cooldown(path, f"{manager} {configured}")
                return NO_COOLDOWN
            case UnreadableSettings(key, reason):
                log.settings_unreadable(path, manager, key, reason)
        return self.arguments(COOLDOWN.get())
