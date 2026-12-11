"""Unit tests for running processes."""

import logging
import os
import signal
import subprocess  # nosec
import unittest
from functools import partial
from logging import DEBUG
from pathlib import Path
from typing import Final, override
from unittest.mock import Mock, call, patch

from mutation_time.mutation import kills
from update_time.io.log import Logger
from update_time.io.process import (
    Processes,
    _report_unrunnable,
    _tool_version,
    result_or_failure,
    run,
    run_reporting_on_stdout,
    tool_version,
)
from update_time.primitives.command import Command
from update_time.primitives.location import Location

from tests.environment import patch_environ
from tests.update_time.base_test_cases import LoggingTestCase

# The tests run a tool in this directory.
_PROJECT: Final[Path] = Path("/project")


@patch("subprocess.run")
class RunTests(LoggingTestCase):
    """Unit tests for the run function and its Result."""

    def test_the_result_of_a_clean_exit_holds_what_the_command_wrote(self, mock_run: Mock):
        """Test that a clean exit is ok, and that its result holds the command's stdout and stderr."""
        for case, (stdout, stderr, attribute, expected) in {
            "the stdout": ("output", "", "stdout", "output"),
            "the stderr without its trailing newline": ("", "boom\n", "stderr", "boom"),
            "an ok result without output": ("", "", "ok", True),
        }.items():
            with self.subTest(case=case):
                mock_run.return_value = Mock(stdout=stdout, stderr=stderr)
                self.assertEqual(getattr(run(Command("tool", "list")), attribute), expected)

    def test_command_and_cwd_are_passed(self, mock_run: Mock):
        """Test that the command and working directory are passed to the subprocess."""
        mock_run.return_value = Mock(stdout="", stderr="")
        run(Command("tool", "list"), cwd=Path("/dir"))
        self.assertEqual(mock_run.call_args.args, (Command("tool", "list"),))
        self.assertEqual(Path("/dir"), mock_run.call_args.kwargs["cwd"])

    def test_cwd_defaults_to_none(self, mock_run: Mock):
        """Test that no working directory is forwarded (cwd=None) when the caller doesn't specify one."""
        mock_run.return_value = Mock(stdout="", stderr="")
        run(Command("tool", "list"))
        self.assertIsNone(mock_run.call_args.kwargs["cwd"])

    def test_environment_variables_are_passed_on_top_of_the_inherited_ones(self, mock_run: Mock):
        """Test that the variables given are added to the inherited environment, and that none given inherits it."""
        mock_run.return_value = Mock(stdout="", stderr="")
        with patch_environ({"HOME": "/home", "YARN_NPM_MINIMAL_AGE_GATE": "60"}, clear=True):
            run(Command("yarn", "up"), environment={"YARN_NPM_MINIMAL_AGE_GATE": "10080"})
            self.assertEqual(mock_run.call_args.kwargs["env"], (os.environ | {"YARN_NPM_MINIMAL_AGE_GATE": "10080"}))
            run(Command("yarn", "up"))
        self.assertIsNone(mock_run.call_args.kwargs["env"])

    def test_non_zero_exit_with_output_is_ok_without_warning(self, mock_run: Mock):
        """Test that a non-zero exit is ok as long as output was produced, and isn't logged even with stderr chatter."""
        error = subprocess.CalledProcessError(returncode=1, cmd="", output='{"pkg": {}}', stderr="[WARN] deprecated\n")
        mock_run.side_effect = error
        result = run(Command("pnpm", "outdated"))
        self.assertEqual(result.stdout, '{"pkg": {}}')
        self.assertTrue(result.ok)
        self.mock_log.assert_not_called()

    def test_failure_without_output_is_not_ok_and_is_logged(self, mock_run: Mock):
        """Test that a command that both failed and produced nothing is not ok, and its stderr is surfaced."""
        mock_run.side_effect = subprocess.CalledProcessError(returncode=1, cmd="", output="", stderr="boom\n")
        result = run(Command("uv", "lock"))
        self.assertEqual(result.stdout, "")
        self.assertFalse(result.ok)
        self.assert_command_stderr_logged(Command("uv", "lock"), "boom")

    def test_whitespace_only_stderr_is_not_logged(self, mock_run: Mock):
        """Test that a failure whose stderr holds only whitespace logs nothing, rather than an empty warning."""
        mock_run.side_effect = subprocess.CalledProcessError(returncode=1, cmd="", output="", stderr="\n")
        run(Command("uv", "lock"))
        self.mock_log.assert_not_called()

    def test_an_executable_that_cannot_be_run_is_logged(self, mock_run: Mock):
        """Test that an executable the system refuses to run is logged, rather than ending the run."""
        refused = PermissionError(13, "Permission denied")
        mock_run.side_effect = refused
        result = run(Command("./mvnw", "--version"))
        self.assertEqual(result.stdout, "")
        self.assertFalse(result.ok)
        self.assert_error_logged(Logger.command_not_run, command=Command("./mvnw", "--version"), reason=str(refused))

    def test_missing_executable_is_logged(self, mock_run: Mock):
        """Test that a missing executable is logged and a failed, empty result returned rather than crashing."""
        mock_run.side_effect = FileNotFoundError(2, "No such file or directory", "npm")
        result = run(Command("npm", "outdated"))
        self.assertEqual(result.stdout, "")
        self.assertFalse(result.ok)
        self.assert_error_logged(Logger.command_not_run, command=Command("npm", "outdated"), reason="is npm installed?")

    @kills.delete(
        _report_unrunnable,
        " and error.filename == command.executable",
        "a missing working directory is reported as a tool that may not be installed",
    )
    def test_a_missing_directory_is_reported_by_the_error_naming_it(self, mock_run: Mock):
        """Test that a missing working directory is reported by the error naming it, not as a missing executable."""
        missing_directory = FileNotFoundError(2, "No such file or directory", str(_PROJECT))
        mock_run.side_effect = missing_directory
        run(Command("npm", "outdated"), cwd=_PROJECT)
        self.assert_error_logged(
            Logger.command_not_run, command=Command("npm", "outdated"), reason=str(missing_directory)
        )


