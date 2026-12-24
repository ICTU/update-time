"""A stand-in for the repository's Python files, and for the language server that reads them."""

from contextlib import contextmanager
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock, Mock, patch
lazy from collections.abc import Generator, Mapping

from tests.file_mocks import FakeFiles

# The module that defines the names the tests look up, and a module that uses them.
DEFINING_MODULE: Final[Path] = Path("src/pkg/mod.py")
USING_MODULE: Final[Path] = Path("src/pkg/user.py")


@contextmanager
def repository(files: Mapping[Path, str]) -> Generator[FakeFiles]:
    """Stand in for the repository with one that holds these files alone."""
    fake_files = FakeFiles(files)
    python_files = [path for path in files if path.suffix == ".py"]
    with patch("tools.definitions._python_files", Mock(return_value=python_files)), fake_files.patched():
        yield fake_files


@contextmanager
def answering_server(tool: str, server: Mock) -> Generator[None]:
    """Have the tool ask the server given, in place of the language server."""
    session = MagicMock(__enter__=Mock(return_value=server), __exit__=Mock(return_value=False))
    with patch(f"tools.{tool}.language_server", Mock(return_value=session)):
        yield
