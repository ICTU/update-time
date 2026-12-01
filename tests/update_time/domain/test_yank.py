"""Unit tests for the yank module."""

import unittest

from update_time.domain.yank import Yank


class YankTest(unittest.TestCase):
    """Unit tests for rendering a version's withdrawal state."""

    def test_str_quotes_the_reason(self):
        """Test that a yank renders as the maintainer's reason, in double quotes."""
        self.assertEqual(str(Yank(yanked=True, reason="broke Python 3.10 support")), '"broke Python 3.10 support"')

    def test_str_reports_an_unspecified_reason(self):
        """Test that a yank the maintainer gave no reason for renders as `reason not specified`."""
        self.assertEqual(str(Yank(yanked=True)), "reason not specified")
