"""Unit tests for the file-rewrite orchestration."""

import unittest
from unittest.mock import Mock

from update_time.domain.source import Source
from update_time.references.file import update_file

from tests.file_mocks import mock_path
from tests.update_time.fixtures import IMAGE_REGEXP

from .getters import new_version_getter


class UpdateFileTest(unittest.TestCase):
    """Unit tests for `update_file`'s single-pass read/rewrite/write of one file."""

    def test_multiple_regexps_applied_in_one_pass(self):
        """Test that several regexps are applied to the same content, reading and writing the file once."""
        mock_file = mock_path("image: python:3.14\nmount: redis:1.0\n")
        mount_regexp = r"mount: (?P<dependency>[\w\d\./-]+):(?P<version>[\d\w\.\-]+)"
        update_file(
            mock_file, IMAGE_REGEXP, mount_regexp, source=Source(new_version=new_version_getter("9.9")), logger=Mock()
        )
        mock_file.read_text.assert_called_once_with(newline="")
        mock_file.write_text.assert_called_once_with("image: python:9.9\nmount: redis:9.9\n")
