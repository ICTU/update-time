"""Unit tests for the README structure check."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Final
from unittest.mock import patch

from mutation_time.mutation import kills
from tools import readme_structure_check
from tools.readme_structure_check import (
    _SEPARATOR,
    _SUBSECTIONS,
    _link_text_problem,
    _link_text_problems,
    _problems,
    _row_link_problems,
    _run_on_problems,
    _sections,
    _table_problems,
    _tables,
    _type_section_problems,
    main,
)

from update_time.domain.dependency_type import DEPENDENCY_TYPES

from tests.file_mocks import FakeFiles

# The dependency types the README has to answer for, derived here rather than read off the check, so a fixture
# would still name them all if the check built its own list wrongly.
_TYPE_NAMES: Final[tuple[str, ...]] = tuple(dependency_type.name for dependency_type in DEPENDENCY_TYPES)


class SectionsTest(unittest.TestCase):
    """Unit tests for the type sections found in the document."""

    def test_each_type_section_with_its_subsections(self):
        """Test that every type section is found, with its subsections in document order."""
        expected = {"Python dependencies": list(_SUBSECTIONS), "Docker images": list(_SUBSECTIONS)}
        self.assertEqual(_sections(_details_chapter("Python dependencies", "Docker images")), expected)


def _details_chapter(*section_titles: str, subsections: tuple[str, ...] = _SUBSECTIONS) -> str:
    """Return a details chapter with a section per title, the first carrying the given subsections.

    Given no titles, the chapter documents every declared dependency type, so `_problems` reports nothing. Only
    the first section takes the given subsections, so a fault put there is reported once rather than once per
    section.
    """
    markdown = ["## 📖 Details per dependency type"]
    for index, title in enumerate(section_titles or _TYPE_NAMES):
        markdown.append(f"### {title}")
        markdown.extend(f"#### {subsection}" for subsection in (subsections if index == 0 else _SUBSECTIONS))
    return f"{'\n\n'.join(markdown)}\n"


class ProblemsTest(unittest.TestCase):
    """Unit tests for the problems reported for a document."""

    def test_complete_document_has_no_problems(self):
        """Test that a document documenting every type, each section carrying every subsection, is sound."""
        self.assertEqual(_problems(_details_chapter()), [])

    def test_missing_subsection_is_reported(self):
        """Test that a type section without one of the subsections is reported, naming both."""
        expected = ["Python dependencies is missing the subsection 'Markers'"]
        self.assertEqual(_problems(_chapter_without_markers()), expected)

    def test_document_without_type_sections_is_reported(self):
        """Test that a document with nothing to check is reported, naming every type that has no section."""
        expected = [f"the details chapter has no section for '{name}'" for name in _TYPE_NAMES]
        documents = {
            "no details chapter at all": "## ⚡ Usage\n\nRun it.\n",
            "a details chapter without type sections": "## 📖 Details per dependency type\n\nComing soon.\n",
        }
        for description, markdown in documents.items():
            with self.subTest(document=description):
                self.assertEqual(_problems(markdown), expected)

    @kills.replace(_type_section_problems, "if not any(_documents(title, name) for title in titles)", "if not titles")
    def test_declared_type_without_a_section_is_reported(self):
        """Test that a dependency type no section in the details chapter names is reported, naming the type."""
        markdown = _details_chapter(*_TYPE_NAMES[:-1])
        self.assertEqual(_problems(markdown), [f"the details chapter has no section for '{_TYPE_NAMES[-1]}'"])

    @kills.delete(
        _type_section_problems,
        """    problems += [
        f"the details chapter's section '{title}' documents no dependency type"
        for title in titles
        if not any(_documents(title, name) for name in _TYPE_NAMES)
    ]
