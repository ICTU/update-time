"""Unit tests for the policies that a file's markers are judged by."""

import unittest
from pathlib import Path

from mutation_time.mutation import kills
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import Cause, bound_decides_nothing
from update_time.primitives.location import Location

from tests.update_time.domain_objects import reference


class ManagerPolicyTest(unittest.TestCase):
    """Unit tests for a policy for markers."""

    @kills.replace(
        MarkerPolicy.policy_for_files_left_as_they_are,
        "hold_back_redundancy=lambda _reference: cause",
        "hold_back_redundancy=lambda _reference: None",
        "an `ignore[update]` in a file left as it is goes unreported",
        case="ignore[update]",
    )
    @kills.replace(
        MarkerPolicy.policy_for_files_left_as_they_are,
        "bound_decides_nothing(cause)",
        "cause",
        "a bound in a file left as it is is said to leave the dependency as it is",
        case="bound",
    )
    @kills.replace(
        MarkerPolicy.policy_for_files_left_as_they_are,
        "cooldown_redundancy=lambda _reference: cause",
        "cooldown_redundancy=lambda _reference: None",
        "a cooldown in a file left as it is goes unreported",
        case="cooldown",
    )
    def test_each_directive_steering_the_update_of_files_left_as_they_are_is_redundant_for_their_reason(self):
        """Test that the reason the files are left as they are makes each directive steering the update redundant."""
        steering = MarkerPolicy(
            hold_back_redundancy=lambda _reference: None,
            bound_redundancy=lambda _reference: None,
            cooldown_redundancy=lambda _reference: None,
        )
        left = steering.policy_for_files_left_as_they_are(Cause.NO_LOCK_FILE)
        dependency = reference("left-pad", Location(Path("package.json"), 4))
        cases = {
            "ignore[update]": (left.hold_back_redundancy, Cause.NO_LOCK_FILE),
            "bound": (left.bound_redundancy, bound_decides_nothing(Cause.NO_LOCK_FILE)),
            "cooldown": (left.cooldown_redundancy, Cause.NO_LOCK_FILE),
        }
        for case, (redundancy, reason) in cases.items():
            with self.subTest(case):
                self.assertEqual(redundancy(dependency), reason)
