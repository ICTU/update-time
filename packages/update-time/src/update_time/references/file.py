"""Rewrite the references in a file with the line-rewrite engine."""

lazy import re
lazy from pathlib import Path

from update_time.io.file import rewrite_file
lazy from update_time.domain.reference import Reference
lazy from update_time.domain.source import Source
lazy from update_time.io.log import Logger
lazy from update_time.primitives.line import Line

from .rewrite import update_references_in_lines


def update_file(
    path: Path,
    *regexps: str | re.Pattern[str],
    source: Source,
    logger: Logger,
    dependency: str = "",
    declared: Reference | None = None,
) -> list[Line]:
    """Update the references in the file, write it back if the new lines differ from the old ones, and return them.

    Multiple regexps are applied in turn to the same content, so a file that pins more than one kind of reference (a
    devcontainer.json's base `image` and its `features`) is read and written once, not once per regexp.
    """
    return rewrite_file(
        path,
        lambda lines: update_references_in_lines(
            lines, *regexps, source=source, logger=logger, dependency=dependency, declared=declared
        ),
        logger,
    )
