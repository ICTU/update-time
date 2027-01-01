"""Check the structure of the documentation: the pages of the dependency types, the tables, the links, and the lines.

The README is checked as the pages are, with its links to the pages online read as links to the pages themselves.

Each dependency type has a page whose title names it, and each of those pages answers the same questions in the same
order. A question that one page leaves out is invisible in prose review, so it is checked here.

The Files table and the overview are held to the declared dependency types, so a type that is declared but never
documented fails the check. A row that links to a page has to link to the page of its type. Any other table of the
types fails the check too, since it would repeat the pages of the types. The README repeats the Files table, so its
rows have to equal those of the documentation.

Each paragraph and heading sits on a line of its own, with a blank line above it, so a line directly above one is
a blank line lost in an edit. Markdown renders such a paragraph as part of the paragraph, list item, block quote, or
table above it.

Where the text of a link names a page and a heading, it has to name the ones the link points at. Renaming a heading
leaves such a text stale without a word. A link of the README to a page or a heading that does not exist is reported
here, since Sphinx reads the links of the pages alone.
"""

import re
import sys
from itertools import pairwise
from pathlib import Path
from typing import Final
lazy from collections.abc import Iterable, Mapping

from tools.markdown import anchored_headings, heading_titles, without_code_blocks
from update_time.domain.dependency_type import DEPENDENCY_TYPES

from shared.tools.markdown import lines_without_code_blocks

# The dependency types every table has to answer for, in the order the tables have to list them in.
_TYPE_NAMES: Final[tuple[str, ...]] = tuple(dependency_type.name for dependency_type in DEPENDENCY_TYPES)

_ROW_LINK: Final[re.Pattern[str]] = re.compile(
    r"""
    ^\[(?P<label>[^\]]+)\]  # the link's label
    \((?P<page>[^)]+)\)$  # the page it points at
    """,
    re.VERBOSE,
)

