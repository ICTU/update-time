"""Unit tests for the check of the documentation's structure."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Final
from unittest.mock import patch

from mutation_time.mutation import kills
from tools import docs_structure_check
from tools.docs_structure_check import (
    _SECTIONS,
    _SEPARATOR,
    _name,
    _page_problems,
    _pages,
    _row_link_problems,
    _run_on_problems,
    _table_problems,
    _tables,
    main,
)

from update_time.domain.dependency_type import DEPENDENCY_TYPES

from shared.tests.file_mocks import FakeFiles

# The dependency types the documentation has to answer for, derived here rather than read off the check, so a fixture
# would still name them all if the check built its own list wrongly.
_TYPE_NAMES: Final[tuple[str, ...]] = tuple(dependency_type.name for dependency_type in DEPENDENCY_TYPES)


class MainTest(unittest.TestCase):
    """Unit tests for checking a folder of pages from the command line."""

    @kills.replace(main, "if not any(_documents(title, name) for title in titles.values())", "if not titles")
    def test_a_type_without_a_page_is_reported(self):
        """Test that a dependency type that no page's title names is reported, naming the type."""
        *documented, left_out = _TYPE_NAMES
        pages = {f"{name}.md": _type_page(name) for name in documented}
        self.assertEqual(self.run_main(pages), (1, f"docs: no page documents '{left_out}'\n"))

    def run_main(self, pages: dict[str, str], readme: str = "") -> tuple[int, str]:
        """Return the exit code and the output of checking a `docs` folder that holds the pages, and the README."""
        docs = Path("docs")
        files = {docs / name: text for name, text in pages.items()} | {Path("README.md"): readme}
        stdout = io.StringIO()
        with (
            FakeFiles(files).patched(),
            patch.object(sys, "argv", ["docs_structure_check.py", str(docs), "README.md"]),
            redirect_stdout(stdout),
        ):
            return main(), stdout.getvalue()

    def test_a_page_of_a_type_without_one_of_the_sections_is_reported(self):
        """Test that the page of a dependency type that lacks a section is reported, naming the page and the section."""
        pages = _type_pages() | {"Docker images.md": _type_page("Docker images", _SECTIONS[:-1])}
        expected = "docs/Docker images.md: Docker images is missing the section 'Markers'\n"
        self.assertEqual(self.run_main(pages), (1, expected))

    @kills.delete(_pages, " if page not in generated")
    def test_a_page_with_a_template_is_read_from_the_template(self):
        """Test that the page generated from a template is left out, since it can be older than the template."""
        pages = _type_pages() | {
            "Docker images.md": _type_page("Docker images", _SECTIONS[:-1]),
            "Docker images.md.in": _type_page("Docker images"),
        }
        self.assertEqual(self.run_main(pages), (0, ""))

    @kills.delete(main, " + _row_link_problems(page, titles)")
    @kills.delete(_name, '.removesuffix(".in")')
    def test_a_table_row_linking_to_the_page_of_another_type_is_reported(self):
        """Test that a row is reported when the page it links to doesn't name its type, and the other rows pass."""
        pages = _type_pages() | {
            "updating.md": _linked_files_table("{page}.md").replace("(Docker images.md)", "(Maven dependencies.md)"),
            "Maven dependencies.md.in": _type_page("Maven dependencies"),
        }
        problem = "the 'Files' table's row 'Docker images' links to 'Maven dependencies', which doesn't name it"
        self.assertEqual(self.run_main(pages), (1, f"docs/updating.md: {problem}\n"))

    @kills.replace(main, "_ONLINE_PAGE.sub(_PAGE_TARGET, readme_text)", "readme_text")
    @kills.delete(main, " + _differing_row_problems(readme_page, docs_pages.values())")
    def test_a_table_row_of_the_readme_that_differs_from_the_documentation_is_reported(self):
        """Test that a row of the README has to be the documentation's, save that it links to the page online."""
        pages = _type_pages() | {"updating.md": _linked_files_table("{page}.md")}
        readme = _linked_files_table("https://update-time.readthedocs.io/en/latest/{page}.html")
        report = self.run_main(pages, readme.replace("Dockerfiles", "Dockerfiles and more"))
        problem = "the 'Files' table's row 'Docker images' differs from the documentation"
        self.assertEqual(report, (1, f"README.md: {problem}\n"))

    @kills.delete(main, "missing + ", case="page")
    @kills.delete(docs_structure_check, r"\g<anchor>", case="heading")
    @kills.replace(main, "_ONLINE_LINK.finditer", "_ONLINE_PAGE.finditer", case="page without its extension")
    def test_a_link_of_the_readme_to_a_missing_page_or_heading_is_reported(self):
        """Test that a link of the README has to point at a page, or a heading, that the documentation has."""
        site = "https://update-time.readthedocs.io/en/latest/"
        sound = (
            f"![The log]({site}_static/log-output.svg)\n\n"
            f"See [the site]({site}), [images]({site}Docker images.html), and [pins]({site}Docker images.html#pinning)."
        )
        for case, missing in {
            "page": "Podman.html",
            "heading": "Docker images.html#pins",
            "page without its extension": "Docker images",
        }.items():
            with self.subTest(case):
                readme = f"{sound}\n\nSee [more]({site}{missing}).\n"
                expected = f"README.md: the documentation does not have {site}{missing}\n"
                self.assertEqual(self.run_main(_type_pages(), readme), (1, expected))

    @kills.delete(main, " + _link_text_problems(page, link_texts)")
    def test_a_link_naming_another_heading_than_its_target_is_reported(self):
        """Test that a link's text has to name the page and the heading it links to, unless it is in plain words."""
        pinning, cooldown = (f"Docker images{_SEPARATOR}{heading}" for heading in ("Pinning", "Cooldown"))
        links = (f"[{text}](Docker images.md#pinning)" for text in (pinning, "the pins", cooldown))
        pages = _type_pages() | {"log-messages.md.in": f"See {', '.join(links)}.\n"}
        problem = f"the link [{cooldown}] should read [{pinning}]"
        self.assertEqual(self.run_main(pages), (1, f"docs/log-messages.md.in: {problem}\n"))


