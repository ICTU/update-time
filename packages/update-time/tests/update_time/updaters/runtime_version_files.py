"""The test case shared by the updaters of a file naming a runtime version, such as an `.nvmrc`."""

from typing import ClassVar, Final, override
lazy from datetime import datetime
lazy from pathlib import Path
lazy from unittest.mock import Mock

from shared.tests.file_mocks import FakeFiles
from tests.file_mocks import mock_path
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import PAST_COOLDOWN_DATE, SCAN_ROOT
from tests.update_time.registry import RegistryRequestsMixin, registry_serving_one_digest

from .scanning import ScanTestCase

# What the JSON parser reports for a `package.json` that holds `{` alone.
UNPARSABLE_JSON: Final[str] = "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"


class RuntimeVersionFileTestCase(ScanTestCase, RegistryRequestsMixin, LoggingTestCase):
    """Base for the tests of an updater moving the runtime version a file names, in a file system in memory.

    A concrete suite names the releases Docker Hub serves by default in `latest`, and runs its updater in `run_updater`.
    A suite whose tests leave out the contents of the file names the default in `contents`.
    """

    latest: ClassVar[tuple[str, ...]]
    contents: ClassVar[str]

    @override
    def setUp(self) -> None:
        """Start each test with an empty file system in memory, which the scan walks from its root."""
        super().setUp()
        self.files = FakeFiles()
        self.enterContext(self.files.patched())

    def update_file(
        self,
        contents: str | None = None,
        *,
        latest: tuple[str, ...] = (),
        pushed: datetime = PAST_COOLDOWN_DATE,
        directory: Path = SCAN_ROOT,
    ) -> Mock:
        """Run the updater on a file holding the contents in the directory, and return the file."""
        version_file = mock_path(self.contents if contents is None else contents, parent=directory)
        self.update_files(version_file, latest=latest, pushed=pushed)
        return version_file

    def update_files(self, *files: Mock, latest: tuple[str, ...] = (), pushed: datetime = PAST_COOLDOWN_DATE) -> None:
        """Run the updater on the files, which the scan finds in this order, with Docker Hub serving the releases."""
        self.requests.side_effect = registry_serving_one_digest(*(latest or self.latest), pushed=pushed)
        self.mock_glob.return_value = list(files)
        self.run_updater()

    def run_updater(self) -> None:
        """Run the updater the suite tests."""
        raise NotImplementedError