@patch("subprocess.run")
class RunReportingOnStdoutTests(LoggingTestCase):
    """Unit tests for running a command whose tool reports its errors on stdout."""

    @kills.delete_statement(
        run_reporting_on_stdout,
        "_LOG.command_failed(command, result.stdout)",
        "a tool that reports its error on stdout fails without a word",
        case="something on stdout",
    )
    @kills.delete(
        run_reporting_on_stdout,
        " and result.stdout",
        "a tool that fails without printing to stdout is reported as failed, with nothing to show",
        case="nothing on stdout",
    )
    def test_a_failure_is_reported_by_its_stdout_where_it_printed_one(self, mock_run: Mock):
        """Test that a failing command is reported with what it printed on stdout, and not where it printed nothing."""
        command = Command("mvn", "versions:use-latest-releases")
        for case, stdout in {"something on stdout": "BUILD FAILURE", "nothing on stdout": ""}.items():
            with self.subTest(case=case):
                mock_run.side_effect = subprocess.CalledProcessError(returncode=1, cmd="", output=stdout, stderr="")
                run_reporting_on_stdout(command, _PROJECT)
                if stdout:
                    self.assert_error_logged(Logger.command_failed, command=command, output=stdout)
                else:
                    self.assert_errors_logged()


@patch("subprocess.run")
class ToolVersionTests(LoggingTestCase):
    """Unit tests for asking a tool for its version."""

    @kills.delete(
        tool_version,
        '_report_unrunnable(Command(executable, "--version"), outcome)\n        ',
        "Update-time passes over a tool the system cannot run without a word",
    )
    def test_a_tool_the_system_cannot_run_is_reported(self, mock_run: Mock):
        """Test that a tool the system cannot run has no version, and is reported with its version query."""
        mock_run.side_effect = FileNotFoundError(2, "No such file or directory", "yarn")
        self.assertIsNone(tool_version("yarn", _PROJECT))
        self.assert_error_logged(
            Logger.command_not_run, command=Command("yarn", "--version"), reason="is yarn installed?"
        )


