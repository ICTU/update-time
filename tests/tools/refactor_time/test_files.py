"""Unit tests for listing the files of the repository."""

import subprocess  # nosec
import unittest
from pathlib import Path
from typing import Final
from unittest.mock import Mock, patch

from mutation_time.mutation import kills
from tools.refactor_time.__main__ import main
from tools.refactor_time.files import listed_files

from .fake_repository import DEFINING_MODULE, CommandRun, repository, run

# What git reports outside a repository.
_NO_REPOSITORY: Final[str] = "fatal: not a git repository (or any of the parent directories): .git"


class ListedFilesTest(unittest.TestCase):
    """Unit tests for the files git lists."""

    def test_the_files_git_does_not_ignore_are_listed(self):
        """Test that git lists the files, those not added yet included, and those it ignores left out."""
        files = [DEFINING_MODULE, Path("docs/usage.md.in")]
        listing = Mock(stdout="src/pkg/mod.py\0docs/usage.md.in\0")
        with repository(dict.fromkeys(files, "")), patch("subprocess.run", Mock(return_value=listing)) as git:
            self.assertEqual(listed_files("*.py", "*.in"), files)
        command = ("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.py", "*.in")
        git.assert_called_once_with(command, check=True, capture_output=True, text=True)

    @kills.delete(listed_files, ".is_file()")
    def test_a_deleted_file_is_left_out(self):
        """Test that a file is left out where git still lists it, but it is deleted."""
        with repository({DEFINING_MODULE: ""}, deleted=[Path("src/pkg/gone.py")]):
            self.assertEqual(listed_files("*.py"), [DEFINING_MODULE])

    @kills.force_false(listed_files, 'not Path(".git").exists()')
    def test_a_run_in_a_subdirectory(self):
        """Test that a run outside the root of the repository is refused, since git leaves out the other files."""
        with repository({DEFINING_MODULE: ""}), patch("pathlib.Path.exists", Mock(return_value=False)):
            self.assertEqual(
                run("usages", "name"),
                CommandRun(1, "", "Error: run this in the root of the git repository, or it misses files\n"),
            )

    @kills.delete(
        main,
        "ListingError, ",
        raises=f"tools.refactor_time.files.ListingError: git did not list the files: {_NO_REPOSITORY}",
        case="outside a repository",
    )
    @kills.delete(listed_files, "OSError, ", case="without git")
    def test_a_failing_git(self):
        """Test that a git that fails stops the run, saying why."""
        for case, (failure, reason) in {
            "outside a repository": (
                subprocess.CalledProcessError(128, "git", stderr=f"{_NO_REPOSITORY}\n"),
                _NO_REPOSITORY,
            ),
            "without git": (
                FileNotFoundError(2, "No such file or directory", "git"),
                "[Errno 2] No such file or directory: 'git'",
            ),
        }.items():
            with self.subTest(case), patch("subprocess.run", Mock(side_effect=failure)):
                self.assertEqual(
                    run("usages", "name"), CommandRun(1, "", f"Error: git did not list the files: {reason}\n")
                )
