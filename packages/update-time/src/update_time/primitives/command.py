"""An external command, and the outcome of running it."""

from dataclasses import dataclass
from itertools import pairwise
from typing import Self


class Command(tuple[str, ...]):
    """An external command, as the sequence of words a shell would run."""

    __slots__ = ()

    def __new__(cls, *words: str) -> Self:
        """Create the command from the executable and the arguments to run it with."""
        return super().__new__(cls, words)

    def __str__(self) -> str:
        """Render the command as the command line it runs."""
        return " ".join(self)

    @property
    def executable(self) -> str:
        """Return the executable the command runs, the first of its words."""
        return self[0]

    def has_option(self, option: str) -> bool:
        """Return whether the command holds the option, written `--option value` or `--option=value`."""
        return any(word == option or word.startswith(f"{option}=") for word in self)

    def option_values(self, option: str) -> list[str]:
        """Return the value of each occurrence of the option, written `--option value` or `--option=value`."""
        separate = [value for word, value in pairwise(self) if word == option]
        return [*separate, *(word.removeprefix(f"{option}=") for word in self if word.startswith(f"{option}="))]

    def without_option(self, option: str) -> Command:
        """Return the command without each occurrence of the option, written `--option value` or `--option=value`."""
        words: list[str] = []
        remaining = iter(self)
        for word in remaining:
            if word == option:
                next(remaining, None)
            elif not word.startswith(f"{option}="):
                words.append(word)
        return Command(*words)


@dataclass(frozen=True)
class Result:
    """The outcome of running a command: its captured output and whether it succeeded."""

    stdout: str
    stderr: str
    succeeded: bool  # Whether the process exited with status 0 (and its executable was found).

    def __post_init__(self) -> None:
        """Drop the trailing newline a command's captured stderr ends with.

        Trimming it here rather than where the stderr is reported means a command whose stderr is only whitespace
        counts as having written nothing, instead of being reported as having written an empty line.
        """
        object.__setattr__(self, "stderr", self.stderr.rstrip())

    @property
    def error(self) -> str:
        """Return the first line the command printed on stderr, or else on stdout, where a failed run says why."""
        return next(iter((self.stderr or self.stdout).strip().splitlines()), "")