""",
    )
    def test_section_documenting_no_declared_type_is_reported(self):
        """Test that a section in the details chapter naming no declared dependency type is reported."""
        markdown = _details_chapter(*_TYPE_NAMES, "Cargo crates")
        expected = ["the details chapter's section 'Cargo crates' documents no dependency type"]
        self.assertEqual(_problems(markdown), expected)

    @kills.delete(_problems, "        + _files_problems(markdown)\n")
    def test_file_a_types_cell_leaves_out_is_reported(self):
        """Test that a file type a dependency type declares that its Files cell doesn't name is reported."""
        markdown = f"{_details_chapter()}\n{_files_table({_TYPE_NAMES[-1]: 'a file'})}"
        left_out = list(DEPENDENCY_TYPES)[-1].file_types[0].name
        expected = [f"the 'Files' table's row '{_TYPE_NAMES[-1]}' doesn't name '{left_out}'"]
        self.assertEqual(_problems(markdown), expected)

    def test_files_table_leaving_out_a_declared_file_type_is_reported(self):
        """Test that a table of files leaving out one of its section's declared file types is reported."""
        declared = DEPENDENCY_TYPES.docker_images.file_types
        rows = [f"| {file_type.name} | a glob |" for file_type in declared[:-1]]
        expected = [f"the files table in 'Docker images' is missing the row '{declared[-1].name}'"]
        self.assertEqual(_problems(_chapter_with_files_table(rows)), expected)

    def test_unexpected_subsection_is_reported(self):
        """Test that a type section with a subsection the other types don't have is reported, naming it."""
        markdown = _details_chapter(subsections=(*_SUBSECTIONS, "Notes"))
        self.assertEqual(_problems(markdown), ["Python dependencies has an unexpected subsection 'Notes'"])

    def test_subsections_out_of_order_are_reported(self):
        """Test that a type section carrying the expected subsections in another order is reported."""
        swapped = (*_SUBSECTIONS[:3], _SUBSECTIONS[4], _SUBSECTIONS[3], *_SUBSECTIONS[5:])
        expected = ["Python dependencies has the subsection 'Cooldown' where 'Pinning' was expected"]
        self.assertEqual(_problems(_details_chapter(subsections=swapped)), expected)


def _chapter_without_markers() -> str:
    """Return a details chapter whose first type section leaves the Markers subsection out."""
    return _details_chapter(subsections=_SUBSECTIONS[:-1])


def _files_table(cells: dict[str, str] | None) -> str:
    """Return the Files table, each type's cell naming the files it declares, save the cells given here."""
    answers = {
        dependency_type.name: ", ".join(file_type.name for file_type in dependency_type.file_types)
        for dependency_type in DEPENDENCY_TYPES
    }
    rows = "\n".join(f"| {name} | {answer} |" for name, answer in (answers | (cells or {})).items())
    return f"| Dependency type | Files |\n| --- | --- |\n{rows}\n"


def _chapter_with_files_table(rows: list[str]) -> str:
    """Return a details chapter with a table of files under the Docker images section's first subsection."""
    table = "\n".join(["| Files | Globs |", "| :- | :- |", *rows])
    marker = f"### {DEPENDENCY_TYPES.docker_images.name}\n\n#### {_SUBSECTIONS[0]}"
    return _details_chapter().replace(marker, f"{marker}\n\n{table}")


# What a table built for these tests answers for each of its dependency types, when the answer is irrelevant.
_ANSWER: Final[str] = "an answer"


