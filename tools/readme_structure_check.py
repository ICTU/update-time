"""Check the README's structure: the types its tables list, the details chapter's sections, its links, and its lines.

The Files table and the overview are held to the declared dependency types, so a type that is declared but never
documented fails the check. Any other table of the types fails it too, since it would repeat the details chapter.

The details chapter carries one section per dependency type, and each of those sections answers the same questions in
the same order. A question left out of one type's section is invisible in prose review, so it is checked here, and so
is each internal link, since an anchor that no heading provides fails no other check and shows up only when a reader
clicks it.

Each paragraph and heading sits on a line of its own, with a blank line above it, so a line directly above one is
a blank line lost in an edit. Markdown renders such a paragraph as part of the paragraph, list item, block quote, or
table above it.

A document linking into the README, such as the log-message index, has the anchor of each link checked against the
README's headings. Where a link's text names the section and the subsection it points at, that text is checked too,
since renaming a section leaves both stale without a word.
"""

import re
import sys
from itertools import pairwise
from pathlib import Path
from typing import Final

from tools.markdown import (
    anchor,
    anchored_headings,
    anchors,
    headings,
    lines_without_code_blocks,
    sections,
    without_code_blocks,
)
from update_time.domain.dependency_type import DEPENDENCY_TYPES

# The dependency types every table has to answer for, in the order the tables have to list them in.
_TYPE_NAMES: Final[tuple[str, ...]] = tuple(dependency_type.name for dependency_type in DEPENDENCY_TYPES)

_ROW_LINK: Final[re.Pattern[str]] = re.compile(
    r"""
    ^\[(?P<label>[^\]]+)\]  # the link's label
    \((?P<anchor>\#[^)]+)\)$  # the anchor it points at
    """,
    re.VERBOSE,
)

_SUBSECTIONS: Final[tuple[str, ...]] = (
    "What files are updated?",
    "What dependencies are updated?",
    "What versions are updated?",
    "Pinning",
    "Cooldown",
    "Stale dependencies",
    "Yanked dependencies",
    "Vulnerable dependencies",
    "Archived dependencies",
    "Markers",
)


def _section_bodies(markdown: str) -> dict[str, str]:
    """Return the text of each dependency type section in the details chapter, keyed by its title."""
    chapters = sections(markdown, 2).items()
    return sections(next((body for title, body in chapters if "Details per dependency type" in title), ""), 3)


def _sections(markdown: str) -> dict[str, list[str]]:
    """Return each dependency type section in the details chapter with its subsection titles, in document order."""
    return {
        title: [subsection for _level, subsection in headings(body, 4, 4)]
        for title, body in _section_bodies(markdown).items()
    }


_LINKS_PATTERN: Final[re.Pattern[str]] = re.compile(r"\]\((#[^)]+)\)")


def _anchor_problems(markdown: str) -> list[str]:
    """Return a message for each internal link that points at an anchor no heading in the document provides."""
    provided = anchors(markdown)
    links = _LINKS_PATTERN.findall(markdown)
    return [f"no heading provides the anchor '{link}'" for link in links if link not in provided]


# The start of a line that is not a paragraph's, and so may sit directly below another line: an indented line, a
# table row, a block quote, HTML, or a list item.
_NOT_A_PARAGRAPH: Final[re.Pattern[str]] = re.compile(r"\s|[|><-]|\d+\. ")


def _run_on_problems(markdown: str) -> list[str]:
    """Return a message for each line directly above a paragraph or a heading, where a blank line belongs."""
    return [
        f"line {number} runs into the line below it"
        for (number, line), (_, below) in pairwise(lines_without_code_blocks(markdown))
        if line and _is_paragraph(below)
    ]


def _is_paragraph(line: str) -> bool:
    """Return whether the line is a line of a paragraph or a heading, both of which a blank line has to part."""
    return bool(line) and not _NOT_A_PARAGRAPH.match(line)


# What separates the section from the subsection in the text of a link into the README.
_SEPARATOR: Final[str] = " \N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK} "

# A link into the README, with its text, which can name a section and a subsection, as a link to Hash drift under
# Pinning does.
_README_LINK: Final[re.Pattern[str]] = re.compile(
    r"""
    \[(?P<text>(?:[^\[\]]|\[[^\]]*\])+)\]  # the text, which can quote a bracket, as in `ignore[update]`
    \(\.\./README\.md(?P<anchor>\#[^)]+)\)  # the anchor of the heading
    """,
    re.VERBOSE,
)


