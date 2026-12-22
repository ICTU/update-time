"""Locating and rewriting the text a regular expression matched, composing text from parts, and splitting lists."""

lazy import re
lazy from collections.abc import Iterable


def prose_list(items: Iterable[str]) -> str:
    """Return the items as a sentence lists them: `a`, `a and b`, or `a, b, and c`."""
    *rest, last = items
    if not rest:
        return last
    serial_comma = "," if len(rest) > 1 else ""
    return f"{', '.join(rest)}{serial_comma} and {last}"


def comma_separated(text: str) -> list[str]:
    """Return the entries of a comma-separated list, each without the whitespace around it, leaving out empty ones."""
    return [stripped for entry in text.split(",") if (stripped := entry.strip())]


def line_number(text: str, offset: int) -> int:
    """Return the 1-based number of the line the offset falls on."""
    return text.count("\n", 0, offset) + 1


def line_ending(text: str) -> str:
    """Return the line ending the text's first line ends in, or a line feed where it does not end in one."""
    first_line = next(iter(text.splitlines(keepends=True)), "")
    return first_line.removeprefix(first_line.rstrip("\r\n")) or "\n"


def column(text: str, offset: int) -> int:
    """Return the 0-based column the offset sits at on its own line."""
    return offset - text.rfind("\n", 0, offset) - 1


def rewrite_string(match: re.Match[str], replacements: dict[str, str]) -> str:
    """Return the whole string the match came from, with the match's named groups replaced."""
    return replace_match(match, _rewrite_match(match, replacements))


def replace_match(match: re.Match[str], replacement: str) -> str:
    """Return the whole string the match came from, with the matched text replaced by `replacement`."""
    string = match.string
    return string[: match.start()] + replacement + string[match.end() :]


def _rewrite_match(match: re.Match[str], replacements: dict[str, str]) -> str:
    """Return the matched text with the named groups replaced, leaving the rest of the match untouched.

    Only the spans the regex captured are rewritten, so the same value occurring elsewhere within the match is left
    alone. Groups are replaced right-to-left, so an earlier replacement doesn't shift the spans still to come.
    """
    text = match.group(0)
    offset = match.start()
    for group in sorted(replacements, key=match.start, reverse=True):
        start, end = match.span(group)
        text = text[: start - offset] + replacements[group] + text[end - offset :]
    return text