def _type_page(title: str, page_sections: tuple[str, ...] = _SECTIONS) -> str:
    """Return a page with the title and the sections."""
    return f"# {title}\n{''.join(f'\n## {section}\n' for section in page_sections)}"


def _type_pages() -> dict[str, str]:
    """Return a sound page for each dependency type, by its file name."""
    return {f"{name}.md": _type_page(name) for name in _TYPE_NAMES}


def _linked_files_table(link: str) -> str:
    """Return the Files table, each row linking to the page of its type."""
    table = _files_table({})
    for name in _TYPE_NAMES:
        table = table.replace(f"| {name} |", f"| [{name}]({link.format(page=name)}) |")
    return table


def _files_table(cells: dict[str, str]) -> str:
    """Return the Files table, each type's cell naming the files it declares, save the cells given here."""
    answers = {
        dependency_type.name: ", ".join(file_type.name for file_type in dependency_type.file_types)
        for dependency_type in DEPENDENCY_TYPES
    }
    rows = "\n".join(f"| {name} | {answer} |" for name, answer in (answers | cells).items())
    return f"| Dependency type | Files |\n| --- | --- |\n{rows}\n"


class PageProblemsTest(unittest.TestCase):
    """Unit tests for the problems reported for a page."""

    def test_a_page_without_a_dependency_type_can_have_any_sections(self):
        """Test that only a page whose title names a dependency type is held to the sections of the types."""
        self.assertEqual(_page_problems(_type_page("Usage", ("Workflow",))), [])

    @kills.delete(_page_problems, "        + _files_problems(markdown)\n")
    def test_file_a_types_cell_leaves_out_is_reported(self):
        """Test that a file type a dependency type declares that its Files cell doesn't name is reported."""
        left_out = list(DEPENDENCY_TYPES)[-1].file_types[0].name
        expected = [f"the 'Files' table's row '{_TYPE_NAMES[-1]}' doesn't name '{left_out}'"]
        self.assertEqual(_page_problems(_files_table({_TYPE_NAMES[-1]: "a file"})), expected)

    def test_files_table_leaving_out_a_declared_file_type_is_reported(self):
        """Test that a table of files leaving out one of the file types its page's type declares is reported."""
        *listed, left_out = DEPENDENCY_TYPES.docker_images.file_types
        rows = "\n".join(f"| {file_type.name} | a glob |" for file_type in listed)
        markdown = f"{_type_page('Docker images')}\n| Files | Globs |\n| :- | :- |\n{rows}\n"
        expected = [f"the files table in 'Docker images' is missing the row '{left_out.name}'"]
        self.assertEqual(_page_problems(markdown), expected)

    def test_unexpected_section_is_reported(self):
        """Test that the page of a type with a section the other types don't have is reported, naming the section."""
        markdown = _type_page("Python dependencies", (*_SECTIONS, "Notes"))
        self.assertEqual(_page_problems(markdown), ["Python dependencies has an unexpected section 'Notes'"])

    def test_sections_out_of_order_are_reported(self):
        """Test that the page of a type carrying the expected sections in another order is reported."""
        swapped = (*_SECTIONS[:3], _SECTIONS[4], _SECTIONS[3], *_SECTIONS[5:])
        expected = ["Python dependencies has the section 'Cooldown' where 'Pinning' was expected"]
        self.assertEqual(_page_problems(_type_page("Python dependencies", swapped)), expected)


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
    """Unit tests for the pages the table rows link to."""

    def test_rows_linking_to_a_page_two_types_share_pass(self):
        """Test that the rows of two dependency types pass when they link to one page whose title names both."""
        page = "github-actions-and-pre-commit-hooks.md"
        rows = f"| [GitHub Actions]({page}) | a workflow |\n| [Pre-commit hooks]({page}) | a config |\n"
        markdown = f"| Dependency type | Files |\n| :- | :- |\n{rows}"
        self.assertEqual(_row_link_problems(markdown, {page: "GitHub Actions and pre-commit hooks"}), [])


