"""Unit tests for what the package managers that lock share."""

import unittest
from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.redundancy import Cause
from update_time.package_managers.python.lock_update import managers_policy
from update_time.package_managers.python.marker_policy import MARKER_POLICY
from update_time.package_managers.python.pdm import PDM
from update_time.package_managers.python.poetry import POETRY
from update_time.package_managers.python.uv.lock import UV

from tests.update_time.domain_objects import declaration


class ManagersPolicyTest(unittest.TestCase):
    """Unit tests for the policy adapted to several package managers."""

    @kills.replace(
        managers_policy,
        "next((cause for cause in causes if cause != Cause.COOLDOWN_PER_RUN), Cause.COOLDOWN_PER_RUN)",
        "causes[-1]",
        case="uv and Poetry",
    )
    @kills.replace(
        managers_policy,
        "next((cause for cause in causes if cause != Cause.COOLDOWN_PER_RUN), Cause.COOLDOWN_PER_RUN)",
        "causes[0]",
        case="Poetry and PDM",
    )
    @kills.replace(managers_policy, "locking or managers", "managers", case="Poetry's own table")
    def test_a_cooldown_that_no_manager_obeys_is_redundant_for_the_reason_of_a_manager_that_locks_the_dependency(self):
        """Test that the reason uv or PDM gives goes before Poetry's, except where Poetry alone locks the dependency."""
        humanize = declaration("humanize", "4.15.0", Mock(), 4, 1)
        build_requirement = declaration("humanize", "4.15.0", Mock(), 4, 1, build_requirement=True)
        in_poetry_table = declaration("humanize", "4.15.0", Mock(), 4, 1, poetry_table=True)
        cases = {
            "uv and Poetry": ((UV, POETRY), humanize, Cause.UV_PACKAGE_COOLDOWN_SETTING),
            "Poetry and PDM": ((POETRY, PDM), build_requirement, Cause.BUILD_REQUIREMENT_NOT_LOCKED),
            "Poetry's own table": ((UV, POETRY), in_poetry_table, Cause.COOLDOWN_PER_RUN),
        }
        for case, (managers, marked, cause) in cases.items():
            with self.subTest(case):
                self.assertEqual(managers_policy(MARKER_POLICY, *managers).cooldown_redundancy(marked), cause)
