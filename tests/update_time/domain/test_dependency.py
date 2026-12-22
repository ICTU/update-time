"""Unit tests for the dependency module."""

import unittest
from datetime import UTC, datetime
from unittest.mock import Mock

from update_time.domain.dependency import DependencyVersion, PinnedDependency
from update_time.domain.yank import Yank
from update_time.primitives.lookup import LookedUp
from update_time.primitives.timestamp import utc_date_and_time


class DependencyVersionTest(unittest.TestCase):
    """Unit tests for the DependencyVersion data carrier."""

    def test_str_is_the_version_when_the_publication_date_is_unknown(self):
        """Test that a version whose publication date is unknown renders as its version alone."""
        self.assertEqual(str(DependencyVersion("4.15.0")), "4.15.0")

    def test_str_appends_the_publication_date(self):
        """Test that a known publication date is appended to the version."""
        published = datetime(2026, 5, 29, 13, 54, tzinfo=UTC)
        self.assertEqual(
            str(DependencyVersion("1.0", publication=LookedUp(published))),
            f"1.0, published: {utc_date_and_time(published)}",
        )

    def test_yank_state_unknown_by_default(self):
        """Test that a version's yank state defaults to unknown."""
        self.assertIsNone(DependencyVersion(version="1.0").yank)

    def test_carries_yank_state(self):
        """Test that a version can carry a yank state."""
        yank = Yank(yanked=True, reason="broke Python 3.10 support")
        self.assertEqual(DependencyVersion(version="1.0", yank=yank).yank, yank)

    def test_unchanged_version_carries_the_yank_state_looked_up_for_it(self):
        """Test that a version the run left the reference on comes back carrying its withdrawal state."""
        yank = Yank(yanked=True, reason="broke Python 3.10 support")
        latest = DependencyVersion("1.0").with_yank_state(PinnedDependency("left-pad", "1.0"), Mock(return_value=yank))
        self.assertEqual(latest, DependencyVersion("1.0", yank=yank))

    def test_moved_version_is_not_yanked_without_a_yank_lookup(self):
        """Test that a version the run moved to comes back not yanked, and that its yank state is never looked up."""
        yank_state = Mock()
        self.assertEqual(
            DependencyVersion("1.1").with_yank_state(PinnedDependency("left-pad", "1.0"), yank_state),
            DependencyVersion("1.1", yank=Yank()),
        )
        yank_state.assert_not_called()