@patch("subprocess.run")
class ResultOrFailureTests(unittest.TestCase):
    """Unit tests for running a command and returning its result or why it failed."""

    @kills.replace(
        result_or_failure,
        "outcome.error",
        "outcome.stderr.strip()",
        "the reason of a failure holds every line the tool printed, such as npm's path to its log",
        case="several lines printed",
    )
    @kills.delete(
        result_or_failure,
        ' or f"{command.executable} failed without saying why"',
        "the reason of a failure that printed nothing is empty",
        case="nothing printed",
    )
    @kills.force_false(
        result_or_failure,
        "isinstance(outcome, OSError)",
        "an executable missing from the path ends the run with a traceback",
        raises="AttributeError: 'FileNotFoundError' object has no attribute 'succeeded'",
        case="a missing executable",
    )
    def test_a_failure_gives_why_it_failed(self, mock_run: Mock):
        """Test that a failure gives the first line it printed, or else that it said nothing, or the system's error."""
        missing = FileNotFoundError(2, "No such file or directory", "npm")
        stderr = "npm error code EACCES\nnpm error A complete log of this run can be found in: /log\n"
        for case, (outcome, reason) in {
            "several lines printed": (
                subprocess.CalledProcessError(returncode=1, cmd="", output="", stderr=stderr),
                "npm error code EACCES",
            ),
            "nothing printed": (
                subprocess.CalledProcessError(returncode=1, cmd="", output="", stderr=""),
                "npm failed without saying why",
            ),
            "a missing executable": (missing, str(missing)),
        }.items():
            with self.subTest(case=case):
                mock_run.side_effect = outcome
                self.assertEqual(result_or_failure(Command("npm", "config", "get"), _PROJECT), reason)


