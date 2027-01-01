"""A file system in memory, standing in for the files a run reads and writes."""

import contextlib
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, MutableMapping
from pathlib import Path
from typing import Final
from unittest.mock import patch

# The method that finds files on disk, which `FakeFiles.patched` replaces.
_REAL_GLOB: Final[Callable[[Path, str], Iterator[Path]]] = Path.glob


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
        self.remove_errors: dict[Path, Exception] = {}  # The error removing a file raises, by the file's path.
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

    def replace_all(self, files: Mapping[Path, str]) -> None:
        """Hold the files in place of the ones held before."""
        self._files = dict(files)

    @contextlib.contextmanager
    def patched(self) -> Generator[None]:
        """Stand in for the `Path` methods that find, read, write, replace, and remove files, and make folders."""
        with (
            patch.object(Path, "read_text", autospec=True, side_effect=self._read_text),
            patch.object(Path, "write_text", autospec=True, side_effect=self._write_text),
            patch.object(Path, "replace", autospec=True, side_effect=self._replace),
            patch.object(Path, "unlink", autospec=True, side_effect=self._unlink),
            patch.object(Path, "exists", autospec=True, side_effect=self._exists),
            patch.object(Path, "is_file", autospec=True, side_effect=lambda path: path in self._files),
            patch.object(Path, "mkdir", autospec=True),
            patch.object(Path, "glob", autospec=True, side_effect=self._glob),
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

    def _replace(self, path: Path, target: Path) -> Path:
        self._files[target] = self._files.pop(path)
        return target

    def _unlink(self, path: Path, *, missing_ok: bool = False) -> None:
        if (error := self.remove_errors.get(path)) is not None:
            raise error
        if path not in self._files and not missing_ok:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        self._files.pop(path, None)

    def _exists(self, path: Path) -> bool:
        return path in self._files or path in self._directories

    def _glob(self, path: Path, pattern: str, *_arguments: object, **_options: object) -> list[Path]:
        _REAL_GLOB(path, pattern)  # Raises on a pattern it refuses. Only iterating the result would read the disk.
        known = [*self._files, *self._directories]
        entries = {entry for name in known for entry in (name, *name.parents) if entry.is_relative_to(path)}
        return sorted(entry for entry in entries if entry.relative_to(path).full_match(pattern))
