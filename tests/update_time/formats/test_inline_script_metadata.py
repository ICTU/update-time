"""Unit tests for the TOML a PEP 723 `# /// script` block comments out."""

import unittest

from mutation_time.mutation import kills
from update_time.formats import inline_script_metadata
from update_time.formats.inline_script_metadata import toml_block


class TomlBlockTest(unittest.TestCase):
    """Unit tests for reading the TOML a script's metadata block comments out."""

    @kills.replace(
        inline_script_metadata,
        r"^\#\ ///\ script\r?$\s",
        r"^\#\ ///\ script$\s",
        "the opening line of a script with CRLF line endings is not recognised, so its block is not read",
    )
    @kills.replace(
        inline_script_metadata,
        r"^\#\ ///\r?$",
        r"^\#\ ///$",
        "the closing line of a script with CRLF line endings is not recognised, so its block is not read",
    )
    def test_a_block_with_crlf_line_endings_is_read(self):
        """Test that the block of a script with CRLF line endings is read, the endings kept."""
        script = "# /// script\r\n# dependencies = []\r\n# ///\r\nprint()\r\n"
        self.assertEqual(toml_block(script), "dependencies = []\r\n")
