"""Unit tests for the release module."""

import unittest
from datetime import UTC, datetime

from mutation_time.mutation import kills
from update_time.domain.release import Release


class ReleaseTest(unittest.TestCase):
    """Unit tests for the release a dependency's source published."""

    @kills.delete(
        Release._sortable_version,
        "Version(self.version) if is_valid(self.version) else ",
        "releases published at one moment order by the order the source listed them in",
    )
    def test_a_tie_is_broken_by_version(self):
        """Test that two releases published at one moment are ordered by version, though the newest is listed first.

        The versions compare as versions rather than as strings, so `10.0.0` is the newer of the two.
        """
        moment = datetime(2026, 8, 24, tzinfo=UTC)
        older, newer = Release("9.9.4", moment), Release("10.0.0", moment)
        self.assertEqual(Release.newest([newer, older]), newer)
