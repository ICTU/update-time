"""Unit tests for the lock uv writes, with file I/O mocked."""

import unittest

from mutation_time.mutation import kills
from update_time.lock_files.uv_lock import UvLock, _all_read

from tests.file_mocks import mock_path


class RecordedVersionsTest(unittest.TestCase):
    """Unit tests for the versions a uv.lock records for the dependencies of a project."""

    @kills.replace(
        _all_read,
        "if len(read_values) == len(every) else None",
        "if True else None",
        "a lock holding a package it cannot read records the versions of the packages it can",
    )
    def test_a_lock_holding_a_package_it_cannot_read_records_no_versions(self):
        """Test that the lock does not record the versions of its other packages where one package is not a table."""
        # The packages of a lock whose root project depends on `package`, locked at 1.0.
        packages = (
            '{ name = "project", version = "0", source = { virtual = "." }, dependencies = [{ name = "package" }] }, '
            '{ name = "package", version = "1.0" }'
        )
        self.assertEqual(self.recorded(f"package = [{packages}]\n"), {"package": ["1.0"]})
        self.assertIsNone(self.recorded(f"package = [{packages}, 1]\n"))

    @staticmethod
    def recorded(uv_lock: str) -> dict[str, list[str]] | None:
        """Return the versions the uv.lock records for the root project."""
        return UvLock(mock_path(uv_lock, name="uv.lock")).recorded_versions(".")
