"""Test the architecture of the package."""

import unittest

from shared.tests import architecture_test_cases


class DependenciesTest(architecture_test_cases.RankedPackageTestMixin, unittest.TestCase):
    """Unit test for the dependencies of the package and the tests."""

    package = "refactor_time"
    ranks = (("files", "language_server"), ("definitions",), ("calls", "parameters"), ("usages",), ("rename",))
