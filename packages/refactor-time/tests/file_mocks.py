"""Mocks of the files a run reads and writes: a file system in memory, and patches of `pathlib.Path`."""

import contextlib
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, MutableMapping
from pathlib import Path
from typing import TypeVar, cast
from unittest.mock import Mock, patch

_Decorated = TypeVar("_Decorated", bound="Callable[..., object]")


def patch_pathlib_path(**methods_and_return_values: object) -> Callable[[_Decorated], _Decorated]:
    """Patch each named pathlib.Path method to return its value, as a decorator on a test method or class."""

    def decorate(target: _Decorated) -> _Decorated:
        decorated = target
        for method, return_value in methods_and_return_values.items():
            decorated = cast("_Decorated", patch(f"pathlib.Path.{method}", Mock(return_value=return_value))(decorated))
        return decorated

    return decorate


class FakeFiles(MutableMapping[Path, str]):
    """A file system in memory, which maps the path of each file to its text, and holds the directories."""

    def __init__(
        self,
        files: Mapping[Path, str] | None = None,
        *,
        directories: Iterable[Path] = (),
        failing_writes: Iterable[OSError] = (),
    ) -> None:
        """Hold the files, the directories, and the errors the first writes raise, each after leaving half its text.

        Each of the first writes raises the next of the errors, and the writes after them succeed.
        """
        self._files = dict(files or {})
        self.read_errors: dict[Path, Exception] = {}  # The error reading a file raises, by the file's path.
        self.write_errors: dict[Path, Exception] = {}  # The error writing a file raises, by the file's path.
        self.written_paths: list[Path] = []  # The paths of the files written to, in the order of the writes.
        self._directories = set(directories)
        self._failing_writes = list(failing_writes)

    def __getitem__(self, path: Path) -> str:
        """Return the text of the file."""
        return self._files[path]

    def __setitem__(self, path: Path, text: str) -> None:
        """Hold the text as the file's."""
        self._files[path] = text

    def __delitem__(self, path: Path) -> None:
        """Remove the file."""
        del self._files[path]

    def __iter__(self) -> Iterator[Path]:
        """Return an iterator over the paths of the files."""
        return iter(self._files)

    def __len__(self) -> int:
        """Return the number of files."""
        return len(self._files)

    @contextlib.contextmanager
    def patched(self) -> Generator[None]:
        """Stand in for the `Path` methods that find, read, and write files, and make folders."""
        with (
            patch.object(Path, "read_text", autospec=True, side_effect=self._read_text),
            patch.object(Path, "write_text", autospec=True, side_effect=self._write_text),
            patch.object(Path, "exists", autospec=True, side_effect=self._exists),
            patch.object(Path, "is_file", autospec=True, side_effect=lambda path: path in self._files),
            patch.object(Path, "mkdir", autospec=True),
        ):
            yield

    def _read_text(
        self, path: Path, encoding: str | None = None, errors: str | None = None, newline: str | None = None
    ) -> str:
        del encoding, errors  # The text is held decoded already
        if (error := self.read_errors.get(path)) is not None:
            raise error
        if path not in self._files:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        text = self._files[path]
        # Path.read_text turns every line ending into a line feed, unless newline is ""
        return text if newline == "" else text.replace("\r\n", "\n").replace("\r", "\n")

    def _write_text(self, path: Path, text: str, *_arguments: object, **_options: object) -> int:
        if (error := self.write_errors.get(path)) is not None:
            raise error
        self.written_paths.append(path)
        if self._failing_writes:
            self._files[path] = text[: len(text) // 2]
            raise self._failing_writes.pop(0)
        self._files[path] = text
        return len(text)

    def _exists(self, path: Path) -> bool:
        return path in self._files or path in self._directories
