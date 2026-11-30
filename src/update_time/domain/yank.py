"""A version's withdrawal state, and a source's lookup of it."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from .name import DependencyName
    from .version import VersionString

# What a source answers the yank checks about a version: whether the source withdrew it, or None where it is unknown.
type YankGetter = Callable[[DependencyName, VersionString], Yank | None]


@dataclass(frozen=True)
class Yank:
    """A version's withdrawal state: whether it was withdrawn — yanked on PyPI, deprecated on npm — and why."""

    yanked: bool = False
    reason: str = ""  # The maintainer's reason, empty when none was given

    def __str__(self) -> str:
        """Render the withdrawal as the maintainer's reason, quoted, or `reason not specified` when they gave none."""
        return f'"{self.reason}"' if self.reason else "reason not specified"
