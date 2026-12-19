"""Unit tests for the locks that list their packages without the projects that depend on them, with file I/O mocked."""

import unittest

from mutation_time.mutation import kills

from update_time.lock_files.flat_lock import FlatLock, _package
from update_time.lock_files.python_lock import package_tables

from tests.file_mocks import mock_path

from .lock_file_contents import locked_package


class RecordedVersionsTest(unittest.TestCase):
    """Unit tests for the versions a lock records for the packages it lists."""

    def test_a_lock_records_each_version_of_each_package_it_locks(self):
        """Test that the lock records the version of each package, and each version of a package it locks per Python."""
        lock = locked_package("humanize", "4.9.0") + locked_package("idna", "3.9") + locked_package("idna", "3.22")
        self.assertEqual(self.recorded(lock), {"humanize": ["4.9.0"], "idna": ["3.9", "3.22"]})

    @staticmethod
    def recorded(lock: str) -> dict[str, list[str]] | None:
        """Return the versions the lock records."""
        return FlatLock(mock_path(lock)).recorded_versions(None)

    @kills.force_true(
        package_tables,
        "is_table(package)",
        case="a package that is not a table",
        raises="AttributeError: 'int' object has no attribute 'get'",
    )
    @kills.force_true(_package, "isinstance(name, str)", case="a package without a name")
    @kills.force_true(_package, "isinstance(version, str)", case="a package without a version")
    def test_a_lock_holding_a_package_it_cannot_read_records_no_versions(self):
        """Test that the lock does not record the versions of its other packages where it cannot read one package."""
        packages = '{ name = "idna", version = "3.20" }'
        self.assertEqual(self.recorded(f"package = [{packages}]\n"), {"idna": ["3.20"]})
        unreadable_packages = {
            "a package that is not a table": "1",
            "a package without a name": '{ version = "1.0" }',
            "a package without a version": '{ name = "humanize" }',
        }
        for case, unreadable_package in unreadable_packages.items():
            with self.subTest(case):
                self.assertIsNone(self.recorded(f"package = [{packages}, {unreadable_package}]\n"))

    @kills.force_true(package_tables, "is_array(packages)", raises="TypeError: 'int' object is not iterable")
    def test_a_lock_whose_packages_are_not_an_array_records_no_versions(self):
        """Test that the lock records no versions where its packages are a number rather than an array of tables."""
        self.assertIsNone(self.recorded("package = 5\n"))