class TableTest(unittest.TestCase):
    """Unit tests for the dependency types the tables list."""

    def test_tables_listing_the_declared_types_are_sound(self):
        """Test that every table is found with the types it lists, and that tables listing them all pass."""
        markdown = _dependency_type_table("Files", *_TYPE_NAMES)
        markdown += f"\n{_dependency_type_table('Hash pin', *_TYPE_NAMES)}"
        rows = [(name, _ANSWER) for name in _TYPE_NAMES]
        self.assertEqual(_tables(markdown), {"Files": rows, "Hash pin": rows})
        self.assertEqual(_table_problems(markdown), [])

    def test_table_in_a_code_block_is_not_read(self):
        """Test that a table in a fenced code block is left out, since it is sample content rather than an answer."""
        markdown = _dependency_type_table("Files", "Python dependencies")
        markdown += f"\n```markdown\n{_dependency_type_table('Hash pin', 'Docker images')}```\n"
        self.assertEqual(_tables(markdown), {"Files": [("Python dependencies", _ANSWER)]})

    def test_alignment_colons_in_the_separator_are_not_a_row(self):
        """Test that a separator row is skipped however it is written, so it is not compared as a dependency type."""
        table = _dependency_type_table("Files", *_TYPE_NAMES)
        self.assertEqual(_table_problems(table.replace("| --- | --- |", "| :-------------- | :---- |")), [])

    def test_table_missing_a_declared_type_is_reported(self):
        """Test that a table leaving out a declared dependency type is reported, naming the table and the type."""
        markdown = _dependency_type_table("Files", *_TYPE_NAMES[:-1])
        self.assertEqual(_table_problems(markdown), [f"the 'Files' table is missing the row '{_TYPE_NAMES[-1]}'"])

    def test_unexpected_row_is_reported(self):
        """Test that a table listing a type nobody declared is reported, naming the table and the type."""
        markdown = _dependency_type_table("Hash pin", *_TYPE_NAMES, "Notes")
        self.assertEqual(_table_problems(markdown), ["the 'Hash pin' table has an unexpected row 'Notes'"])

    @kills.force_false(_table_problems, "header not in _TABLE_HEADERS")
    def test_table_repeating_the_details_is_reported(self):
        """Test that a table of dependency types is reported, unless it is the Files table or the overview."""
        tables = [_dependency_type_table(header, *_TYPE_NAMES) for header in ("Files", "Hash pin", "Yank check")]
        self.assertEqual(_table_problems("\n".join(tables)), ["the 'Yank check' table repeats the details"])

    def test_rows_out_of_order_are_reported(self):
        """Test that a table listing the declared types in another order is reported, naming the row that moved."""
        swapped = (_TYPE_NAMES[1], _TYPE_NAMES[0], *_TYPE_NAMES[2:])
        expected = [f"the 'Files' table has the row '{_TYPE_NAMES[1]}' where '{_TYPE_NAMES[0]}' was expected"]
        self.assertEqual(_table_problems(_dependency_type_table("Files", *swapped)), expected)


def _dependency_type_table(header: str, *types: str) -> str:
    """Return a table of dependency types, with the header naming what its second column answers."""
    rows = "\n".join(f"| {dependency_type} | {_ANSWER} |" for dependency_type in types)
    return f"| Dependency type | {header} |\n| --- | --- |\n{rows}\n"


class RowLinkTest(unittest.TestCase):
    """Unit tests for the sections the table rows link to."""

    def test_rows_linking_to_a_section_that_names_them_pass(self):
        """Test that a row passes when its section names it, including a section two dependency types share."""
        shared = "#github-actions-and-pre-commit-hooks"
        markdown = f"| Dependency type | Files |\n| :- | :- |\n| [GitHub Actions]({shared}) | a workflow |\n"
        markdown += f"| [Pre-commit hooks]({shared}) | a config |\n\n### GitHub Actions and pre-commit hooks\n"
        self.assertEqual(_row_link_problems(markdown), [])

    def test_row_linking_to_a_section_that_does_not_name_it_is_reported(self):
        """Test that a row is reported when the section it links to doesn't name the dependency type it labels."""
        markdown = self.document("jsDelivr npm URLs", "jsDelivr")
        expected = ["the 'Files' table's row 'jsDelivr npm URLs' links to 'jsDelivr', which doesn't name it"]
        self.assertEqual(_row_link_problems(markdown), expected)

    def document(self, label: str, section: str) -> str:
        """Return a table whose one row carries the label and links to the section, followed by that section."""
        row = f"[{label}](#{section.lower().replace(' ', '-')})"
        return f"| Dependency type | Files |\n| :- | :- |\n| {row} | a file |\n\n### {section}\n"


