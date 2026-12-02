"""Unit tests for reading and rewriting files, with file I/O mocked."""

import unittest
from typing import TYPE_CHECKING
from unittest.mock import Mock

from mutation_time.mutation import kills
from update_time.io.file import readable_text, rewrite_file
from update_time.io.log import FileContent, Logger

from tests.file_mocks import mock_path

if TYPE_CHECKING:
    from update_time.primitives.line import Line


class RewriteFileTest(unittest.TestCase):
    """Unit tests for `rewrite_file`'s read/transform/write cycle."""

    def test_crlf_line_endings_preserved(self):
        """Test that a file's CRLF line endings survive a rewrite."""
        mock_file = mock_path("first\r\nsecond\r\n")
        rewrite_file(mock_file, _rewrite_second_line, Mock())
        mock_file.write_text.assert_called_once_with("first\r\nthird\r\n")

    def test_missing_final_newline_preserved(self):
        """Test that a file without a final newline does not gain one in a rewrite."""
        mock_file = mock_path("first\nsecond")
        rewrite_file(mock_file, _rewrite_second_line, Mock())
        mock_file.write_text.assert_called_once_with("first\nthird")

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
                mock_file = mock_path("first\nsecond\n")
                mock_file.read_text.side_effect = error
                logger = Mock(spec=Logger)
                self.assertEqual(rewrite_file(mock_file, _rewrite_second_line, logger), [])
                mock_file.write_text.assert_not_called()
                logger.unreadable_file.assert_called_once_with(mock_file, error, FileContent.DEPENDENCIES)


def _rewrite_second_line(lines: list[Line]) -> list[str]:
    """Return the lines with `second` replaced by `third`, standing in for a transform that rewrites a reference."""
    return [line.text.replace("second", "third") for line in lines]
