"""Unit tests for the arguments the command line takes."""

import unittest

from mutation_time.mutation import kills

from refactor_time.__main__ import _arguments

from .fake_repository import run


class ArgumentsTest(unittest.TestCase):
    """Unit tests for a command line that is not complete, or holds too much."""

    @kills.force_false(_arguments, "True", raises="AttributeError: 'Namespace' object has no attribute 'old'")
    def test_a_missing_subcommand(self):
        """Test that a command line without a subcommand stops the run, showing the usage."""
        self.assert_refused("the following arguments are required: COMMAND")

    def assert_refused(self, reason: str, *arguments: str) -> None:
        """Assert that the arguments stop the run with the status for a wrong command line, the usage, and why."""
        command_run = run(*arguments)
        self.assertEqual((command_run.status, command_run.output), (2, ""))
        self.assertIn("usage: ", command_run.errors)
        self.assertIn(reason, command_run.errors)

    def test_a_missing_or_surplus_name(self):
        """Test that a name too few or too many stops the run, showing the usage."""
        for case, (arguments, reason) in {
            "missing": (("rename", "old"), "the following arguments are required: NEW"),
            "surplus": (("usages", "one", "two"), "unrecognized arguments: two"),
        }.items():
            with self.subTest(case):
                self.assert_refused(reason, *arguments)

    @kills.delete(_arguments, "description=USAGES_EXPLANATION,", case="usages")
    @kills.delete(_arguments, "description=RENAME_EXPLANATION,", case="rename")
    @kills.delete(_arguments, "RawDescription", case="rename")
    def test_the_help_of_each_subcommand(self):
        """Test that the help of a subcommand explains what it does, in paragraphs."""
        for subcommand, paragraph in {
            "usages": "\n\nNAME can also be a parameter, with at least the name of its function in front,",
            "rename": "\n\nA parameter is renamed in its function and in the calls that pass it by keyword.",
        }.items():
            with self.subTest(subcommand):
                command_run = run(subcommand, "--help")
                self.assertEqual((command_run.status, command_run.errors), (0, ""))
                self.assertIn(paragraph, command_run.output)
