"""Unit tests for the patches of the environment a test runs in."""

import os
import time
import unittest
from unittest.mock import patch

from mutation_time.mutation import kills

from .environment import patch_environ, time_zone


class PatchEnvironTest(unittest.TestCase):
    """Unit tests for patching the environment variables."""

    @kills.delete(patch_environ, "**sentinels(), ")
    def test_a_cleared_environment_keeps_the_sentinels(self):
        """Test that clearing the environment keeps the mutation-check sentinels and drops the other variables."""
        environment = {"SENTINEL": "1", "OTHER": "2"}
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("tests.environment.sentinels", return_value={"SENTINEL": "1"}),
            patch_environ(),
        ):
            self.assertEqual(dict(os.environ), {"SENTINEL": "1"})


class TimeZoneTest(unittest.TestCase):
    """Unit tests for setting the time zone a test runs in."""

    @kills.replace(time_zone, "finally:\n        time.tzset()", "finally:\n        pass")
    def test_the_zone_around_it_is_restored_afterwards(self):
        """Test that the zone is set inside the patch, and the zone around it is back after it."""
        with time_zone("UTC"):
            with time_zone("Asia/Tokyo"):
                # `time.timezone` holds the seconds west of UTC, as of the last `time.tzset()`.
                self.assertEqual(time.timezone, -9 * 3600)
            self.assertEqual(time.timezone, 0)
