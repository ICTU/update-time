"""Unit tests for generating the pages of the documentation."""

import re
import sys
import unittest
from typing import Final
from unittest.mock import Mock, patch

from mutation_time.mutation import kills
from tools.generate_log_svg import _LogOutput
from tools.generate_pages import (
    _DOCS,
    _filled_template,
    _help_output,
    _minimum_versions_table,
    _placeholder_values,
    write_pages,
)
from tools.log_index import _TEMPLATE, generate_log_index
from tools.log_samples import _LogSamples, sample_log_lines

from update_time.io.log import (
    Logger,
    _LogMessage,  # simplint: ignore[private-import-path] # annotates with it
)

from shared.tests.file_mocks import FakeFiles
from tests.environment import patch_environ

_PLACEHOLDER: Final[re.Pattern[str]] = re.compile(r"@@\w+@@")

# The arguments of a log message's format string, such as `%(location)s`, a run of adjacent ones taken as one. With a
# gap per argument of such a run, a failing search tries every split of each line among the gaps.
_MESSAGE_ARGUMENTS: Final[re.Pattern[str]] = re.compile(r"(?:%\(\w+\)[sd])+")


class PlaceholderTest(unittest.TestCase):
    """Unit tests that the templates leave their placeholders, and the log lines they quote, to the generator."""

    def test_placeholders_and_values_agree(self):
        """Test that every placeholder in a page's template has a value, and a template names every value."""
        in_templates = set(_PLACEHOLDER.findall(_page_templates()))
        self.assertEqual(in_templates, set(_placeholder_values("", sample_log_lines().blocks)))

    def test_the_templates_quote_no_log_message_themselves(self):
        """Test that each log message the pages and the index quote comes from a sample, not from a template's text."""
        samples = sample_log_lines()
        templates = _page_templates()
        pages = _filled_template(templates, samples.blocks)
        index = generate_log_index(samples.by_name)
        for name, generated, template in (
            ("pages", pages, templates),
            ("index", index, _TEMPLATE.read_text()),
        ):
            with self.subTest(template=name):
                # The generated text quotes the samples, so the search does find a message where one is quoted.
                self.assertNotEqual(_quoted_log_messages(generated), [])
                self.assertEqual(_quoted_log_messages(template), [])


def _page_templates() -> str:
    """Return the text of the templates that `_placeholder_values` fills in."""
    return "\n".join(template.read_text() for template in _DOCS.glob("*.md.in") if template != _TEMPLATE)


def _quoted_log_messages(text: str) -> list[str]:
    """Return the name of each log message the text quotes, whatever values fill in its arguments."""
    return [message.name for message in Logger.messages() if _message_pattern(message).search(text)]


def _message_pattern(message: _LogMessage) -> re.Pattern[str]:
    """Return a pattern matching the message on a single line, with any text in place of each argument."""
    literal_parts = _MESSAGE_ARGUMENTS.split(message.format)
    pattern = "[^\n]+?".join(re.escape(part) for part in literal_parts)
    # A match needs only one character in place of an argument that opens the message. A run there makes the search
    # retry that run at every position of the text.
    return re.compile(pattern.replace("[^\n]+?", "[^\n]", 1) if not literal_parts[0] else pattern)


@patch("tools.generate_pages.generate_log_index", Mock(return_value="the index"))
@patch("tools.generate_pages._help_output", Mock(return_value="the help"))
@patch("tools.generate_pages.generate", Mock(return_value=_LogOutput(svg="<svg/>", text="the sample output")))
@patch(
    "tools.generate_pages.sample_log_lines",
    Mock(return_value=_LogSamples(blocks={"@@A_WARNING@@": "the warning"}, by_name={})),
)
class WritePagesTest(unittest.TestCase):
    """Unit tests for writing the screenshot, and the pages that have a template."""

    @kills.delete(write_pages, "_SCREENSHOT.write_text(log_output.svg)")
    @kills.delete(write_pages, "generate_log_index(samples.by_name) if is_log_index else ")
    def test_each_template_of_a_page_is_filled_and_written_as_the_page_of_its_name(self):
        """Test that each template becomes a page, beside the screenshot, and the templates stay."""
        templates = {
            _DOCS / "log-messages.md.in": "@@new-version@@\n",
            _DOCS / "usage.md.in": "Usage\n@@HELP_OUTPUT@@\nOutput\n@@LOG_OUTPUT@@\n",
            _DOCS / "warnings.md.in": "Warning\n@@A_WARNING@@\n",
        }
        files = FakeFiles(templates)
        with files.patched():
            write_pages()
        pages = {
            _DOCS / "log-messages.md": "the index",
            _DOCS / "usage.md": "Usage\nthe help\nOutput\nthe sample output\n",
            _DOCS / "warnings.md": "Warning\nthe warning\n",
        }
        self.assertEqual(dict(files), templates | pages | {_DOCS / "_static" / "log-output.svg": "<svg/>"})


class MinimumVersionsTableTest(unittest.TestCase):
    """Unit tests for the table of the minimum versions."""

    @kills.replace(_minimum_versions_table, "| {minimum.feature} |", "|  |")
    def test_minimum_versions_are_listed_per_package_manager(self):
        """Test that the table gives a package manager a row, naming the feature that sets its minimum version."""
        rows = _minimum_versions_table().splitlines()
        header = ["| Package manager | Minimum version | The first version that |", "| :--- | :--- | :--- |"]
        self.assertEqual(rows[:2], header)
        self.assertIn("| `pnpm` | 11.23 | takes a single `minimumReleaseAgeExclude` as an option |", rows)
        self.assertIn("| `uv` | 0.9.17 | reads a relative `exclude-newer`, such as `7 days` |", rows)


@patch_environ({}, clear=False)
class HelpOutputTest(unittest.TestCase):
    """Unit tests for the command-line help the documentation quotes."""

    def test_help_is_wrapped_and_plain(self):
        """Test that the CLI's own help comes back fitting 80 columns, with none of the escape sequences color adds."""
        help_text = _help_output()
        self.assertIn("usage: update-time", help_text)
        self.assertLessEqual(max(len(line) for line in help_text.splitlines()), 80)
        self.assertNotIn("\x1b[", help_text)

    def test_arguments_are_restored(self):
        """Test that the arguments the process was started with survive being swapped for `-h`."""
        started_with = list(sys.argv)
        _help_output()
        self.assertEqual(sys.argv, started_with)