class AnchorTest(unittest.TestCase):
    """Unit tests for the internal links checked against the headings they point at."""

    def test_link_to_a_missing_anchor_is_reported(self):
        """Test that a link to an anchor no heading provides is reported, naming the anchor."""
        expected = ["no heading provides the anchor '#no-such-heading'"]
        self.assertEqual(_problems(self.document("#no-such-heading")), expected)

    def document(self, link: str) -> str:
        """Return a sound details chapter followed by a paragraph carrying the link."""
        return f"{_details_chapter()}\nSee [the details]({link}).\n"

    def test_link_to_a_heading_in_the_document_passes(self):
        """Test that a link to an anchor a heading does provide is not reported."""
        self.assertEqual(_problems(self.document("#python-dependencies")), [])

    def test_link_to_the_documents_title_passes(self):
        """Test that a link to the document's title is not reported, since the title provides an anchor too."""
        self.assertEqual(_problems(f"# Update-time\n\n{self.document('#update-time')}"), [])


class RunOnTest(unittest.TestCase):
    """Unit tests for the lines directly above a paragraph or a heading, where a blank line belongs."""

    def test_two_paragraph_lines_in_a_row_are_reported(self):
        """Test that a paragraph line directly above another is reported, naming the line."""
        markdown = "# Title\n\nOne paragraph.\nAnother paragraph.\n"
        self.assertEqual(_run_on_problems(markdown), ["line 3 runs into the line below it"])

    @kills.replace(readme_structure_check, "[|><-]", "[|><#-]")
    def test_a_paragraph_line_directly_above_a_heading_is_reported(self):
        """Test that a paragraph line directly above a heading is reported, as the file's layout parts them."""
        markdown = "# Title\n\nA paragraph.\n## Heading\n"
        self.assertEqual(_run_on_problems(markdown), ["line 3 runs into the line below it"])

    def test_a_list_item_directly_above_a_paragraph_line_is_reported(self):
        """Test that a list item directly above a paragraph line is reported, as Markdown continues the item with it."""
        self.assertEqual(_run_on_problems("- An item.\nA paragraph.\n"), ["line 1 runs into the line below it"])

    @kills.replace(readme_structure_check, "[|><-]", "[|><]", case="list items")
    @kills.delete(readme_structure_check, r"|\d+\. ", case="numbered list items")
    @kills.replace(readme_structure_check, "[|><-]", "[|<-]", case="block quote")
    @kills.replace(readme_structure_check, "[|><-]", "[|>-]", case="HTML")
    @kills.delete(readme_structure_check, r"\s|", case="indented lines")
    def test_lines_markdown_does_not_join_into_a_paragraph_pass(self):
        """Test that lines Markdown keeps apart may sit directly above each other, and below a paragraph line."""
        lines = {
            "list items": "- One\n- Two",
            "numbered list items": "1. One\n2. Two",
            "block quote": "> [!NOTE]\n> Two",
            "HTML": "<details>\n<summary>Two</summary>",
            "indented lines": "  One\n  Two",
        }
        for case, markdown in lines.items():
            with self.subTest(case):
                self.assertEqual(_run_on_problems(f"A paragraph:\n{markdown}\n"), [])

    def test_lines_in_a_code_block_pass(self):
        """Test that the lines of a fenced code block may sit directly above each other, as code does."""
        self.assertEqual(_run_on_problems("A paragraph:\n```text\nOne\nTwo\n```\n"), [])

    @kills.delete(_problems, "        + _run_on_problems(markdown)\n")
    def test_the_problems_of_the_readme_include_a_line_running_into_the_next(self):
        """Test that the README's problems include a paragraph line directly above another."""
        markdown = f"{_details_chapter()}\nOne paragraph.\nAnother paragraph.\n"
        line = markdown.splitlines().index("One paragraph.") + 1
        self.assertEqual(_problems(markdown), [f"line {line} runs into the line below it"])


