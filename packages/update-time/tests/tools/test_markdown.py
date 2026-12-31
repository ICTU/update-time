"""Unit tests for the Markdown facts the tools share."""

import unittest
from typing import Final

from mutation_time.mutation import kills
from tools import markdown
from tools.markdown import (
    _anchor,
    _headings,
    anchored_headings,
    heading_titles,
    lines_without_code_blocks,
    without_code_blocks,
)

_DOCUMENT: Final[str] = "# Title\n\n## ⚡ Usage\n\n### Workflow\n\n#### Detail\n"


class HeadingsTest(unittest.TestCase):
    """Unit tests for the headings a document has."""

    def test_level_and_title_in_document_order(self):
        """Test that each heading comes back with the level its hashes give it, in the order the document has them."""
        self.assertEqual(_headings(_DOCUMENT), [(1, "Title"), (2, "⚡ Usage"), (3, "Workflow"), (4, "Detail")])

    @kills.delete(heading_titles, " if heading_level == level")
    def test_titles_of_one_level(self):
        """Test that the titles of a level come back without those of the levels above and below it."""
        self.assertEqual(heading_titles(_DOCUMENT, 2), ["⚡ Usage"])

    def test_heading_in_a_code_block_is_left_out(self):
        """Test that a heading inside a fenced code block is sample content rather than a heading of the document."""
        self.assertEqual(_headings("## Real\n\n```markdown\n## Sample\n```\n"), [(2, "Real")])


class WithoutCodeBlocksTest(unittest.TestCase):
    """Unit tests for removing the fenced code blocks from a document."""

    def test_the_block_is_blanked_and_the_rest_is_kept(self):
        """Test that the lines of a code block come back empty, and the lines around it come back unchanged."""
        markdown = "Intro\n\n```console\n$ update-time\n```\n\nOutro\n"
        self.assertEqual(without_code_blocks(markdown), "Intro\n\n\n\n\n\nOutro")


class AnchorTest(unittest.TestCase):
    """Unit tests for the anchor GitHub gives a heading."""

    @kills.replace(markdown, r"[^\w\s-]", r"[^\w\s.-]")
    def test_github_anchor_rules(self):
        """Test that the anchor is lower-cased, drops punctuation, and hyphenates spaces."""
        self.assertEqual(_anchor("`pyproject.toml` Dependencies"), "#pyprojecttoml-dependencies")


class AnchorsTest(unittest.TestCase):
    """Unit tests for the anchors the headings of a document provide."""

    def test_comment_in_a_code_block_provides_no_anchor(self):
        """Test that a comment in a fenced code block is not read as a heading, so a link can't resolve against it."""
        document = "# Update-time\n\n```dockerfile\n# update-time: ignore\nFROM python:3.12\n```\n"
        self.assertEqual(anchored_headings(document), [("#update-time", "Update-time")])

    def test_a_repeated_heading_provides_a_numbered_anchor(self):
        """Test that each repeat of a heading provides the anchor GitHub numbers it by."""
        expected = [("#markers", "Markers"), ("#markers-1", "Markers"), ("#markers-2", "Markers")]
        self.assertEqual(anchored_headings("# Markers\n\n## Markers\n\n### Markers\n"), expected)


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
