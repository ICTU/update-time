"""Check the README's structure: the types its tables list, the details chapter's sections, and its links.

Every dependency type table answers one question about each type. The tables are held to the declared dependency
types, so a type that is declared but never documented fails the check. The details chapter carries one section
per dependency type, and each of those sections answers the same questions in the same order. A question left out
of one type's section is invisible in prose review, so it is checked here, and so is each internal link, since an
anchor that no heading provides fails no other check and shows up only when a reader clicks it.

A document linking into the README, such as the log-message index, names the section and the subsection a link points
at. That text and the anchor are checked against the README's headings, since renaming a section leaves both stale
without a word.
"""

import re
import sys
from pathlib import Path
from typing import Final

from tools.markdown import anchor, anchored_headings, anchors, headings, without_code_blocks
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


_CHAPTERS_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?m)^(?=## )")


def _details_chapter(markdown: str) -> str:
    """Return the text of the details chapter, or the empty string when the document has none."""
    chapters = _CHAPTERS_PATTERN.split(markdown)
    details_chapter = "Details per dependency type"
    return "".join(chapter for chapter in chapters if details_chapter in chapter.partition("\n")[0])


_SECTION_BODIES_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?m)^### (.+)$")


def _section_bodies(markdown: str) -> dict[str, str]:
    """Return the text of each dependency type section in the details chapter, keyed by its title."""
    parts = _SECTION_BODIES_PATTERN.split(_details_chapter(markdown))[1:]  # Title, body, title, body, ...
    return dict(zip(parts[::2], parts[1::2], strict=True))


_SECTIONS_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?m)^#### (.+)$")


def _sections(markdown: str) -> dict[str, list[str]]:
    """Return each dependency type section in the details chapter with its subsection titles, in document order."""
    return {title: _SECTIONS_PATTERN.findall(body) for title, body in _section_bodies(markdown).items()}


_LINKS_PATTERN: Final[re.Pattern[str]] = re.compile(r"\]\((#[^)]+)\)")


def _anchor_problems(markdown: str) -> list[str]:
    """Return a message for each internal link that points at an anchor no heading in the document provides."""
    provided = anchors(markdown)
    links = _LINKS_PATTERN.findall(markdown)
    return [f"no heading provides the anchor '{link}'" for link in links if link not in provided]


# What separates the section from the subsection in the text of a link into the README.
_SEPARATOR: Final[str] = " \N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK} "

# A link into the README whose text names a section and a subsection, such as a link to Hash drift under Pinning.
_SECTION_LINK: Final[re.Pattern[str]] = re.compile(
    rf"""
    \[(?P<text>[^\]]+?{re.escape(_SEPARATOR)}[^\]]+)\]  # the section and the subsection
    \(\.\./README\.md(?P<anchor>\#[^)]+)\)  # the anchor of the subsection
    """,
    re.VERBOSE,
)


def _link_text_problems(document: str, readme: str) -> list[str]:
    """Return a message for each link into the README that does not match the README's headings."""
    texts = _section_link_texts(readme)
    return [problem for link in _SECTION_LINK.finditer(document) if (problem := _link_text_problem(link, texts))]


def _link_text_problem(link: re.Match[str], texts: dict[str, str]) -> str | None:
    """Return a message where the README lacks the link's anchor, or where the link's text names other headings."""
    if (expected := texts.get(link["anchor"])) is None:
        return f"no heading in the README provides the anchor '{link['anchor']}'"
    return None if link["text"] == expected else f"the link [{link['text']}] should read [{expected}]"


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


def _table_problems(markdown: str) -> list[str]:
    """Return a message for each way a dependency type table differs from the declared dependency types."""
    return [
        problem
        for header, rows in _tables(markdown).items()
        for problem in _list_problems(_row_labels(rows), list(_TYPE_NAMES), f"the '{header}' table", "row")
    ]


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
        problem
        for title, subsections in _sections(markdown).items()
        for problem in _subsection_problems(title, subsections)
    ]
    return (
        subsection_problems
        + _type_section_problems(markdown)
        + _table_problems(markdown)
        + _files_problems(markdown)
        + _file_type_problems(markdown)
        + _row_link_problems(markdown)
        + _anchor_problems(markdown)
    )


def main() -> int:
    """Report the problems of the README at the first path, and of the links into it at the other paths.

    Return the exit code.
    """
    readme, *documents = [Path(argument) for argument in sys.argv[1:]]
    readme_text = readme.read_text(encoding="utf-8")
    reports = [(readme, _problems(readme_text))]
    reports += [(path, _link_text_problems(path.read_text(encoding="utf-8"), readme_text)) for path in documents]
    exit_code = 0
    for path, problems in reports:
        for problem in problems:
            sys.stdout.write(f"{path}: {problem}\n")
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