class RunOnTest(unittest.TestCase):
    """Unit tests for the lines directly above a paragraph or a heading, where a blank line belongs."""

    def test_two_paragraph_lines_in_a_row_are_reported(self):
        """Test that a paragraph line directly above another is reported, naming the line."""
        markdown = "# Title\n\nOne paragraph.\nAnother paragraph.\n"
        self.assertEqual(_run_on_problems(markdown), ["line 3 runs into the line below it"])

    @kills.replace(docs_structure_check, "[|><:-]", "[|><:#-]")
    def test_a_paragraph_line_directly_above_a_heading_is_reported(self):
        """Test that a paragraph line directly above a heading is reported, as the file's layout parts them."""
        markdown = "# Title\n\nA paragraph.\n## Heading\n"
        self.assertEqual(_run_on_problems(markdown), ["line 3 runs into the line below it"])

    def test_a_list_item_directly_above_a_paragraph_line_is_reported(self):
        """Test that a list item directly above a paragraph line is reported, as Markdown continues the item with it."""
        self.assertEqual(_run_on_problems("- An item.\nA paragraph.\n"), ["line 1 runs into the line below it"])

    @kills.replace(docs_structure_check, "[|><:-]", "[|><:]", case="list items")
    @kills.delete(docs_structure_check, r"|\d+\. ", case="numbered list items")
    @kills.replace(docs_structure_check, "[|><:-]", "[|<:-]", case="block quote")
    @kills.replace(docs_structure_check, "[|><:-]", "[|>:-]", case="HTML")
    @kills.replace(docs_structure_check, "[|><:-]", "[|><-]", case="directive")
    @kills.delete(docs_structure_check, r"\s|", case="indented lines")
    def test_lines_markdown_does_not_join_into_a_paragraph_pass(self):
        """Test that lines Markdown keeps apart may sit directly above each other, and below a paragraph line."""
        for case, markdown in {
            "list items": "- One\n- Two",
            "numbered list items": "1. One\n2. Two",
            "block quote": "> [!NOTE]\n> Two",
            "HTML": "<details>\n<summary>Two</summary>",
            "directive": "::::{grid} 2\n:gutter: 3",
            "indented lines": "  One\n  Two",
        }.items():
            with self.subTest(case):
                self.assertEqual(_run_on_problems(f"A paragraph:\n{markdown}\n"), [])

    def test_lines_in_a_code_block_pass(self):
        """Test that the lines of a fenced code block may sit directly above each other, as code does."""
        self.assertEqual(_run_on_problems("A paragraph:\n```text\nOne\nTwo\n```\n"), [])

    @kills.delete(_page_problems, "        + _run_on_problems(markdown)\n")
    def test_the_problems_of_a_page_include_a_line_running_into_the_next(self):
        """Test that a page's problems include a paragraph line directly above another."""
        self.assertEqual(_page_problems("One.\nTwo.\n"), ["line 1 runs into the line below it"])