def _link_text_problems(document: str, readme: str) -> list[str]:
    """Return a message for each link into the README that does not match the README's headings."""
    texts = _section_link_texts(readme)
    return [problem for link in _README_LINK.finditer(document) if (problem := _link_text_problem(link, texts))]


def _link_text_problem(link: re.Match[str], texts: dict[str, str]) -> str | None:
    """Return a message where the README lacks the link's anchor, or where the link's text names other headings."""
    if (expected := texts.get(link["anchor"])) is None:
        return f"no heading in the README provides the anchor '{link['anchor']}'"
    if _SEPARATOR not in link["text"] or link["text"] == expected:
        return None
    return f"the link [{link['text']}] should read [{expected}]"


def _section_link_texts(readme: str) -> dict[str, str]:
    """Return the text a link to each heading of the README reads: the heading's parent, then the heading."""
    parents: dict[int, str] = {}
    texts = {}
    for provided, level, title in anchored_headings(readme):
        texts[provided] = f"{parents.get(level - 1, '')}{_SEPARATOR}{title}"
        parents[level] = title
    return texts


def _tables(markdown: str) -> dict[str, list[tuple[str, str]]]:
    """Return each table's rows as a dependency type and the answer given for it, keyed by the column's question."""
    return {
        header.split("|")[2].strip(): [(cells[1], cells[2]) for cells in rows]
        for header, rows in _tables_of(markdown, "| Dependency type |")
    }


def _tables_of(markdown: str, header_prefix: str) -> list[tuple[str, list[list[str]]]]:
    """Return each table whose header starts with the prefix, as its header and the stripped cells of each row."""
    tables: list[tuple[str, list[list[str]]]] = []
    rows: list[list[str]] | None = None
    for line in without_code_blocks(markdown).splitlines():
        if line.startswith(header_prefix):
            tables.append((line, rows := []))
        elif rows is not None and line.startswith("|"):
            cells = [cell.strip() for cell in line.split("|")]
            # The separator row holds only dashes, alignment colons, and spaces, so it is left out.
            if set(cells[1]) - set("-: "):
                rows.append(cells)
        else:
            rows = None
    return tables


def _list_problems(found: list[str], expected: list[str], subject: str, item: str) -> list[str]:
    """Return a message for each item the subject leaves out, adds, or carries out of order.

    The order is only reported once the subject has exactly the expected items, since one left out shifts every
    item after it, which would bury the omission under a report per item.
    """
    messages = [f"{subject} is missing the {item} '{name}'" for name in expected if name not in found]
    messages += [f"{subject} has an unexpected {item} '{name}'" for name in found if name not in expected]
    pairs = zip(found, expected, strict=False)  # Not strict: the lengths differ when one is missing.
    misplaced = [(seen, wanted) for seen, wanted in pairs if seen != wanted]
    if not messages and misplaced:
        seen, wanted = misplaced[0]
        messages.append(f"{subject} has the {item} '{seen}' where '{wanted}' was expected")
    return messages


def _row_label(row: str) -> str:
    """Return the dependency type the row names, whether the row links to its section or names it plainly."""
    return match["label"] if (match := _ROW_LINK.match(row)) else row


def _row_labels(rows: list[tuple[str, str]]) -> list[str]:
    """Return the dependency type each of the table's rows names."""
    return [_row_label(row) for row, _answer in rows]


def _files_problems(markdown: str) -> list[str]:
    """Return a message for each file type a dependency type declares that its row in the Files table doesn't name.

    A type with no row at all is left to the table check. Backticks are dropped from the cell before looking, so
    a file type the README spells as code is found.
    """
    # The table naming each dependency type's files is found by what its second column answers.
    files_table = "Files"
    cells = {_row_label(row): files.replace("`", "") for row, files in _tables(markdown).get(files_table, [])}
    problems = []
    for dependency_type in DEPENDENCY_TYPES:
        if (cell := cells.get(dependency_type.name)) is None:
            continue
        problems += [
            f"the '{files_table}' table's row '{dependency_type.name}' doesn't name '{file_type.name}'"
            for file_type in dependency_type.file_types
            if file_type.name not in cell
        ]
    return problems


