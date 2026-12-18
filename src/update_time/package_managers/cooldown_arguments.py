"""The arguments that apply Update-time's cooldown to a package manager."""

from dataclasses import dataclass, field
from typing import Final
lazy from collections.abc import Mapping


@dataclass(frozen=True)
class CooldownArguments:
    """What a manager's command takes to apply Update-time's cooldown: options, or variables in its environment."""

    options: tuple[str, ...] = ()
    environment: Mapping[str, str] = field(default_factory=dict)


# The arguments of a command that does not pass a cooldown, as where the manager's own settings hold one.
NO_COOLDOWN: Final[CooldownArguments] = CooldownArguments()
