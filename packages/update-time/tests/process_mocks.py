"""Mocks of the commands Update-time runs through `subprocess.run`, and of what the runs answer."""

from typing import Final, Protocol
lazy from unittest.mock import Mock

lazy from update_time.primitives.command import Command

from .mock_calls import first_arguments


class RunStub(Protocol):
    """A stand-in for `subprocess.run`, answering a command as the tool it runs does."""

    def __call__(self, command: Command, **options: object) -> Mock:
        """Return the completed process the command gives."""


# What Update-time passes to subprocess.run besides the working directory, where it does not add environment variables.
SUBPROCESS_RUN_OPTIONS: Final[frozendict[str, bool | None]] = frozendict(
    {
        "capture_output": True,
        "text": True,
        "check": True,
        "env": None,
    }
)

# A stubbed run returns a mock of the completed process, or raises an error.
type RunAnswer = Mock | BaseException


def executed_commands(run: Mock) -> list[Command]:
    """Return the command of each call the mock of `subprocess.run` received, in the order of the calls."""
    return first_arguments(run)
