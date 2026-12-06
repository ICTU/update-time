"""Unit tests for the Markdown facts the README tools share."""

import unittest
from typing import Final

from tools import markdown
from tools.markdown import (
    _combining_mark,
    anchor,
    anchors,
    headings,
    lines_without_code_blocks,
    sections,
    without_code_blocks,
)

from mutation_time.mutation import kills

_DOCUMENT: Final[str] = "# Title\n\n## ⚡ Usage\n\n### Workflow\n\n#### Detail\n"


class HeadingsTest(unittest.TestCase):
    """Unit tests for the headings a document has."""

    def test_level_and_title_in_document_order(self):
        """Test that each heading comes back with the level its hashes give it, in the order the document has them."""
        self.assertEqual(headings(_DOCUMENT), [(1, "Title"), (2, "⚡ Usage"), (3, "Workflow"), (4, "Detail")])

    def test_headings_outside_the_levels_asked_for_are_left_out(self):
        """Test that a heading above or below the levels asked for gets no entry."""
        self.assertEqual(headings(_DOCUMENT, 2, 3), [(2, "⚡ Usage"), (3, "Workflow")])

    def test_heading_in_a_code_block_is_left_out(self):
        """Test that a heading inside a fenced code block is sample content rather than a heading of the document."""
        self.assertEqual(headings("## Real\n\n```markdown\n## Sample\n```\n"), [(2, "Real")])


class SectionsTest(unittest.TestCase):
    """Unit tests for the text under each heading of a level."""

    @kills.replace(
        sections,
        "and marked[0] <= level:",
        "and marked[0] == level:",
        "a heading above the level runs on into the section before it",
    )
    @kills.replace(sections, "and marked[0] <= level:", ":", "a deeper heading ends the section it sits in")
    def test_a_section_holds_the_text_up_to_the_next_heading_of_its_level_or_above(self):
        """Test that a section keeps a deeper heading, and ends at the next heading of its level or above."""
        markdown = (
            "# Title\n\n## One\n\nFirst.\n\n### Deeper\n\nInside.\n\n## Two\n\nSecond.\n\n# Appendix\n\nOutside.\n"
        )
        expected = {"One": "\nFirst.\n\n### Deeper\n\nInside.\n\n", "Two": "\nSecond.\n\n"}
        self.assertEqual(sections(markdown, 2), expected)

    @kills.replace(
        sections, "heading(outside_code)", "heading(line)", "a `#` line in a code sample ends the section it sits in"
    )
    def test_a_heading_in_a_code_block_stays_in_the_section_around_it(self):
        """Test that a heading inside a fenced code block neither starts nor ends a section, and stays in its text."""
        markdown = "## One\n\n```text\n# Sample\n## Sample\n```\n\n## Two\n"
        self.assertEqual(sections(markdown, 2), {"One": "\n```text\n# Sample\n## Sample\n```\n\n", "Two": ""})


class WithoutCodeBlocksTest(unittest.TestCase):
    """Unit tests for removing the fenced code blocks from a document."""

    def test_the_block_is_blanked_and_the_rest_is_kept(self):
        """Test that the lines of a code block come back empty, and the lines around it come back unchanged."""
        markdown = "Intro\n\n```console\n$ update-time\n```\n\nOutro\n"
        self.assertEqual(without_code_blocks(markdown), "Intro\n\n\n\n\n\nOutro")


class AnchorTest(unittest.TestCase):
    """Unit tests for the anchor GitHub gives a heading."""

    @kills.replace(
        _combining_mark,
        'unicodedata.category(match[0]).startswith("M")',
        r'match[0] == "\ufe0f"',
        "only the U+FE0F after an emoji is kept, so another combining mark is dropped where GitHub keeps it",
        case="Cafe\u0301",
    )
    @kills.replace(
        _combining_mark,
        'unicodedata.category(match[0]).startswith("M")',
        "unicodedata.combining(match[0])",
        "only a mark with a combining class is kept, so the U+FE0F after an emoji such as ⚠️ is dropped",
        case="\u26a0\ufe0f Warnings",
    )
    @kills.replace(
        markdown,
        r"[^\w\s-]",
        r"[^\w\s.-]",
        "a dot is kept, so the anchor of a heading quoting a file name does not match GitHub's",
        case="`pyproject.toml` dependencies",
    )
    def test_github_anchor_rules(self):
        """Test that the anchor is lower-cased, drops punctuation and emoji, keeps marks, and hyphenates spaces."""
        cases = {
            "\u26a0\ufe0f Warnings": "#\ufe0f-warnings",
            "Cafe\u0301": "#cafe\u0301",
            "`pyproject.toml` dependencies": "#pyprojecttoml-dependencies",
        }
        for heading, expected in cases.items():
            with self.subTest(heading=heading):
                self.assertEqual(anchor(heading), expected)


class AnchorsTest(unittest.TestCase):
    """Unit tests for the anchors the headings of a document provide."""

    def test_comment_in_a_code_block_provides_no_anchor(self):
        """Test that a comment in a fenced code block is not read as a heading, so a link can't resolve against it."""
        document = "# Update-time\n\n```dockerfile\n# update-time: ignore\nFROM python:3.12\n```\n"
        self.assertEqual(anchors(document), {"#update-time"})

    def test_a_repeated_heading_provides_a_numbered_anchor(self):
        """Test that each repeat of a heading provides the anchor GitHub numbers it by."""
        self.assertEqual(anchors("# Markers\n\n## Markers\n\n### Markers\n"), {"#markers", "#markers-1", "#markers-2"})


class LinesWithoutCodeBlocksTest(unittest.TestCase):
    """Unit tests for reading a document's lines with its fenced code blocks left out."""

    def test_code_block_lines_come_back_empty_and_keep_their_number(self):
        """Test that every line keeps its own number, and that the lines of a code block come back empty."""
        markdown = "Intro\n\n```console\n$ update-time\n```\n\nOutro\n"
        expected = [(1, "Intro"), (2, ""), (3, ""), (4, ""), (5, ""), (6, ""), (7, "Outro")]
        self.assertEqual(list(lines_without_code_blocks(markdown)), expected)

    @kills.delete(lines_without_code_blocks, ".lstrip()", "a code block indented under a list item is read as prose")
    def test_code_block_indented_under_a_list_item_comes_back_empty(self):
        """Test that a fence indented under a list item opens and closes a code block."""
        markdown = "1. Item:\n\n   ```console\n   $ update-time\n   ```\n\n2. Next\n"
        expected = [(1, "1. Item:"), (2, ""), (3, ""), (4, ""), (5, ""), (6, ""), (7, "2. Next")]
        self.assertEqual(list(lines_without_code_blocks(markdown)), expected)
