"""Unit tests for the TOML file format."""

import unittest

from update_time.formats.toml import parse


class ParseTest(unittest.TestCase):
    """Unit tests for parsing TOML text."""

    def test_malformed(self):
        """Test that malformed TOML text parses as None instead of raising."""
        self.assertIsNone(parse("this is not = valid = toml"))
