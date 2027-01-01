"""Unit tests for the Markdown facts the tools share."""

import unittest

from mutation_time.mutation import kills
from tools.markdown import lines_without_code_blocks


class LinesWithoutCodeBlocksTest(unittest.TestCase):
    """Unit tests for reading a document's lines with its fenced code blocks left out."""

    def test_code_block_lines_come_back_empty_and_keep_their_number(self):
        """Test that every line keeps its own number, and that the lines of a code block come back empty."""
        markdown = "Intro\n\n```console\n$ update-time\n```\n\nOutro\n"
        expected = [(1, "Intro"), (2, ""), (3, ""), (4, ""), (5, ""), (6, ""), (7, "Outro")]
        self.assertEqual(list(lines_without_code_blocks(markdown)), expected)

    @kills.delete(lines_without_code_blocks, ".lstrip()")
    def test_code_block_indented_under_a_list_item_comes_back_empty(self):
        """Test that a fence indented under a list item opens and closes a code block."""
        markdown = "1. Item:\n\n   ```console\n   $ update-time\n   ```\n\n2. Next\n"
        expected = [(1, "1. Item:"), (2, ""), (3, ""), (4, ""), (5, ""), (6, ""), (7, "2. Next")]
        self.assertEqual(list(lines_without_code_blocks(markdown)), expected)

    @kills.delete(lines_without_code_blocks, ', "~~~"')
    def test_code_block_fenced_with_tildes_comes_back_empty(self):
        """Test that a run of tildes opens and closes a code block, as a run of backticks does."""
        self.assertEqual(list(lines_without_code_blocks("~~~\ncode\n~~~\n")), [(1, ""), (2, ""), (3, "")])
