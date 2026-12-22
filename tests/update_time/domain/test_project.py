"""Unit tests for the project behind a dependency."""

import unittest

from mutation_time.mutation import kills

from update_time.domain.project import Project
from update_time.domain.release import Release

from tests.update_time.domain_objects import days_ago


class StaleReleaseTest(unittest.TestCase):
    """Unit tests for picking the newest release to warn about."""

    @kills.replace(Project.stale_release, "return newest if", "return None if")
    def test_an_old_newest_release_is_warned_about(self):
        """Test that the newest release is returned where it is older than the threshold."""
        newest = Release("4.15.0", days_ago(100))
        self.assertEqual(Project(newest=newest).stale_release(90), newest)

    @kills.force_true(Project.stale_release, "is_stale(newest.published, threshold)", case="recent")
    @kills.delete(
        Project.stale_release,
        "newest is not None and ",
        raises="AttributeError: 'NoneType' object has no attribute 'published'",
        case="undated",
    )
    def test_a_recent_or_undated_newest_release_is_not_warned_about(self):
        """Test that a recent release is not returned, and that a project without a dated release returns none."""
        for case, project in {"recent": Project(newest=Release("4.15.0", days_ago(1))), "undated": Project()}.items():
            with self.subTest(case):
                self.assertIsNone(project.stale_release(90))
