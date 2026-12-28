"""Markdown facts shared by the tools that check the documentation."""

import re
from collections import Counter
from typing import Final
lazy from collections.abc import Iterator

from update_time.formats.markdown import heading, is_fence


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


def lines_without_code_blocks(markdown: str) -> Iterator[tuple[int, str]]:
    """Yield each line with its number, empty where the line is a code fence or sits inside a fenced code block.

    The lines come back empty rather than left out, so that a line number still points at the line it came from,
    and so that a block between two tables still parts them.
    """
    in_code_block = False
    for line_number, line in enumerate(markdown.splitlines(), start=1):
        fence = is_fence(line.lstrip())
        if fence:
            in_code_block = not in_code_block
        yield line_number, "" if in_code_block or fence else line


def _anchor(heading: str) -> str:
    """Return the anchor GitHub gives the heading, which the built page has as well."""
    return f"#{_ANCHOR_PATTERN.sub('', heading).lower().replace(' ', '-')}"


def heading_titles(markdown: str, level: int) -> list[str]:
    """Return the title of each heading of the level, in document order."""
    return [title for heading_level, title in _headings(markdown) if heading_level == level]


_ANCHOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^\w\s-]")
