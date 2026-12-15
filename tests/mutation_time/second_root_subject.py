"""A test of code in a package whose top-level name is not `tests`, for the tests of the mutation checks to run."""

import importlib
import unittest


class ReadingTest(unittest.TestCase):
    """Unit tests for reading the gauge."""

    def test_the_reading(self):
        """Test that the gauge reads ten."""
        # Imported by name, since the package is importable only while its directory is on `sys.path`.
        self.assertEqual(importlib.import_module("mutation_subject_root.reading").reading(), 10)