class LinkTextTest(unittest.TestCase):
    """Unit tests for the anchor of a link into the README, and its text where it names a section and a subsection."""

    SECTION = "Node engine version, Node version, and Python version"
    SUBSECTION = "What versions are updated?"
    README = f"## Details\n\n### {SECTION}\n\n#### {SUBSECTION}\n"

    def test_link_naming_another_section_than_the_targets_parent_is_reported(self):
        """Test that a link naming a section other than the one holding its target heading is reported."""
        link = f"[Node engine version and Python version{_SEPARATOR}{self.SUBSECTION}]"
        document = f"See {link}(../README.md#what-versions-are-updated).\n"
        expected = [f"the link {link} should read [{self.SECTION}{_SEPARATOR}{self.SUBSECTION}]"]
        self.assertEqual(_link_text_problems(document, self.README), expected)

    @kills.delete(_link_text_problem, '_SEPARATOR not in link["text"] or ')
    def test_link_in_plain_words_passes_where_its_anchor_exists(self):
        """Test that a link in plain words is held to its anchor alone, rather than to the headings' text."""
        document = "See [the versions](../README.md#what-versions-are-updated).\n"
        self.assertEqual(_link_text_problems(document, self.README), [])

    @kills.replace(_link_text_problem, "is None:", "is False:", case="naming a section and a subsection")
    @kills.prepend(
        _link_text_problem,
        '(expected := texts.get(link["anchor"])) is None',
        '_SEPARATOR in link["text"] and ',
        case="in plain words",
    )
    @kills.replace(
        readme_structure_check, r"(?P<text>(?:[^\[\]]|\[[^\]]*\])+)", r"(?P<text>[^\]]+)", case="holding brackets"
    )
    def test_link_to_an_anchor_no_heading_provides_is_reported(self):
        """Test that a link to an anchor no heading of the README provides is reported, whatever its text names."""
        texts = {
            "naming a section and a subsection": f"{self.SECTION}{_SEPARATOR}{self.SUBSECTION}",
            "in plain words": "the versions",
            "holding brackets": "`ignore[update]`",
        }
        for case, text in texts.items():
            with self.subTest(case):
                document = f"See [{text}](../README.md#no-such-heading).\n"
                expected = ["no heading in the README provides the anchor '#no-such-heading'"]
                self.assertEqual(_link_text_problems(document, self.README), expected)


class MainTest(unittest.TestCase):
    """Unit tests for the command line entry point."""

    def test_sound_document_passes_silently(self):
        """Test that a document without problems is not reported and exits zero."""
        self.assertEqual(self.run_main({"docs/README.md.in": _details_chapter()}), (0, ""))

    def run_main(self, documents: dict[str, str]) -> tuple[int, str]:
        """Return the exit code and the output of checking the documents, read from the paths on the command line."""
        stdout = io.StringIO()
        with (
            FakeFiles({Path(path): text for path, text in documents.items()}).patched(),
            patch.object(sys, "argv", ["readme_structure_check.py", *documents]),
            redirect_stdout(stdout),
        ):
            return main(), stdout.getvalue()

    def test_problem_is_reported_with_the_path_it_was_found_in(self):
        """Test that a problem is reported with the path of the document it was found in, and exits non-zero."""
        expected = "docs/README.md.in: Python dependencies is missing the subsection 'Markers'\n"
        self.assertEqual(self.run_main({"docs/README.md.in": _chapter_without_markers()}), (1, expected))

    @kills.delete(readme_structure_check._document_problems, " + _run_on_problems(document)")
    def test_a_later_document_is_checked_for_lines_running_into_the_next(self):
        """Test that each document after the first is checked for a paragraph line directly above another."""
        documents = {"docs/README.md.in": _details_chapter(), "docs/log-messages.md.in": "One.\nTwo.\n"}
        self.assertEqual(self.run_main(documents), (1, "docs/log-messages.md.in: line 1 runs into the line below it\n"))

    @kills.delete(readme_structure_check._document_problems, "_link_text_problems(document, readme) + ")
    def test_links_of_a_later_document_are_checked_against_the_first(self):
        """Test that the links of each document after the first are checked against the first, under their path."""
        link = f"[Docker images{_SEPARATOR}What files are updated?]"
        documents = {
            "docs/README.md.in": _details_chapter(),
            "docs/log-messages.md.in": f"See {link}(../README.md#what-files-are-updated).\n",
        }
        expected = (
            f"docs/log-messages.md.in: the link {link} should read [Python dependencies{_SEPARATOR}What files are "
            "updated?]\n"
        )
        self.assertEqual(self.run_main(documents), (1, expected))
