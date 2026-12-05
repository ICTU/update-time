"""Unit tests for the Maven ranges a version bound holds back."""

import unittest

from packaging.version import Version

from mutation_time.mutation import kills
from update_time.package_managers.maven.version_range import _Boundary, _tighter


class TighterTest(unittest.TestCase):
    """Unit tests for picking the boundary of two that holds fewer versions."""

    @kills.delete(
        _tighter,
        "other if boundary.included else ",
        "two clauses ending at one version keep the first one's end, so `===34.1` holds 34.1 back despite `!=34.1`",
    )
    def test_of_two_boundaries_at_one_version_the_excluded_one_is_tighter(self):
        """Test that a boundary excluding a version is tighter than one including it, coming second."""
        included = _Boundary(version=Version("34.1"), included=True)
        excluded = _Boundary(version=Version("34.1"), included=False)
        self.assertEqual(_tighter(included, excluded, after=False), excluded)
