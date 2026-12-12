"""The outcome of looking something up: what was found, or why nothing was."""

from dataclasses import dataclass
from functools import cached_property
from typing import Protocol
lazy from collections.abc import Callable


class Lookup[T](Protocol):
    """What a lookup found, with the reason it failed when it found nothing."""

    @property
    def value(self) -> T | None:
        """Return what the lookup found, or None."""

    @property
    def reason(self) -> str:
        """Return why the lookup found nothing, or nothing when it found something."""


@dataclass(frozen=True)
class LookedUp[T]:
    """A lookup made at once: what it found, with the reason it failed when it found nothing."""

    value: T | None
    reason: str = ""
    absent: bool = False  # Whether the source answered that what was looked up does not exist

    def failure[Other](self) -> LookedUp[Other]:
        """Return why this lookup found nothing, as a lookup of whatever type the caller returns."""
        return LookedUp(None, self.reason, absent=self.absent)


@dataclass(frozen=True, init=False)
class DeferredLookup[T, *Arguments]:
    """A lookup made the first time its outcome is read, so an outcome nobody reads costs nothing.

    Lookups of one function and its arguments compare equal.
    """

    _look_up: Callable[[*Arguments], LookedUp[T]]
    _arguments: tuple[*Arguments]

    def __init__(self, look_up: Callable[[*Arguments], LookedUp[T]], *arguments: *Arguments) -> None:
        """Remember how to look the thing up."""
        object.__setattr__(self, "_look_up", look_up)
        object.__setattr__(self, "_arguments", arguments)

    @property
    def value(self) -> T | None:
        """Return what the lookup found, or None."""
        return self._outcome.value

    @cached_property
    def _outcome(self) -> LookedUp[T]:
        """Look the thing up, once."""
        return self._look_up(*self._arguments)

    @property
    def reason(self) -> str:
        """Return why the lookup found nothing, or nothing when it found something."""
        return self._outcome.reason
