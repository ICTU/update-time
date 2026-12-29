"""Read the files Update-time reads whole, write the ones it changes, and hold the files another tool runs with."""

import tempfile
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Self
lazy from collections.abc import Callable, Generator

from update_time.primitives.line import Line, located_lines

from .log import FileContent, Logger, WriteFailureConsequence


@dataclass(frozen=True)
class File(ABC):
    """A file at its path, read whole, once, which `readable` passes over where the read fails."""

    path: Path

    @classmethod
    def readable(cls, path: Path, report: Callable[[Path, OSError | ValueError], None] | None = None) -> Self | None:
        """Return the file, or None where it cannot be read, after reporting why where a report is given."""
        try:
            return cls.read(path)
        except (OSError, ValueError) as error:
            if report is not None:
                report(path, error)
            return None

    @classmethod
    @abstractmethod
    def read(cls, path: Path) -> Self:
        """Return the file at the path, raising an `OSError` or a `ValueError` where it cannot be read."""


def rewrite_file(path: Path, transform: Callable[[list[Line]], list[str]], logger: Logger) -> list[Line]:
    """Write back the lines that `transform` makes of the file's lines where they changed, and return the new lines.

    Each line keeps its own ending, so a file's CRLF endings and a missing final newline survive the rewrite. A file
    that cannot be read is warned about, and has no lines. A file that cannot be written is reported, and has its old
    lines. A file whose old text cannot be written back either has no lines.
    """
    logger.path(path)
    if (text := readable_text(path, logger, FileContent.DEPENDENCIES)) is None:
        return []
    old_lines = text.splitlines(keepends=True)
    new_lines = transform(located_lines(path, old_lines))
    if old_lines == new_lines:
        return located_lines(path, new_lines)
    result = overwrite(path, text, "".join(new_lines), logger, WriteFailureConsequence.REFERENCES)
    if result is WriteResult.WRITTEN:
        return located_lines(path, new_lines)
    if result is WriteResult.NOT_WRITTEN:
        return located_lines(path, old_lines)
    return []


def readable_text(path: Path, logger: Logger, content: FileContent) -> str | None:
    """Return the file's text, or None where it cannot be read, after warning why."""
    try:
        return read_text(path)
    except (OSError, UnicodeDecodeError) as error:
        logger.unreadable_file(path, error, content)
        return None


def read_text(path: Path) -> str:
    """Return the text the file holds, its line endings as they are, so the text writes back as it was."""
    return path.read_text(newline="")


def overwrite(
    path: Path, old_text: str, new_text: str, logger: Logger, consequence: WriteFailureConsequence
) -> WriteResult:
    """Write the new text over the old text the file holds, and write the old text back where the write fails.

    A write that fails at once, as on a read-only file, leaves the old text in place. A write that fails partway has
    emptied the file, so the old text fits in the space it held, as on a full disk. A failed write is reported with
    what it leaves as it was, and a failed write-back as a file that was not restored.
    """
    try:
        write_text(path, new_text)
    except OSError as error:
        return _write_back(path, old_text, error, logger, consequence)
    return WriteResult.WRITTEN


def write_text(path: Path, text: str) -> None:
    """Write the text to the file."""
    path.write_text(text)


def _write_back(
    path: Path, old_text: str, error: OSError, logger: Logger, consequence: WriteFailureConsequence
) -> WriteResult:
    """Write the old text back after the write failed with the error, and report what the file holds."""
    try:
        if not _holds(path, old_text):
            write_text(path, old_text)
    except OSError as write_back_error:
        logger.file_not_restored(path, write_back_error)
        return WriteResult.NOT_RESTORED
    logger.file_not_written(path, error, consequence)
    return WriteResult.NOT_WRITTEN


def _holds(path: Path, text: str) -> bool:
    """Return whether the file holds the text, after a write to it failed."""
    try:
        return read_text(path) == text
    except OSError, UnicodeDecodeError:
        return False


class WriteResult(Enum):
    """What a write left the file holding."""

    WRITTEN = auto()  # The new text
    NOT_WRITTEN = auto()  # The old text, written back
    NOT_RESTORED = auto()  # Neither


def parse_error(file_format: str) -> ValueError:
    """Return the error saying that a file's text is not valid in the format."""
    return ValueError(f"it is not valid {file_format}")


def read_bytes(path: Path) -> bytes:
    """Return the bytes the file holds."""
    return path.read_bytes()


@contextmanager
def temporary_file(suffix: str, text: str = "") -> Generator[Path]:
    """Hold a file with the suffix and the text while the context is open, and remove the file once it closes."""
    with tempfile.NamedTemporaryFile("w", suffix=suffix, delete_on_close=False) as file:
        file.write(text)
        file.close()
        yield Path(file.name)
