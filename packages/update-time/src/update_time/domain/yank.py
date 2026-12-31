"""A version's withdrawal state."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Yank:
    """A version's withdrawal state: whether it was withdrawn — yanked on PyPI, deprecated on npm — and why."""

    yanked: bool = False
    reason: str = ""  # The maintainer's reason, empty when none was given

    @classmethod
    def from_flag(cls, *, flag: str | bool | None) -> Yank:
        """Return the state a registry's flag gives: withdrawn where it is set, for the reason it holds as text."""
        return cls(yanked=bool(flag), reason=flag if isinstance(flag, str) else "")

    def __str__(self) -> str:
        """Render the withdrawal as the maintainer's reason, quoted, or `reason not specified` when they gave none."""
        return f'"{self.reason}"' if self.reason else "reason not specified"
