"""Unit tests for the eligibility module."""

import unittest
from datetime import UTC, datetime, timedelta
lazy from collections.abc import Callable

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency import DependencyVersion
from update_time.domain.eligibility import CooldownWalk, first_eligible
from update_time.domain.release import Release

from tests.update_time.domain_objects import days_ago


class CooldownWalkTest(unittest.TestCase):
    """Unit tests for the cooldown a walk applies to the candidates it is asked about."""

    def test_a_zero_day_cooldown_holds_back_nothing(self):
        """Test that a zero-day cooldown does not hold back a candidate dated in the future."""
        walk = CooldownWalk(0)
        self.assertFalse(walk.holds_back(Release("2.0", datetime.now(UTC) + timedelta(days=2))))
        self.assertIsNone(walk.fresh_release)


class FirstEligibleTest(unittest.TestCase):
    """Unit tests for walking the candidates newest-first."""

    def test_no_candidates(self):
        """Test that the current version is returned unchanged when there are no candidates."""
        self.assertEqual(DependencyVersion(version="1.0"), self.walked_without_cooldown([]))

    @staticmethod
    def walked_without_cooldown(
        candidates: list[str],
        resolve: Callable[[str], DependencyVersion | None] = DependencyVersion,
        keeps: Callable[[str], bool] = lambda _: True,
        is_offered: Callable[[str], bool] = lambda _: True,
    ) -> DependencyVersion:
        """Return what a walk without a cooldown resolves the candidates to, for a reference on version 1.0."""
        return first_eligible(
            candidates,
            lambda candidate, _: resolve(candidate),
            "1.0",
            0,
            keeps=keeps,
            is_offered=is_offered,
            is_current=lambda candidate: candidate == "1.0",
        )

    def test_first_candidate_eligible(self):
        """Test that the first eligible candidate is returned."""
        self.assertEqual(DependencyVersion("3.0"), self.walked_without_cooldown(["3.0", "2.0"]))

    def test_skips_ineligible_candidates(self):
        """Test that candidates that resolve to None are skipped in favour of the next one."""

        def resolve(candidate: str) -> DependencyVersion | None:
            """Resolve only the "2.0" candidate, skipping the rest."""
            return DependencyVersion(candidate) if candidate == "2.0" else None

        self.assertEqual(DependencyVersion("2.0"), self.walked_without_cooldown(["3.0", "2.0"], resolve))

    def test_no_eligible_candidate(self):
        """Test that the current version is returned unchanged when no candidate is eligible."""
        self.assertEqual(DependencyVersion(version="1.0"), self.walked_without_cooldown(["3.0", "2.0"], lambda _: None))

    @kills.force_true(CooldownWalk._remember, "self.fresh_release is None")
    def test_the_newest_candidate_inside_the_cooldown_is_carried(self):
        """Test that of several candidates inside the cooldown, the version carries the newest one alone."""
        published = days_ago(1)

        def resolve(candidate: str, walk: CooldownWalk) -> DependencyVersion | None:
            """Hold back every candidate, all of them published a day ago."""
            return None if walk.holds_back(Release(candidate, published)) else DependencyVersion(candidate)

        latest = first_eligible(["2.0", "3.0"], resolve, "1.0", COOLDOWN.default, keeps=lambda _: True)
        self.assertEqual(DependencyVersion("1.0", fresh_release=Release("3.0", published)), latest)

    @kills.force_false(first_eligible, "excluded and excluded_version")
    def test_the_newest_version_the_bound_excludes_is_carried(self):
        """Test that of several versions the bound excludes, the version carries the newest one alone."""
        latest = self.walked_without_cooldown(["2.0", "3.0", "4.0"], keeps=lambda candidate: candidate == "2.0")
        self.assertEqual(latest, DependencyVersion("2.0", excluded_version="4.0"))

    @kills.delete(first_eligible, " or not is_offered(candidate)")
    def test_a_version_the_source_does_not_offer_is_passed_over(self):
        """Test that a version the source does not offer is neither returned nor carried as excluded."""
        latest = self.walked_without_cooldown(
            ["2.0", "3.0", "4.0", "5.0"],
            keeps=lambda candidate: candidate in {"2.0", "3.0"},
            is_offered=lambda candidate: candidate in {"2.0", "4.0"},
        )
        self.assertEqual(latest, DependencyVersion("2.0", excluded_version="4.0"))

    @kills.replace(first_eligible, "not walk.at_current and not keeps", "not keeps")
    def test_the_current_version_is_not_carried_as_excluded(self):
        """Test that the version does not carry the current version where the bound excludes that one."""
        self.assertEqual(self.walked_without_cooldown(["1.0"], keeps=lambda _: False), DependencyVersion("1.0"))