# The tables that list the dependency types, by the header of their second column: each type's files, and the overview.
_TABLE_HEADERS: Final[frozenset[str]] = frozenset({"Files", "Hash pin"})


def _table_problems(markdown: str) -> list[str]:
    """Return a message for each way a table differs from the declared types, and each table repeating the details."""
    tables = _tables(markdown)
    problems = [
        *_list_problems(_row_labels(rows), list(_TYPE_NAMES), f"the '{header}' table", "row")
        for header, rows in tables.items()
    ]
    return problems + [f"the '{header}' table repeats the details" for header in tables if header not in _TABLE_HEADERS]


def _row_link_problems(markdown: str) -> list[str]:
    """Return a message for each table row whose section doesn't name the dependency type the row labels."""
    titles = {anchor(title): title for _level, title in headings(markdown)}
    return [
        f"the '{header}' table's row '{match['label']}' links to '{title}', which doesn't name it"
        for header, rows in _tables(markdown).items()
        for row, _answer in rows
        if (match := _ROW_LINK.match(row))
        and (title := titles.get(match["anchor"]))
        and not _documents(title, match["label"])
    ]


def _documents(title: str, name: str) -> bool:
    """Return whether the section title documents the dependency type.

    The title documents the type when it holds the type's name. A section shared by two types names both, so the
    name has to appear in the title rather than be all of it.
    """
    return name.lower() in title.lower()


def _type_section_problems(markdown: str) -> list[str]:
    """Return a message for each dependency type with no section of its own, and each section documenting none."""
    titles = list(_sections(markdown))
    problems = [
        f"the details chapter has no section for '{name}'"
        for name in _TYPE_NAMES
        if not any(_documents(title, name) for title in titles)
    ]
    problems += [
        f"the details chapter's section '{title}' documents no dependency type"
        for title in titles
        if not any(_documents(title, name) for name in _TYPE_NAMES)
    ]
    return problems


def _file_rows(body: str) -> list[list[str]]:
    """Return the files each table in the section lists, one list per table whose first column names files."""
    return [[cells[1] for cells in rows] for _, rows in _tables_of(body, "| Files |")]


def _file_type_problems(markdown: str) -> list[str]:
    """Return a message for each table of files that differs from the file types its section's types declare."""
    problems = []
    for title, body in _section_bodies(markdown).items():
        expected = [
            file_type.name
            for dependency_type in DEPENDENCY_TYPES
            if _documents(title, dependency_type.name)
            for file_type in dependency_type.file_types
        ]
        for rows in _file_rows(body):
            problems += _list_problems(rows, expected, f"the files table in '{title}'", "row")
    return problems


def _subsection_problems(title: str, subsections: list[str]) -> list[str]:
    """Return a message for each subsection the type section leaves out, adds, or carries out of order."""
    return _list_problems(subsections, list(_SUBSECTIONS), title, "subsection")


def _problems(markdown: str) -> list[str]:
    """Return a message for each way the document differs from the structure the dependency types call for.

    Renaming the details chapter, or emptying it, leaves every declared dependency type without a section, which
    `_type_section_problems` reports one type at a time.
    """
    subsection_problems = [
        *_subsection_problems(title, subsections) for title, subsections in _sections(markdown).items()
    ]
    return (
        subsection_problems
        + _type_section_problems(markdown)
        + _table_problems(markdown)
        + _files_problems(markdown)
        + _file_type_problems(markdown)
        + _row_link_problems(markdown)
        + _anchor_problems(markdown)
        + _run_on_problems(markdown)
    )


def _document_problems(document: str, readme: str) -> list[str]:
    """Return a message for each link into the README that does not match its headings, and each run-on line."""
    return _link_text_problems(document, readme) + _run_on_problems(document)


def main() -> int:
    """Report the problems of the README at the first path, and of the documents linking into it at the other paths.

    Return the exit code.
    """
    readme, *documents = [Path(argument) for argument in sys.argv[1:]]
    readme_text = readme.read_text()
    reports = [(readme, _problems(readme_text))]
    reports += [(path, _document_problems(path.read_text(), readme_text)) for path in documents]
    exit_code = 0
    for path, problems in reports:
        for problem in problems:
            sys.stdout.write(f"{path}: {problem}\n")
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