_SECTIONS: Final[tuple[str, ...]] = (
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


# The start of a line that is not a paragraph's, and so may sit directly below another line: an indented line, a
# table row, a block quote, HTML, a directive or an option of one, or a list item.
_NOT_A_PARAGRAPH: Final[re.Pattern[str]] = re.compile(r"\s|[|><:-]|\d+\. ")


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


# What separates the page from the heading in the text of a link that names both.
_SEPARATOR: Final[str] = " \N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK} "

# A link whose text names a page and a heading on it, as a link to the pinning of Docker images does.
_HEADING_LINK: Final[re.Pattern[str]] = re.compile(
    rf"""
    \[(?P<text>[^\[\]]+{re.escape(_SEPARATOR)}[^\[\]]+)\]  # the title of the page, and the heading
    \((?P<target>[^)]+)\)  # the page, and the anchor of the heading
    """,
    re.VERBOSE,
)


def _link_text_problems(markdown: str, link_texts: Mapping[str, str]) -> list[str]:
    """Return a message for each link that names another page or heading than it links to.

    A target that is not among the link texts does not exist, which Sphinx reports.
    """
    return [
        f"the link [{link['text']}] should read [{expected}]"
        for link in _HEADING_LINK.finditer(markdown)
        if (expected := link_texts.get(link["target"], link["text"])) != link["text"]
    ]


def _link_texts(name: str, markdown: str) -> dict[str, str]:
    """Return the text of a link to the page and to each of its headings, by the target of the link."""
    title = _title(markdown)
    texts = {f"{name}{anchor}": f"{title}{_SEPARATOR}{heading}" for anchor, heading in anchored_headings(markdown)}
    return {name: title} | texts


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
    """Return the dependency type the row names, whether the row links to its page or names it plainly."""
    return match["label"] if (match := _ROW_LINK.match(row)) else row


def _row_labels(rows: list[tuple[str, str]]) -> list[str]:
    """Return the dependency type each of the table's rows names."""
    return [_row_label(row) for row, _answer in rows]


def _files_problems(markdown: str) -> list[str]:
    """Return a message for each file type a dependency type declares that its row in the Files table doesn't name.

    A type with no row at all is left to the table check. Backticks are dropped from the cell before looking, so
    a file type the table spells as code is found.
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


def _row_link_problems(markdown: str, titles: Mapping[str, str]) -> list[str]:
    """Return a message for each table row that links to a page whose title doesn't name the row's dependency type."""
    return [
        f"the '{header}' table's row '{match['label']}' links to '{title}', which doesn't name it"
        for header, rows in _tables(markdown).items()
        for row, _answer in rows
        if (match := _ROW_LINK.match(row))
        and (title := titles.get(match["page"]))
        and not _documents(title, match["label"])
    ]


def _differing_row_problems(readme: str, pages: Iterable[str]) -> list[str]:
    """Return a message for each row of the README's Files table that the Files table of the pages doesn't hold."""
    header_prefix = "| Dependency type | Files |"
    documented = [row for _header, rows in _tables_of("\n\n".join(pages), header_prefix) for row in rows]
    return [
        f"the 'Files' table's row '{_row_label(row[1])}' differs from the documentation"
        for _header, rows in _tables_of(readme, header_prefix)
        for row in rows
        if row not in documented
    ]


def _documents(title: str, name: str) -> bool:
    """Return whether the title is that of a page documenting the dependency type.

    A page shared by two types names both, so the name has to appear in the title rather than be all of it.
    """
    return name.lower() in title.lower()


def _title(markdown: str) -> str:
    """Return the title of the page, or the empty string where the page includes another file, title and all."""
    return next(iter(heading_titles(markdown, 1)), "")


def _type_page_problems(markdown: str) -> list[str]:
    """Return a message for each way the page of a dependency type differs from what the type calls for."""
    title = _title(markdown)
    documented = [dependency_type for dependency_type in DEPENDENCY_TYPES if _documents(title, dependency_type.name)]
    if not documented:
        return []
    problems = _list_problems(heading_titles(markdown, 2), list(_SECTIONS), title, "section")
    files = [file_type.name for dependency_type in documented for file_type in dependency_type.file_types]
    for _header, rows in _tables_of(markdown, "| Files |"):
        problems += _list_problems([cells[1] for cells in rows], files, f"the files table in '{title}'", "row")
    return problems


def _page_problems(markdown: str) -> list[str]:
    """Return a message for each way the page differs from the structure the dependency types call for."""
    return (
        _type_page_problems(markdown)
        + _table_problems(markdown)
        + _files_problems(markdown)
        + _run_on_problems(markdown)
    )


def _pages(docs: Path) -> dict[Path, str]:
    """Return the text of each page in the folder, from its template where it has one."""
    templates = list(docs.glob("*.md.in"))
    generated = {template.with_suffix("") for template in templates}
    sources = [*templates, *(page for page in docs.glob("*.md") if page not in generated)]
    return {source: source.read_text() for source in sorted(sources)}


def _name(source: Path) -> str:
    """Return the file name of the page, given the file its text comes from."""
    return source.name.removesuffix(".in")


# The target of a link of the README to a page of the documentation online, or to a heading on it.
_ONLINE_PAGE: Final[re.Pattern[str]] = re.compile(
    r"""
    https://update-time\.readthedocs\.io/en/latest/
    (?P<name>[^)\#]+)\.html  # the name of the page, without an extension
    (?P<anchor>\#[^)]+)?  # the anchor of the heading
    """,
    re.VERBOSE,
)


# The target of a link between the pages, from the target of a link to the page online.
_PAGE_TARGET: Final[str] = r"\g<name>.md\g<anchor>"

# The target of a link of the README into the documentation online, whether or not it is written as that of a page. The
# home page and the screenshot are not among the pages, so links to those are left out.
_ONLINE_LINK: Final[re.Pattern[str]] = re.compile(r"https://update-time\.readthedocs\.io/en/latest/(?!_static/)[^)]+")


def main() -> int:
    """Report the problems of the pages in the folder at the first path and of the README at the second.

    Return the exit code.
    """
    docs, readme = Path(sys.argv[1]), Path(sys.argv[2])
    readme_text = readme.read_text()
    docs_pages = _pages(docs)
    readme_page = _ONLINE_PAGE.sub(_PAGE_TARGET, readme_text)
    pages = docs_pages | {readme: readme_page}
    titles = {_name(path): _title(page) for path, page in pages.items()}
    link_texts: dict[str, str] = {}
    for path, page in pages.items():
        link_texts |= _link_texts(_name(path), page)
    undocumented = [name for name in _TYPE_NAMES if not any(_documents(title, name) for title in titles.values())]
    reports = [(docs, [f"no page documents '{name}'" for name in undocumented])]
    reports += [
        (path, _page_problems(page) + _row_link_problems(page, titles) + _link_text_problems(page, link_texts))
        for path, page in pages.items()
    ]
    missing = [
        f"the documentation does not have {link[0]}"
        for link in _ONLINE_LINK.finditer(readme_text)
        if _ONLINE_PAGE.sub(_PAGE_TARGET, link[0]) not in link_texts
    ]
    reports.append((readme, missing + _differing_row_problems(readme_page, docs_pages.values())))
    exit_code = 0
    for path, problems in reports:
        for problem in problems:
            sys.stdout.write(f"{path}: {problem}\n")
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