@patch("subprocess.run")
class DebugLogTests(LoggingTestCase):
    """Unit tests for what running a command logs at debug level: the command, and the version of the tool."""

    @override
    def setUp(self) -> None:
        """Log at debug level, where the commands and the tool versions are logged."""
        super().setUp()
        root = logging.getLogger()
        self.addCleanup(root.setLevel, root.level)
        root.setLevel(DEBUG)

    @kills.replace(
        Logger.command_run,
        '" ".join((*variables, *command))',
        '" ".join(command)',
        "the debug log leaves out the variables a command adds to its environment, such as yarn's cooldown",
    )
    def test_the_command_is_logged_with_its_arguments_and_the_directory_it_runs_in(self, mock_run: Mock):
        """Test that a command is logged with its arguments, the variables it adds, and the directory it runs in."""
        command = Command("npm", "update", "--save", "--min-release-age=7")
        mock_run.return_value = Mock(stdout="11.19.1\n", stderr="")
        run(command, cwd=_PROJECT, environment={"YARN_NPM_MINIMAL_AGE_GATE": "10080"})
        self.assert_logged_among_others(
            Logger.command_run,
            command=f"YARN_NPM_MINIMAL_AGE_GATE=10080 {command}",
            directory=Location(_PROJECT),
        )

    @kills.delete_statement(
        result_or_failure,
        "_log_command(command, cwd, {})",
        "the debug log leaves out the commands that read a tool's settings",
    )
    def test_a_command_run_for_its_result_or_failure_is_logged_with_the_version_of_its_tool(self, mock_run: Mock):
        """Test that a command run for its result or failure is logged, with its tool's version, as a run is."""
        mock_run.return_value = Mock(stdout="11.20.0\n", stderr="")
        result_or_failure(Command("npm", "config", "get", "before"), _PROJECT)
        self.assert_logged_among_others(
            Logger.command_run, command="npm config get before", directory=Location(_PROJECT)
        )
        self.assert_logged_among_others(
            Logger.tool_version, executable="npm", directory=Location(_PROJECT), version="11.20.0"
        )

    def test_version_is_logged_with_the_directory_the_command_runs_in(self, mock_run: Mock):
        """Test that the version of the executable is logged with the directory the command runs in."""
        mock_run.return_value = Mock(stdout="11.19.1\n", stderr="")
        run(Command("npm", "outdated"), cwd=_PROJECT)
        self.assert_logged_among_others(
            Logger.tool_version, executable="npm", directory=Location(_PROJECT), version="11.19.1"
        )

    def test_version_of_a_command_run_in_no_directory_names_the_scan_root(self, mock_run: Mock):
        """Test that the version of an executable run in no particular directory names the scan root it runs in."""
        mock_run.return_value = Mock(stdout="uv 0.13.1\n", stderr="")
        run(Command("uv", "lock"))
        self.assert_logged_among_others(
            Logger.tool_version, executable="uv", directory=Location(Path.cwd()), version="uv 0.13.1"
        )

    def test_version_is_asked_once_per_executable_and_directory(self, mock_run: Mock):
        """Test that an executable is asked for its version before its first command in each directory alone."""
        mock_run.return_value = Mock(stdout="11.19.1\n", stderr="")
        frontend = _PROJECT / "frontend"
        run(Command("npm", "outdated"), cwd=_PROJECT)
        run(Command("npm", "update"), cwd=_PROJECT)
        run(Command("npm", "list"), cwd=frontend)
        run(Command("uv", "lock"))
        self.assertEqual(
            self.commands_run(mock_run),
            [
                (Command("npm", "--version"), _PROJECT),
                (Command("npm", "outdated"), _PROJECT),
                (Command("npm", "update"), _PROJECT),
                (Command("npm", "--version"), frontend),
                (Command("npm", "list"), frontend),
                (Command("uv", "--version"), Path.cwd()),
                (Command("uv", "lock"), None),
            ],
        )

    @staticmethod
    def commands_run(mock_run: Mock) -> list[tuple[Command, Path | None]]:
        """Return each command the stub for subprocess.run received, with the directory it ran in."""
        return [(each.args[0], each.kwargs["cwd"]) for each in mock_run.call_args_list]

    @kills.uncache(_tool_version, "a run at DEBUG asks a tool for the version that a caller asked it for already")
    def test_a_version_asked_for_before_a_run_is_not_asked_for_again(self, mock_run: Mock):
        """Test that a run logging the version that a caller asked for already does not ask for it a second time."""
        mock_run.return_value = Mock(stdout="4.18.1\n", stderr="")
        tool_version("yarn", _PROJECT)
        run(Command("yarn", "config", "--json"), cwd=_PROJECT, environment={"NO_COLOR": "1"})
        commands = [command for command, _directory in self.commands_run(mock_run)]
        self.assertEqual(commands, [Command("yarn", "--version"), Command("yarn", "config", "--json")])

    def test_no_directory_and_the_working_directory_share_one_version_query(self, mock_run: Mock):
        """Test that a command run in no directory and one run in the working directory ask for the version once."""
        mock_run.return_value = Mock(stdout="uv 0.13.1\n", stderr="")
        run(Command("uv", "lock"))
        run(Command("uv", "sync"), cwd=Path.cwd())
        commands = [command for command, _directory in self.commands_run(mock_run)]
        self.assertEqual(commands.count(Command("uv", "--version")), 1)

    def test_a_version_that_cannot_be_determined_is_warned_about(self, mock_run: Mock):
        """Test that a failing version query is warned about with its reason, while the command itself still runs."""
        unknown_option = subprocess.CalledProcessError(1, "", output="", stderr="unknown option: --version\n")
        stack_trace = subprocess.CalledProcessError(
            1,
            "",
            output="",
            stderr="Error: Cannot find module '/.yarn/releases/yarn-4.18.1.cjs'\n    at Module._load (node:1145:15)\n",
        )
        no_java = subprocess.CalledProcessError(
            1, "", output="The JAVA_HOME environment variable is not set\n", stderr=""
        )
        for case, outcome, reason in (
            ("non-zero exit", unknown_option, "unknown option: --version"),
            ("non-zero exit, error on stdout", no_java, "The JAVA_HOME environment variable is not set"),
            (
                "non-zero exit, a stack trace below the error",
                stack_trace,
                "Error: Cannot find module '/.yarn/releases/yarn-4.18.1.cjs'",
            ),
            ("nothing on stdout", Mock(stdout="", stderr=""), "it did not print a version"),
            (
                "non-zero exit, no output",
                subprocess.CalledProcessError(1, "", output="", stderr=""),
                "it failed without saying why",
            ),
        ):
            with self.subTest(case):
                mock_run.side_effect = [outcome, Mock(stdout="output", stderr="")]
                self.assertEqual(run(Command("pnpm", "outdated"), cwd=_PROJECT).stdout, "output")
                self.assert_logged(
                    Logger.tool_version_unknown,
                    executable="pnpm",
                    directory=Location(_PROJECT),
                    reason=reason,
                )
                self.assert_none_logged(Logger.tool_version, "tool version")

    def test_a_tool_that_cannot_run_is_reported_once(self, mock_run: Mock):
        """Test that a tool the system cannot run is reported by its command alone, not by its version query too."""
        refused = PermissionError(13, "Permission denied")
        for case, error, reason in (
            ("not installed", FileNotFoundError(2, "No such file or directory", "pnpm"), "is pnpm installed?"),
            ("refused", refused, str(refused)),
        ):
            with self.subTest(case):
                mock_run.reset_mock()
                mock_run.side_effect = error
                run(Command("pnpm", "outdated"), cwd=_PROJECT)
                self.assertEqual(mock_run.call_count, 2)
                self.assert_no_warnings_logged()
                self.assert_error_logged(Logger.command_not_run, command=Command("pnpm", "outdated"), reason=reason)


