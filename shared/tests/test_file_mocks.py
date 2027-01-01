"""Unit tests for the file system in memory."""

import unittest
from pathlib import Path

from .file_mocks import FakeFiles


class FakeFilesTest(unittest.TestCase):
    """Unit tests for adding files to the file system, and for removing them."""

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

    def test_removing_a_file_that_does_not_exist_raises_unless_that_is_allowed(self):
        """Test that removing a missing file raises, as `Path.unlink` does, unless `missing_ok` allows it."""
        path = Path("/missing.txt")
        with FakeFiles().patched():
            path.unlink(missing_ok=True)
            with self.assertRaises(FileNotFoundError):
                path.unlink()
