"""Read the files Update-time reads whole, and rewrite the ones it changes line by line."""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Self

from update_time.primitives.line import located_lines

from .log import FileContent

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from update_time.primitives.line import Line

    from .log import Logger


class File(ABC):
    """A file read whole, once, which `readable` passes over where the read fails."""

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
    that cannot be read is warned about, and has no lines.
    """
    logger.path(path)
    if (text := readable_text(path, logger, FileContent.DEPENDENCIES)) is None:
        return []
    old_lines = text.splitlines(keepends=True)
    new_lines = transform(located_lines(path, old_lines))
    if old_lines != new_lines:
        path.write_text("".join(new_lines))
    return located_lines(path, new_lines)


def readable_text(path: Path, logger: Logger, content: FileContent) -> str | None:
    """Return the file's text, or None where it cannot be read, after warning why."""
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError) as error:
        logger.unreadable_file(path, error, content)
        return None
