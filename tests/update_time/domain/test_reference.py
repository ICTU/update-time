"""Unit tests for a reference as a file records it."""

import unittest

from mutation_time.mutation import kills
from update_time.domain.bound import UpdateLevel
from update_time.domain.marker import NO_MARKER
from update_time.domain.reference import Reference
from update_time.markers.parser import parse_directives

from tests.update_time.io.log_fields import create_location
from tests.update_time.run_settings import max_update_level


class MaxUpdateLevelTest(unittest.TestCase):
    """Unit tests for the highest level of update a reference takes."""

    @kills.replace(
        Reference.max_update_level,
        "value_or(MAX_UPDATE_LEVEL.get())",
        "value_or(UpdateLevel.MAJOR)",
        "a reference without a level of its own takes every level of update, whatever the run's level",
        case="without a level of its own",
    )
    @kills.replace(
        Reference.max_update_level,
        "return self.marker.max_update_level.value_or(MAX_UPDATE_LEVEL.get())",
        "return MAX_UPDATE_LEVEL.get()",
        "a reference takes the run's level, whatever level its marker sets",
        case="with a level of its own",
    )
    def test_a_reference_takes_its_own_level_or_else_the_runs(self):
        """Test that a reference takes the level its marker sets, and the run's level where its marker sets none."""
        for case, (marker, expected) in {
            "without a level of its own": (NO_MARKER, UpdateLevel.MINOR),
            "with a level of its own": (parse_directives("set[max-update-level=major]"), UpdateLevel.MAJOR),
        }.items():
            with self.subTest(case):
                reference = Reference("humanize", "4.15.0", create_location("requirements.txt", 1), marker=marker)
                with max_update_level(UpdateLevel.MINOR):
                    self.assertEqual(reference.max_update_level, expected)
