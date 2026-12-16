"""Unit tests for uv's policies for the markers of a pyproject.toml."""

import unittest
from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.redundancy import Cause, bound_decides_nothing
from update_time.package_managers.uv import marker_policy
from update_time.package_managers.uv.marker_policy import UNMANAGED_FILE_POLICY

from tests.update_time.domain_objects import declaration


class UnmanagedFilePolicyTest(unittest.TestCase):
    """Unit tests for the policy for the markers of a pyproject.toml that uv does not manage."""

    @kills.replace(
        marker_policy,
        "hold_back_redundancy=lambda _declaration: Cause.UNMANAGED_FILE",
        "hold_back_redundancy=lambda _declaration: None",
        case="ignore[update]",
    )
    @kills.replace(marker_policy, "bound_decides_nothing(Cause.UNMANAGED_FILE)", "Cause.UNMANAGED_FILE", case="bound")
    @kills.replace(
        marker_policy,
        "cooldown_redundancy=lambda _declaration: Cause.UNMANAGED_FILE",
        "cooldown_redundancy=lambda _declaration: None",
        case="cooldown",
    )
    def test_each_directive_steering_the_update_is_redundant_in_a_file_uv_does_not_manage(self):
        """Test that each directive steering the update is redundant in a file uv does not manage."""
        humanize = declaration("humanize", "4.15.0", Mock(), 4, 1)
        cases = {
            "ignore[update]": (UNMANAGED_FILE_POLICY.hold_back_redundancy, Cause.UNMANAGED_FILE),
            "bound": (UNMANAGED_FILE_POLICY.bound_redundancy, bound_decides_nothing(Cause.UNMANAGED_FILE)),
            "cooldown": (UNMANAGED_FILE_POLICY.cooldown_redundancy, Cause.UNMANAGED_FILE),
        }
        for case, (redundancy, reason) in cases.items():
            with self.subTest(case):
                self.assertEqual(redundancy(humanize), reason)
