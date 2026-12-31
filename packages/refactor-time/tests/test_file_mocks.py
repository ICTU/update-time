"""Unit tests for the mocks of the files a run reads and writes."""

import unittest
from pathlib import Path

from .file_mocks import FakeFiles


class FakeFilesTest(unittest.TestCase):
    """Unit tests for the file system in memory."""

    def test_files_can_be_added_and_removed(self):
        """Test that a file added counts and reads as its text, and that reading it once removed raises."""
        path = Path("file.txt")
        files = FakeFiles()
        files[path] = "text"
        self.assertEqual(len(files), 1)
        with files.patched():
            self.assertEqual(path.read_text(), "text")
            del files[path]
            with self.assertRaises(FileNotFoundError):
                path.read_text()
