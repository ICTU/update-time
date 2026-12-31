"""A file system in memory, standing in for the files a run reads and writes."""

import contextlib
from collections.abc import Generator, Iterator, Mapping, MutableMapping
from pathlib import Path
from unittest.mock import patch


class FakeFiles(MutableMapping[Path, str]):
    """A file system in memory, which maps the path of each file to its text."""

    def __init__(self, files: Mapping[Path, str] | None = None) -> None:
        """Hold the files."""
        self._files = dict(files or {})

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
        """Stand in for the `Path` methods that read and write files, and make folders."""
        with (
            patch.object(Path, "read_text", autospec=True, side_effect=self._read_text),
            patch.object(Path, "write_text", autospec=True, side_effect=self._write_text),
            patch.object(Path, "mkdir", autospec=True),
        ):
            yield

    def _read_text(
        self, path: Path, encoding: str | None = None, errors: str | None = None, newline: str | None = None
    ) -> str:
        del encoding, errors  # The text is held decoded already
        if path not in self._files:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        text = self._files[path]
        # Path.read_text turns every line ending into a line feed, unless newline is ""
        return text if newline == "" else text.replace("\r\n", "\n").replace("\r", "\n")

    def _write_text(self, path: Path, text: str, *_arguments: object, **_options: object) -> int:
        self._files[path] = text
        return len(text)
