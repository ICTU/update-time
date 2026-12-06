"""Markdown facts shared by the tools that generate the README and check it."""

import re
import unicodedata
from collections import Counter
from typing import TYPE_CHECKING, Final

from update_time.formats.markdown import heading, is_fence

if TYPE_CHECKING:
    from collections.abc import Iterator


def anchors(markdown: str) -> set[str]:
    """Return the anchor that each heading in the document provides."""
    return {provided for provided, _level, _title in anchored_headings(markdown)}


def anchored_headings(markdown: str) -> list[tuple[str, int, str]]:
    """Return the anchor, level, and title of each heading in document order, numbering each repeat as GitHub does."""
    repeats: Counter[str] = Counter()
    anchored = []
    for level, title in headings(markdown):
        base = anchor(title)
        anchored.append((f"{base}-{repeats[base]}" if repeats[base] else base, level, title))
        repeats[base] += 1
    return anchored


def headings(markdown: str, min_level: int = 1, max_level: int = 6) -> list[tuple[int, str]]:
    """Return the level and title of each heading between the levels given, in document order.

    Headings in fenced code blocks are left out, so a `#` line in a sample is read as the comment it is.
    """
    marked = (heading(line) for line in without_code_blocks(markdown).splitlines())
    return [(level, title) for level, title in filter(None, marked) if title and min_level <= level <= max_level]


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


def anchor(heading: str) -> str:
    """Return the anchor GitHub gives the heading.

    The heading is lower-cased, everything that is not a word character, a combining mark, a space, or a hyphen is
    dropped, and the remaining spaces become hyphens. An emoji is dropped but the space after it is not, which is why
    the anchor of a chapter whose heading starts with one begins with a hyphen. Some emoji, such as ⚠️, are followed by
    the combining mark U+FE0F, so the anchor of `⚠️ Warnings` begins with U+FE0F.
    """
    return f"#{_ANCHOR_PATTERN.sub(_combining_mark, heading).lower().replace(' ', '-')}"


def _combining_mark(match: re.Match[str]) -> str:
    """Return the matched character where it is a combining mark, and the empty string otherwise."""
    return match[0] if unicodedata.category(match[0]).startswith("M") else ""


def sections(markdown: str, level: int) -> dict[str, str]:
    """Return the text under each heading of the level, keyed by its title, up to the next heading at or above it.

    A heading in a fenced code block is sample content, so it stays in the text of the section around it.
    """
    bodies: dict[str, list[str]] = {}
    body: list[str] | None = None
    blanked = (line for _line_number, line in lines_without_code_blocks(markdown))
    for line, outside_code in zip(markdown.splitlines(keepends=True), blanked, strict=True):
        if (marked := heading(outside_code)) and marked[0] <= level:
            body = bodies.setdefault(marked[1], []) if marked[0] == level else None
        elif body is not None:
            body.append(line)
    return {title: "".join(lines) for title, lines in bodies.items()}


_ANCHOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"[^\w\s-]")
