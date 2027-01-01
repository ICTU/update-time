"""Unit tests for the file system in memory."""

import unittest
from pathlib import Path

from mutation_time.mutation import kills

from .file_mocks import FakeFiles


class FakeFilesTest(unittest.TestCase):
    """Unit tests for adding files to the file system, finding them, and removing them."""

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

    @kills.delete_statement(FakeFiles._glob, "_REAL_GLOB(path, pattern)")
    def test_finding_files_with_a_pattern_that_path_glob_refuses_raises(self):
        """Test that a pattern naming the folder itself raises, as it does in `Path.glob`."""
        folder = Path("/folder")
        with FakeFiles({folder / "file.txt": ""}).patched(), self.assertRaises(ValueError):
            folder.glob(".")

    def test_a_pattern_that_matches_every_depth_finds_the_folder_itself(self):
        """Test that `**` finds the folder searched as well as the file in it, as it does in `Path.glob`."""
        folder = Path("/folder")
        with FakeFiles({folder / "file.txt": ""}).patched():
            self.assertEqual(list(folder.glob("**")), [folder, folder / "file.txt"])
