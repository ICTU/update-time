"""Unit tests for the staleness module."""

import unittest
from datetime import UTC, datetime, timedelta, timezone

from mutation_time.mutation import kills
from update_time.domain.project import Project
from update_time.domain.release import Release
from update_time.domain.staleness import STALE_AFTER, _is_stale, release_judged_alike, stale_release

from tests.update_time.domain_objects import days_ago


class IsStaleTest(unittest.TestCase):
    """Unit tests for `_is_stale`."""

    def test_disabled(self):
        """Test that a threshold of 0 disables the check, so nothing is stale."""
        self.assertFalse(_is_stale(days_ago(STALE_AFTER.default * 10), 0))

    def test_old_timestamp(self):
        """Test that a timestamp older than the threshold is stale."""
        self.assertTrue(_is_stale(days_ago(STALE_AFTER.default + 1), STALE_AFTER.default))

    def test_recent_timestamp(self):
        """Test that a timestamp newer than the threshold is not stale."""
        self.assertFalse(_is_stale(days_ago(1), STALE_AFTER.default))

    def test_boundary_compares_whole_days(self):
        """Test that the threshold is compared in whole days, so a fractional day over it is not yet stale."""
        boundary = datetime.now(UTC) - timedelta(days=STALE_AFTER.default, hours=12)
        self.assertFalse(_is_stale(boundary, STALE_AFTER.default))

    def test_judges_against_the_given_threshold(self):
        """Test that `_is_stale` judges the same timestamp differently against two different thresholds."""
        timestamp = days_ago(STALE_AFTER.default + 1)
        self.assertTrue(_is_stale(timestamp, STALE_AFTER.default))
        self.assertFalse(_is_stale(timestamp, STALE_AFTER.default * 2))

    def test_future_timestamp(self):
        """Test that a timestamp in the future is not stale."""
        self.assertFalse(_is_stale(datetime.now(UTC) + timedelta(days=1), STALE_AFTER.default))

    def test_non_utc_timestamp(self):
        """Test that an old timestamp in a non-UTC timezone is stale."""
        old = datetime.now(timezone(timedelta(hours=5))) - timedelta(days=STALE_AFTER.default + 1)
        self.assertTrue(_is_stale(old, STALE_AFTER.default))


class ReleaseJudgedAlikeTest(unittest.TestCase):
    """Unit tests for telling whether two staleness thresholds judge a project's newest release alike."""

    @kills.replace(
        release_judged_alike,
        ") != _is_stale(",
        ") or _is_stale(",
        "a threshold that warns about the release, as the run does, is never reported as redundant",
        case="both warn",
    )
    @kills.replace(
        release_judged_alike,
        "_is_stale(newest.published, threshold) != _is_stale(",
        "not _is_stale(",
        "a threshold that is quiet about the release, as the run is, is never reported as redundant",
        case="neither warns",
    )
    def test_a_release_both_thresholds_judge_alike(self):
        """Test that a release is returned where neither threshold warns about it, and where both do."""
        for case, age in {"neither warns": 30, "both warn": 500}.items():
            with self.subTest(case):
                newest = Release("4.15.0", days_ago(age))
                self.assertEqual(release_judged_alike(Project(newest=newest), 90, STALE_AFTER.default), newest)


class StaleReleaseTest(unittest.TestCase):
    """Unit tests for picking the newest release to warn about."""

    @kills.replace(
        stale_release, "return newest if", "return None if", "a release older than the threshold is never warned about"
    )
    def test_an_old_newest_release_is_warned_about(self):
        """Test that the newest release is returned where it is older than the threshold."""
        newest = Release("4.15.0", days_ago(100))
        self.assertEqual(stale_release(Project(newest=newest), 90), newest)

    @kills.force_true(
        stale_release,
        "_is_stale(newest.published, threshold)",
        "every dated release is warned about, however recent",
        case="recent",
    )
    @kills.delete(
        stale_release,
        "newest is not None and ",
        "a project without a dated release ends the run with a traceback",
        raises="AttributeError: 'NoneType' object has no attribute 'published'",
        case="undated",
    )
    def test_a_recent_or_undated_newest_release_is_not_warned_about(self):
        """Test that a recent release is not returned, and that a project without a dated release returns none."""
        for case, project in {"recent": Project(newest=Release("4.15.0", days_ago(1))), "undated": Project()}.items():
            with self.subTest(case):
                self.assertIsNone(stale_release(project, 90))
