"""Markdown facts shared by the tools that check the documentation."""

import re
from collections import Counter
from typing import Final

from update_time.formats.markdown import heading

from shared.tools.markdown import lines_without_code_blocks


def anchored_headings(markdown: str) -> list[tuple[str, str]]:
    """Return the anchor and title of each heading in document order, numbering each repeat as GitHub does."""
    repeats: Counter[str] = Counter()
    anchored = []
    for _level, title in _headings(markdown):
        base = _anchor(title)
        anchored.append((f"{base}-{repeats[base]}" if repeats[base] else base, title))
        repeats[base] += 1
    return anchored


def _headings(markdown: str) -> list[tuple[int, str]]:
    """Return the level and title of each heading, in document order.

    Headings in fenced code blocks are left out, so a `#` line in a sample is read as the comment it is.
    """
    marked = (heading(line) for line in without_code_blocks(markdown).splitlines())
    return [(level, title) for level, title in filter(None, marked) if title]


def without_code_blocks(markdown: str) -> str:
    """Return the markdown with the content of its fenced code blocks removed."""
    return "\n".join(line for _line_number, line in lines_without_code_blocks(markdown))


def _anchor(heading: str) -> str:
    """Return the anchor GitHub gives the heading, which the built page has as well."""
    return f"#{_ANCHOR_PATTERN.sub('', heading).lower().replace(' ', '-')}"


def heading_titles(markdown: str, level: int) -> list[str]:
    """Return the title of each heading of the level, in document order."""
    return [title for heading_level, title in _headings(markdown) if heading_level == level]


_ANCHOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^\w\s-]")