@patch("subprocess.Popen")
class ProcessesTest(unittest.TestCase):
    """Unit tests for the processes a run started."""

    @kills.replace(
        Processes._start,
        "if self.stop_signal is not None:\n            return None",
        "if False:\n            return None",
        "a process starts after the run stopped, and outlives the run",
    )
    @patch("os.killpg")
    def test_a_stopped_run_starts_no_further_process(self, _mock_killpg: Mock, mock_popen: Mock):
        """Test that once the run stops, a process about to start does not, and reports the exit code of SIGTERM."""
        processes = Processes()
        processes.stop(signal.SIGINT)
        self.assertEqual(processes.run(Command("tool")), [-signal.SIGTERM])
        mock_popen.assert_not_called()

    @kills.replace(
        Processes._start,
        "if self.stop_signal is not None:  #",
        "if False:  #",
        "a signal that lands while a process starts leaves that process running",
    )
    @patch("os.killpg")
    def test_a_signal_landing_while_a_process_starts_stops_it(self, mock_killpg: Mock, mock_popen: Mock):
        """Test that a signal landing while a process starts, before the run tracks it, stops that process too."""
        processes = Processes()
        started = Mock(pid=7)

        def start(*_args: object, **_kwargs: object) -> Mock:
            processes.stop(signal.SIGINT)
            return started

        mock_popen.side_effect = start
        processes.run(Command("tool"))
        mock_killpg.assert_called_once_with(started.pid, signal.SIGTERM)

    @patch("os.killpg")
    def test_a_process_runs_and_stops_as_a_process_group_of_its_own(self, mock_killpg: Mock, mock_popen: Mock):
        """Test that a process runs in a process group of its own, which stopping the run sends a SIGTERM."""
        processes = Processes()
        mock_popen.return_value.wait.side_effect = partial(processes.stop, signal.SIGINT)
        processes.run(Command("tool"))
        mock_popen.assert_called_once_with(Command("tool"), process_group=0)
        mock_killpg.assert_called_once_with(mock_popen.return_value.pid, signal.SIGTERM)

    @patch("os.killpg")
    def test_stopping_passes_over_a_process_whose_process_group_ended(self, mock_killpg: Mock, mock_popen: Mock):
        """Test that stopping the run passes over a process that ended, waited for or not, and stops the others."""
        for case, refusal in (("waited for", ProcessLookupError), ("not waited for", PermissionError)):
            with self.subTest(case):
                mock_killpg.reset_mock()
                processes = Processes()
                ended, running = Mock(pid=1), Mock(pid=2)
                mock_popen.side_effect = [ended, running]
                ended.wait.side_effect = partial(processes.stop, signal.SIGINT)

                def killpg(pid: int, _signal: int, ended: Mock = ended, refusal: type[OSError] = refusal) -> None:
                    if pid == ended.pid:
                        raise refusal

                mock_killpg.side_effect = killpg
                processes.run(Command("ended"), Command("running"))
                self.assertCountEqual(
                    mock_killpg.call_args_list, [call(ended.pid, signal.SIGTERM), call(running.pid, signal.SIGTERM)]
                )
