"""Unit tests for the mutation probe."""

import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from typing import Final
from unittest.mock import Mock, call, patch

from tools.mutate import _ENVIRONMENT, _NOT_RUN, _SEPARATOR, _snippets, _verdict, main

from mutation_time.mutation import CHECKS_OFF, kills

from tests.file_mocks import mock_path

_ORIGINAL: Final[str] = "before\nold\nafter\n"
_INPUT: Final[str] = f"old\n{_SEPARATOR}\nnew\n"


class SnippetsTest(unittest.TestCase):
    """Unit tests for splitting the input into the snippet to replace and its replacement."""

    def test_split_on_the_separator(self):
        """Test that the text before the separator is the snippet and the text after it the replacement."""
        self.assertEqual(_snippets(f"one\ntwo\n{_SEPARATOR}\nthree\n"), ("one\ntwo", "three"))


class MainTest(unittest.TestCase):
    """Unit tests for running a command against a mutated file."""

    def test_the_file_is_mutated_and_restored(self):
        """Test that the snippet is replaced, inside a function too, the command run, and the file put back."""
        for case, original, mutated in (
            ("at module level", _ORIGINAL, "before\nnew\nafter\n"),
            ("inside a function", "def one():\n    old\n", "def one():\n    new\n"),
        ):
            with self.subTest(case=case):
                path = mock_path(original)
                self.probe(path)
                self.assertEqual(path.write_text.call_args_list, [call(mutated), call(original)])
                self.run_command.assert_called_once_with(
                    ["just", "test"], check=False, capture_output=True, text=True, env=_ENVIRONMENT
                )

    def probe(
        self,
        path: Mock,
        returncode: int = 1,
        text: str = _INPUT,
        argv: list[str] | None = None,
        outputs: tuple[str, ...] = ("",),
    ) -> int:
        """Run the probe over the path with the given command result and outputs, and return its exit code."""
        mutated = Mock(returncode=returncode, stdout=outputs[0], stderr="")
        run = Mock(side_effect=[mutated, *[Mock(returncode=0, stdout=output, stderr="") for output in outputs[1:]]])
        self.reported = io.StringIO()
        self.path_class = Mock(return_value=path)
        with (
            patch.object(sys, "argv", argv or ["mutate.py", "file.py"]),
            patch("sys.stdin", io.StringIO(text)),
            patch("tools.mutate.Path", self.path_class),
            patch("tools.mutate.subprocess.run", run),
            redirect_stdout(self.reported),
            redirect_stderr(io.StringIO()),
        ):
            self.run_command = run
            return main()

    def test_the_kills_checks_are_skipped(self):
        """Test that the command runs with the mutation checks off, so its kill list names the tests that failed."""
        self.probe(mock_path(_ORIGINAL))
        self.assertEqual(self.run_command.call_args.kwargs.get("env", {}).get(CHECKS_OFF), "1")

    @kills.replace(
        main,
        "file_name, _, anchor = sys.argv[1].partition(_ANCHOR)",
        'file_name, anchor = sys.argv[1], ""',
        "the whole argument is read as a file name, so the probe looks for the snippet in the whole file",
    )
    def test_an_anchor_named_after_the_file(self):
        """Test that a snippet the file holds twice is replaced inside the definition the anchor names."""
        # A file whose two functions end on the same line, so the file holds the snippet twice and each function once.
        anchored = "def one():\n    return 0\n\n\ndef two():\n    return 0\n"
        path = mock_path(anchored)
        text = f"return 0\n{_SEPARATOR}\nreturn 1\n"
        self.assertEqual(self.probe(path, argv=["mutate.py", "file.py:two"], text=text), 0)
        self.path_class.assert_called_once_with("file.py")
        mutated = "def one():\n    return 0\n\n\ndef two():\n    return 1\n"
        self.assertEqual(path.write_text.call_args_list, [call(mutated), call(anchored)])

    def test_a_command_of_its_own(self):
        """Test that a command given after the file is run instead of the default."""
        self.probe(mock_path(_ORIGINAL), argv=["mutate.py", "file.py", "just", "check"])
        self.run_command.assert_called_once_with(
            ["just", "check"], check=False, capture_output=True, text=True, env=_ENVIRONMENT
        )

    def test_the_tests_that_killed_the_mutation_are_named(self):
        """Test that each failing test is named, a `subTest` case with its parameters."""
        reported_lines = [
            "FAIL: test_scope (tests.io.test_log.LoggerTests.test_scope) (raw='ignore[update] ignore[yanked]')",
            "a traceback the probe passes over",
            "FAIL: test_scope (tests.io.test_log.LoggerTests.test_scope) (raw='ignore[yanked]')",
            "ERROR: test_other (tests.io.test_log.LoggerTests.test_other)",
            "Ran 3 tests in 0.1s",
        ]
        output = f"{'\n'.join(reported_lines)}\n"
        self.probe(mock_path(_ORIGINAL), outputs=(output, output))
        reported = self.reported.getvalue()
        self.assertIn("killed by test_scope (tests.io.test_log.LoggerTests.test_scope) (raw='ignore[update] ", reported)
        self.assertIn(
            "killed by test_scope (tests.io.test_log.LoggerTests.test_scope) (raw='ignore[yanked]')", reported
        )
        self.assertIn("killed by test_other (tests.io.test_log.LoggerTests.test_other)", reported)

    def test_a_command_that_errored_without_reporting_a_test_count(self):
        """Test that a run reporting errors but no test count is hedged about, there being nothing to compare."""
        self.assertEqual(self.probe(mock_path(_ORIGINAL), outputs=("FAILED (errors=16)\n", "")), 3)
        self.assertIn("The run reported 16 errors", self.reported.getvalue())

    def test_a_stub_that_kept_tests_from_running(self):
        """Test that a run reporting errors and fewer tests than the restored file runs is reported as broken."""
        outputs = ("Ran 260 tests\nFAILED (errors=38)\n", "test PASS (935 tests)\n")
        self.assertEqual(self.probe(mock_path(_ORIGINAL), outputs=outputs), 3)
        self.assertIn("The command runs again on the restored file", self.reported.getvalue())
        self.assertIn("675 of 935 tests never ran", self.reported.getvalue())

    def test_a_stub_that_left_every_test_running(self):
        """Test that a run reporting errors is a kill when it reached every test the restored file runs."""
        cases = {
            "the total alone": "Ran 935 tests\nFAILED (errors=1)\n",
            "a shard's report before the total": (
                "Ran 91 tests in 0.2s\n\nFAILED (errors=1)\nRan 935 tests\n\nFAILED (errors=1)\n"
            ),
        }
        for case, output in cases.items():
            with self.subTest(case):
                self.assertEqual(self.probe(mock_path(_ORIGINAL), outputs=(output, "Ran 935 tests\n")), 0)
                self.assertNotIn("never ran", self.reported.getvalue())

    def test_a_command_that_only_failed(self):
        """Test that a run reporting failures alone is left to speak for itself, and is killed."""
        self.assertEqual(self.probe(mock_path(_ORIGINAL), outputs=("FAILED (failures=1)\n",)), 0)
        self.assertNotIn("errors", self.reported.getvalue())

    @kills.force_false(
        _verdict,
        "result.returncode != _TESTS_FAILED",
        "the probe reports a gate failure as a kill, crediting a guard that never fired",
    )
    def test_a_run_that_only_the_coverage_gate_failed(self):
        """Test that a gate failing beyond the tests is reported as unguarded rather than as a kill."""
        self.assertEqual(self.probe(mock_path(_ORIGINAL), returncode=2), 4)
        self.assertIn("exited 2 rather than 1: a gate failed, not a test", self.reported.getvalue())
        self.assertNotIn("The mutation was killed", self.reported.getvalue())

    def test_a_run_that_failed_a_test_and_the_coverage_gate(self):
        """Test that a run reporting a failing test is a kill, whatever the coverage gate reported alongside it."""
        outputs = ("Ran 997 tests\nFAILED (failures=1)\nCoverage failure: total of 99 is less than fail-under=100\n",)
        self.assertEqual(self.probe(mock_path(_ORIGINAL), outputs=outputs), 0)
        self.assertIn("The mutation was killed", self.reported.getvalue())

    @kills.replace(
        main,
        "status = _verdict(result, command)\n    sys.stdout.flush()\n    sys.stdout.write(result.stdout)",
        "sys.stdout.write(result.stdout)\n    status = _verdict(result, command)\n    sys.stdout.flush()",
        "the report opens with the run's output, so its verdict sits at the end of a long report",
    )
    def test_the_commands_output_is_written_through_after_the_verdict(self):
        """Test that what the command wrote reaches the reader, after the verdict, so the report opens with it."""
        self.probe(mock_path(_ORIGINAL), outputs=("Ran 928 tests\nFAIL: test_one (tests.test_a.ATest.test_one)\n",))
        reported = self.reported.getvalue()
        self.assertLess(reported.index("killed by test_one"), reported.index("Ran 928 tests"))

    @kills.delete_statement(
        main, "sys.stdout.flush()", "a report written to a file opens with the run's errors, and ends with the verdict"
    )
    def test_the_verdict_is_flushed_before_the_commands_errors_are_written(self):
        """Test that the verdict reaches a file before the run's stderr, which unlike stdout is not buffered."""
        streams = Mock()
        run = Mock(return_value=Mock(returncode=1, stdout="", stderr="test-coverage FAIL\n"))
        with (
            patch.object(sys, "argv", ["mutate.py", "file.py"]),
            patch("sys.stdin", io.StringIO(_INPUT)),
            patch("tools.mutate.Path", Mock(return_value=mock_path(_ORIGINAL))),
            patch("tools.mutate.subprocess.run", run),
            patch("sys.stdout", streams.stdout),
            patch("sys.stderr", streams.stderr),
        ):
            main()
        calls = streams.mock_calls
        self.assertIn(call.stdout.flush(), calls)
        self.assertLess(calls.index(call.stdout.flush()), calls.index(call.stderr.write("test-coverage FAIL\n")))

    def test_a_passing_command_means_the_mutation_survived(self):
        """Test that a command that passes means nothing guards the mutated code."""
        self.assertEqual(self.probe(mock_path(_ORIGINAL), returncode=0), 1)

    @kills.replace(
        main,
        "except (OSError, StaleError) as reason:",
        "except StaleError as reason:",
        "the run ends with a traceback where the probe cannot read the file, which its scale reads as survival",
        raises="FileNotFoundError: [Errno 2] No such file or directory",
    )
    def test_a_file_that_cannot_be_read(self):
        """Test that a file the probe cannot read is reported, rather than ending the run with a traceback."""
        unreadable = Mock(read_text=Mock(side_effect=FileNotFoundError(2, "No such file or directory")))
        self.assertEqual(self.probe(unreadable), _NOT_RUN)
        unreadable.write_text.assert_not_called()
        self.run_command.assert_not_called()

    def test_a_probe_that_cannot_run_leaves_the_file_alone_and_runs_no_command(self):
        """Test that a probe that cannot run leaves the file as it is and does not run the command."""
        for case, (contents, text, argv) in {
            "a snippet that is not there": ("nothing to replace\n", _INPUT, None),
            "a snippet that occurs twice": ("old\nold\n", _INPUT, None),
            "input without a separator": (_ORIGINAL, "old\n", None),
            "no file named": (_ORIGINAL, _INPUT, ["mutate.py"]),
        }.items():
            with self.subTest(case=case):
                path = mock_path(contents)
                self.assertEqual(self.probe(path, text=text, argv=argv), _NOT_RUN)
                path.write_text.assert_not_called()
                self.run_command.assert_not_called()

    def test_the_file_is_restored_when_the_command_raises(self):
        """Test that a command that cannot be run leaves the file as it was, so a probe never changes the tree."""
        path = mock_path(_ORIGINAL)
        run = Mock(side_effect=OSError("no such command"))
        with (
            patch.object(sys, "argv", ["mutate.py", "file.py"]),
            patch("sys.stdin", io.StringIO(_INPUT)),
            patch("tools.mutate.Path", Mock(return_value=path)),
            patch("tools.mutate.subprocess.run", run),
            self.assertRaises(OSError),
        ):
            main()
        self.assertEqual(path.write_text.call_args_list[-1], call(_ORIGINAL))
