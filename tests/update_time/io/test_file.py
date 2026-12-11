"""Unit tests for reading and writing files, with file I/O mocked."""

import errno
from pathlib import Path
from typing import Final, Self, override
from unittest.mock import Mock

from mutation_time.mutation import kills
from update_time.io.file import (
    File,
    WriteResult,
    _holds,
    _write_back,
    overwrite,
    readable_text,
    rewrite_file,
)
from update_time.io.log import FileContent, Logger, WriteFailureConsequence, get_logger
lazy from update_time.primitives.line import Line

from tests.file_mocks import FULL_DISK, FakeFiles
from tests.update_time.base_test_cases import LoggingTestCase

_LOG: Final[Logger] = get_logger("file")
_DOCKERFILE: Final[Path] = Path("Dockerfile")


class ReadableFileTest(LoggingTestCase):
    """Unit tests for reading a file whole, or passing over it where the read fails."""

    @kills.replace(
        File.readable,
        "except (OSError, ValueError) as error:",
        "except ValueError as error:",
        "a file without read permission stops the updater that reads it",
        raises="PermissionError: [Errno 13] Permission denied: 'pom.xml'",
        case="a read error",
    )
    @kills.replace(
        File.readable,
        "except (OSError, ValueError) as error:",
        "except OSError as error:",
        "a file that does not parse stops the updater that reads it",
        raises="ValueError: not valid XML",
        case="a parse error",
    )
    @kills.delete_statement(
        File.readable,
        "report(path, error)",
        "a file that cannot be read is passed over without the report its reader asked for",
        case="a read error",
    )
    @kills.force_true(
        File.readable,
        "report is not None",
        "the run ends at a file it cannot read, where the reader does not ask for a report",
        raises="TypeError: 'NoneType' object is not callable",
        case="no report asked for",
    )
    def test_a_file_that_cannot_be_read_is_passed_over_after_the_report_asked_for(self):
        """Test that a file whose read fails is None, reported with the error where its reader asks for a report."""
        path = Path("pom.xml")
        denied = PermissionError(13, "Permission denied", "pom.xml")
        for case, (error, report) in {
            "a read error": (denied, Mock()),
            "a parse error": (ValueError("not valid XML"), Mock()),
            "no report asked for": (denied, None),
        }.items():
            with self.subTest(case=case):
                _UnreadableFile.error = error
                self.assertIsNone(_UnreadableFile.readable(path, report))
                if report is not None:
                    report.assert_called_once_with(path, error)


