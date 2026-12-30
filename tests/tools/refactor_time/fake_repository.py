"""A stand-in for the repository's Python files, and for the language server that reads them, and a run over both."""

import io
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from fnmatch import fnmatch
from pathlib import Path
from typing import Final, NamedTuple, cast
from unittest.mock import MagicMock, Mock, patch
lazy from collections.abc import Generator, Iterable, Mapping, Sequence

from tools.refactor_time.__main__ import main

from tests.file_mocks import FakeFiles

# The module that defines the names the tests look up, and a module that uses them.
DEFINING_MODULE: Final[Path] = Path("src/pkg/mod.py")
USING_MODULE: Final[Path] = Path("src/pkg/user.py")


@contextmanager
def repository(
    files: Mapping[Path, str], *, deleted: Iterable[Path] = (), failing_writes: Iterable[OSError] = ()
) -> Generator[FakeFiles]:
    """Stand in for the repository with one that holds these files alone, and where git still lists the deleted ones."""
    listed = [*files, *deleted]

    def run_git(command: Sequence[str], **_options: object) -> Mock:
        patterns = command[command.index("--exclude-standard") + 1 :] or ["*"]
        matching = [path for path in listed if any(fnmatch(str(path), pattern) for pattern in patterns)]
        return Mock(stdout="".join(f"{path}\0" for path in matching))

    fake_files = FakeFiles(files, directories=[Path(".git")], failing_writes=failing_writes)
    with patch("subprocess.run", run_git), fake_files.patched():
        yield fake_files


@contextmanager
def answering_server(tool: str, server: Mock) -> Generator[None]:
    """Have the tool ask the server given, in place of the language server."""
    session = MagicMock(__enter__=Mock(return_value=server), __exit__=Mock(return_value=False))
    with patch(f"tools.refactor_time.{tool}.language_server", Mock(return_value=session)):
        yield


def run(*arguments: str) -> CommandRun:
    """Run the command line with the arguments."""
    output, errors = io.StringIO(), io.StringIO()
    with patch.object(sys, "argv", ["refactor-time", *arguments]), redirect_stdout(output), redirect_stderr(errors):
        try:
            status = main()
        except SystemExit as stop:  # Argparse stops a run itself
            status = cast("int", stop.code)
    return CommandRun(status, output.getvalue(), errors.getvalue())


class CommandRun(NamedTuple):
    """What a run of the command line leaves: its exit status, and what it wrote to each stream."""

    status: int
    output: str
    errors: str
