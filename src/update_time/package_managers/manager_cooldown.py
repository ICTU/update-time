"""How a package manager takes Update-time's cooldown, unless a project sets a cooldown of its own."""

from dataclasses import dataclass
lazy from collections.abc import Callable
lazy from pathlib import Path

from update_time.domain.cooldown import COOLDOWN
lazy from update_time.io.log import Logger

from .configured_cooldown import UnreadableSettings, holds_a_cooldown
from .cooldown_arguments import NO_COOLDOWN, CooldownArguments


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
        if holds_a_cooldown(self.setting(path.parent), path, manager, log):
            return NO_COOLDOWN
        return self.arguments(COOLDOWN.get())