class _UnreadableFile(File):
    """A file whose read raises the error the test sets."""

    error: Exception = OSError()

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Raise the error the test sets."""
        raise cls.error


class RewriteFileTest(LoggingTestCase):
    """Unit tests for `rewrite_file`'s read/transform/write cycle."""

    def test_line_endings_preserved(self):
        """Test that a rewrite keeps a file's CRLF line endings, and ends its last line as the file ended it."""
        for case, (text, rewritten) in {
            "CRLF line endings": ("first\r\nsecond\r\n", "first\r\nthird\r\n"),
            "no final newline": ("first\nsecond", "first\nthird"),
        }.items():
            with self.subTest(case):
                self.assertEqual(_rewritten_text(text), rewritten)

    @kills.replace(
        readable_text,
        "except (OSError, UnicodeDecodeError) as error:",
        "except OSError as error:",
        "a file that is not UTF-8 stops the updater that reads it",
        raises="UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
        case="a file that is not UTF-8",
    )
    @kills.replace(
        readable_text,
        "except (OSError, UnicodeDecodeError) as error:",
        "except UnicodeDecodeError as error:",
        "a file without read permission stops the updater that reads it",
        raises="PermissionError: [Errno 13] Permission denied: 'Dockerfile'",
        case="a file without read permission",
    )
    @kills.delete(
        readable_text,
        "logger.unreadable_file(path, error, content)",
        "the updater skips an unreadable file without a word",
        case="a file without read permission",
    )
    @kills.replace(
        rewrite_file,
        "if (text := readable_text(path, logger, FileContent.DEPENDENCIES)) is None:\n        return []",
        "text = readable_text(path, logger, FileContent.DEPENDENCIES)",
        "the rewrite goes on with a file it cannot read",
        raises="AttributeError: 'NoneType' object has no attribute 'splitlines'",
        case="a file without read permission",
    )
    def test_a_file_that_cannot_be_read_is_reported_and_left_as_it_is(self):
        """Test that a file the rewrite cannot read is reported and left as it is, and that its lines are empty."""
        for case, error in {
            "a file without read permission": PermissionError(13, "Permission denied", "Dockerfile"),
            "a file that is not UTF-8": UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        }.items():
            with self.subTest(case):
                files = FakeFiles({_DOCKERFILE: "first\nsecond\n"})
                files.read_errors[_DOCKERFILE] = error
                with files.patched():
                    self.assertEqual(rewrite_file(_DOCKERFILE, _rewrite_second_line, _LOG), [])
                self.assertEqual(files.written_paths, [])
                self.assert_unreadable_file_logged(_DOCKERFILE, FileContent.DEPENDENCIES, error)

    @kills.replace(
        rewrite_file,
        "return located_lines(path, old_lines)",
        "return located_lines(path, new_lines)",
        "a failed rewrite has the yank and vulnerability checks judge versions the file does not hold",
        case="a write that fails partway, as on a full disk",
    )
    @kills.force_true(
        _write_back,
        "not _holds(path, old_text)",
        "a file that a write failed to change is written back, and reported as not restored where that fails too",
        case="a write that fails at once, as on a read-only file",
    )
    @kills.replace(
        _holds,
        "return read_text(path) == text",
        "return path.read_text() == text",
        "a file with CRLF line endings that a write failed to change reads as changed, and is reported as not restored",
        case="a write that fails at once, on a file with CRLF line endings",
    )
    def test_a_file_whose_write_fails_keeps_its_text_and_is_reported(self):
        """Test that a file whose rewrite fails keeps its text and lines and is reported."""
        lf, crlf = "first\nsecond\n", "first\r\nsecond\r\n"
        denied = PermissionError(errno.EACCES, "Permission denied")
        for case, (text, files, error) in {
            "a write that fails partway, as on a full disk": (
                lf,
                FakeFiles({_DOCKERFILE: lf}, failing_writes=[FULL_DISK]),
                FULL_DISK,
            ),
            "a write that fails at once, as on a read-only file": (lf, _read_only(lf, denied), denied),
            "a write that fails at once, on a file with CRLF line endings": (crlf, _read_only(crlf, denied), denied),
        }.items():
            with self.subTest(case):
                with files.patched():
                    lines = rewrite_file(_DOCKERFILE, _rewrite_second_line, _LOG)
                self.assertEqual(files[_DOCKERFILE], text)
                self.assertEqual([line.text for line in lines], text.splitlines(keepends=True))
                self.assert_file_not_written_logged(_DOCKERFILE, error, WriteFailureConsequence.REFERENCES)

    @kills.replace(
        rewrite_file,
        "old_lines)\n    return []",
        "old_lines)\n    return located_lines(path, old_lines)",
        "a file whose write-back fails has the yank and vulnerability checks judge versions it no longer holds",
    )
    @kills.replace(
        _write_back,
        "return WriteResult.NOT_RESTORED",
        "return WriteResult.NOT_WRITTEN",
        "a failed write-back reads as a failed write that left the file as it was",
    )
    def test_a_file_whose_write_back_fails_as_well_is_reported_as_not_restored(self):
        """Test that a file whose rewrite and write-back both fail is reported as not restored, and has no lines."""
        with FakeFiles({_DOCKERFILE: "first\nsecond\n"}, failing_writes=[FULL_DISK, FULL_DISK]).patched():
            lines = rewrite_file(_DOCKERFILE, _rewrite_second_line, _LOG)
        self.assertEqual(lines, [])
        self.assert_file_not_restored_logged(_DOCKERFILE, FULL_DISK)


def _rewritten_text(text: str) -> str:
    """Return the text of a file holding the text after a rewrite of its second line."""
    files = FakeFiles({_DOCKERFILE: text})
    with files.patched():
        rewrite_file(_DOCKERFILE, _rewrite_second_line, _LOG)
    return files[_DOCKERFILE]


def _rewrite_second_line(lines: list[Line]) -> list[str]:
    """Return the lines with `second` replaced by `third`, standing in for a transform that rewrites a reference."""
    return [line.text.replace("second", "third") for line in lines]


def _read_only(text: str, error: OSError) -> FakeFiles:
    """Return files holding a Dockerfile with the text, which raises the error when written to."""
    files = FakeFiles({_DOCKERFILE: text})
    files.write_errors[_DOCKERFILE] = error
    return files


class OverwriteTest(LoggingTestCase):
    """Unit tests for `overwrite`."""

    @kills.delete(
        _holds,
        ", UnicodeDecodeError",
        "a write that cuts a character in two stops the updater instead of writing the old text back",
        raises="UnicodeDecodeError: 'utf-8' codec can't decode byte 0xc3 in position 0: unexpected end of data",
    )
    def test_a_file_that_no_longer_reads_as_text_after_a_failed_write_gets_its_old_text_back(self):
        """Test that a file the failed write left unreadable, as when it cut a character in two, is written back."""
        files = FakeFiles({_DOCKERFILE: "old\n"}, failing_writes=[FULL_DISK])
        files.read_errors[_DOCKERFILE] = UnicodeDecodeError("utf-8", b"\xc3", 0, 1, "unexpected end of data")
        with files.patched():
            result = overwrite(_DOCKERFILE, "old\n", "new\n", _LOG, WriteFailureConsequence.REFERENCES)
        self.assertIs(result, WriteResult.NOT_WRITTEN)
        self.assertEqual(files[_DOCKERFILE], "old\n")
        self.assert_file_not_written_logged(_DOCKERFILE, FULL_DISK, WriteFailureConsequence.REFERENCES)
