"""Unit tests for generating the index of the log messages."""

import unittest
from typing import Final

from mutation_time.mutation import kills
from tools.log_index import _entry, _log_index, _stop_unless_complete, generate_log_index
from tools.log_samples import sample_log_lines

from update_time.io.log import Logger

_SAMPLE: Final[str] = "INFO New version available for humanize in docs/requirements.txt:12: 4.15.0 (new-version)"


class LogIndexTest(unittest.TestCase):
    """Unit tests for filling in the template of the index."""

    @kills.replace(_entry, '\\n\\n```console\\n{sample}\\n```"', '\\n\\n{sample}"')
    def test_a_placeholder_becomes_the_heading_and_the_sample_of_its_message(self):
        """Test that a message's placeholder becomes a heading naming the message, and a console block of its sample."""
        expected = f"### new-version\n\n```console\n{_SAMPLE}\n```\n\nUpdate-time found a newer version.\n"
        template = "@@new-version@@\n\nUpdate-time found a newer version.\n"
        self.assertEqual(_log_index(template, {"new-version": _SAMPLE}, ["new-version"]), expected)

    def test_the_index_has_an_entry_for_every_log_message(self):
        """Test that the index gives each log message a heading naming the message."""
        index = generate_log_index(sample_log_lines().by_name)
        headings = {line.removeprefix("### ") for line in index.splitlines() if line.startswith("### ")}
        names = [message.name for message in Logger.messages()]
        self.assertIn("command-run", names)
        self.assertEqual([name for name in names if name not in headings], [])

    @kills.replace(_stop_unless_complete, "names - placed.keys(),", "set() - placed.keys(),")
    def test_a_message_without_a_placeholder_stops_the_generator(self):
        """Test that the generator stops, naming each log message the template has no placeholder for."""
        reason = "docs/log-messages.md.in has no placeholder for these log messages: pinned-to-hash, pinned-to-version"
        self.assert_stops("@@new-version@@\n", ["new-version", "pinned-to-hash", "pinned-to-version"], reason)

    def assert_stops(self, template: str, names: list[str], reason: str) -> None:
        """Assert that generating the index from the template, with a sample of `new-version` alone, stops."""
        with self.assertRaises(ValueError) as raised:
            _log_index(template, {"new-version": _SAMPLE}, names)
        self.assertEqual(str(raised.exception), reason)

    @kills.replace(_stop_unless_complete, "count > 1", "count > 99")
    def test_a_placeholder_appearing_twice_stops_the_generator(self):
        """Test that the generator stops, naming each message the template has more than one placeholder for."""
        reason = "docs/log-messages.md.in has more than one placeholder for these log messages: new-version"
        self.assert_stops("@@new-version@@\n@@new-version@@\n", ["new-version"], reason)

    def test_a_placeholder_naming_no_message_stops_the_generator(self):
        """Test that the generator stops, naming each placeholder of the template that does not name a log message."""
        reason = "docs/log-messages.md.in has placeholders that do not name a log message: newer-version, pinned-to-tag"
        self.assert_stops("@@new-version@@\n@@pinned-to-tag@@\n@@newer-version@@\n", ["new-version"], reason)

    def test_a_message_without_a_sample_stops_the_generator(self):
        """Test that the generator stops, naming each log message that has no sample."""
        reason = "tools/log_samples.py does not log a sample of these log messages: pinned-to-hash, pinned-to-version"
        names = ["new-version", "pinned-to-version", "pinned-to-hash"]
        self.assert_stops("@@new-version@@\n@@pinned-to-version@@\n@@pinned-to-hash@@\n", names, reason)
