"""Markdown facts shared by the tools that check prose and documentation."""

lazy from collections.abc import Iterator


def lines_without_code_blocks(markdown: str) -> Iterator[tuple[int, str]]:
    """Yield each line with its number, empty where the line is a code fence or sits inside a fenced code block.

    The lines come back empty rather than left out, so that a line number still points at the line it came from,
    and so that a block between two tables still parts them.
    """
    fences = ("```", "~~~")
    in_code_block = False
    for line_number, line in enumerate(markdown.splitlines(), start=1):
        fence = line.lstrip().startswith(fences)
        if fence:
            in_code_block = not in_code_block
        yield line_number, "" if in_code_block or fence else line
