"""The files the scan of an updater finds."""

import unittest
from pathlib import Path, PurePath
from typing import ClassVar, Final, override
from unittest.mock import MagicMock, Mock, patch

from update_time.io.filesystem import glob_for
lazy from update_time.domain.file_type import FileType

from tests.file_mocks import mock_path
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.sources.osv_answers import no_vulnerabilities

# The pyproject.toml at the root of the scan.
PYPROJECT_TOML: Final[Path] = SCAN_ROOT / "pyproject.toml"
# The package.json at the root of the scan.
PACKAGE_JSON: Final[Path] = SCAN_ROOT / "package.json"


class ScanTestCase(unittest.TestCase):
    """Base for the tests of an updater, with the walk of the scan from the working directory, and OSV, patched."""

    working_directory: ClassVar[Path] = SCAN_ROOT

    @override
    def setUp(self) -> None:
        """Start each test with the working directory, the scan's walk, and OSV patched, keeping the walk to set up."""
        super().setUp()
        self.enterContext(no_vulnerabilities())
        self.enterContext(patch("pathlib.Path.cwd", Mock(return_value=self.working_directory)))
        self.mock_glob = self.enterContext(patch("pathlib.Path.rglob", self.walk()))

    def walk(self) -> Mock:
        """Return the mock of the walk, which finds the paths its return value holds."""
        return MagicMock()


def scanned_files(file_type: FileType, *tree: str) -> list[str]:
    """Return the files of the tree that the scan for the file type finds, once for each pattern that keeps the file."""

    def glob(self: Path, pattern: str, *, case_sensitive: bool | None = None, **_: object) -> list[Path]:
        return [self / path for path in tree if PurePath(path).full_match(pattern, case_sensitive=case_sensitive)]

    with patch("pathlib.Path.cwd", return_value=SCAN_ROOT), patch("pathlib.Path.glob", autospec=True, side_effect=glob):
        return [str(path.relative_to(SCAN_ROOT)) for path in glob_for(file_type)]


def discovered_file(glob: Mock, contents: str, parent: Path = SCAN_ROOT) -> Mock:
    """Return a mock file holding the contents in the folder, which the glob finds as the only file."""
    found = mock_path(contents, parent=parent)
    glob.return_value = [found]
    return found
