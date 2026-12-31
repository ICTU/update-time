"""Run processes."""

import os
import shutil
import subprocess  # nosec
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from signal import Signals
from typing import Final
lazy from collections.abc import Callable, Mapping

from update_time.formats.json import JSON, json_value
from update_time.primitives.command import Command, Result

from .log import Logger, get_logger

_LOG: Final[Logger] = get_logger("process")


def is_installed(executable: str) -> bool:
    """Return whether the executable is on the path."""
    return shutil.which(executable) is not None


def json_output[T](command: Command, cwd: Path, read: Callable[[JSON], T]) -> T | None:
    """Return what the reader reads from the command's JSON output, or None where it cannot, after warning why.

    Output that is empty, as that of a failed command can be, reads as an empty object. The reader raises a
    `ValueError` where the output does not have the shape it reads.
    """
    return parsed_output(
        command, run(command, cwd).stdout, lambda stdout: read(json_value(stdout) if stdout.strip() else {})
    )


def parsed_output[T](command: Command, output: str, parse: Callable[[str], T]) -> T | None:
    """Return what the parser reads from the command's output, or None where it cannot, after warning why.

    The parser raises a `ValueError` where the output does not have the shape it reads.
    """
    try:
        return parse(output)
    except ValueError as error:
        _LOG.command_output_unreadable(command, error)
        return None


def run(command: Command, cwd: Path | None = None, environment: Mapping[str, str] | None = None) -> Result:
    """Run a command with the variables added to its environment, and return its result.

    Log a failure, and the command and its tool's version at debug level.
    """
    variables = environment or {}
    _log_command(command, cwd, variables)
    outcome = _run_unlogged(command, cwd, variables)
    if isinstance(outcome, OSError):
        _report_unrunnable(command, outcome)
        return Result("", "", succeeded=False)
    if not outcome.succeeded and outcome.stderr:
        _LOG.command_stderr(command, outcome.stderr)
    return outcome


def _log_command(command: Command, cwd: Path | None, variables: Mapping[str, str]) -> None:
    """Log the command, the directory it runs in, and its tool's version, at debug level."""
    if _LOG.logs_debug():
        directory = Path.cwd() if cwd is None else cwd
        _log_version(command.executable, directory)
        _LOG.command_run(command, directory, variables)


@cache
def _log_version(executable: str, directory: Path) -> None:
    """Log the version of the executable in the directory, where it reports one.

    Where the system cannot run the tool, the command it runs for reports that.
    """
    if isinstance(version := _tool_version(executable, directory), str):
        _LOG.tool_version(executable, directory, version)


@cache
def _tool_version(executable: str, directory: Path) -> str | OSError | UnknownVersion:
    """Return the version the executable reports, the error keeping the system from running it, or why it reports none.

    Warn why the version is unknown where the executable runs. The query runs without color, which a tool such as
    yarn prints into a pipe as well, so the version and the reason why it is unknown are plain text.
    """
    outcome = _run_unlogged(Command(executable, "--version"), directory, {"NO_COLOR": "1"})
    if isinstance(outcome, OSError):
        return outcome
    if not outcome.succeeded:
        unknown = UnknownVersion(reason=outcome.error or "it failed without saying why")
    elif version := outcome.stdout.strip():
        return version
    else:
        unknown = UnknownVersion(reason="it did not print a version")
    _LOG.tool_version_unknown(executable, directory, unknown.reason)
    return unknown


@dataclass(frozen=True, slots=True, kw_only=True)
class UnknownVersion:
    """Why an executable that runs did not report its version."""

    reason: str


def _run_unlogged(command: Command, cwd: Path | None, environment: Mapping[str, str] | None = None) -> Result | OSError:
    """Run a command with the variables added to its environment, and return its result or the error stopping it."""
    env = os.environ | dict(environment) if environment else None
    try:
        completed = subprocess.run(  # noqa: S603 # nosec
            command, capture_output=True, text=True, check=True, cwd=cwd, env=env
        )
    except OSError as error:
        return error
    except subprocess.CalledProcessError as error:
        return Result(error.stdout, error.stderr, succeeded=False)
    return Result(completed.stdout, completed.stderr, succeeded=True)


def _report_unrunnable(command: Command, error: OSError) -> None:
    """Report the error that kept the system from running the command, asking whether a missing executable is installed.

    A missing working directory raises the same error as a missing executable, so the error's file tells them apart.
    """
    missing_executable = isinstance(error, FileNotFoundError) and error.filename == command.executable
    _LOG.command_not_run(command, f"is {command.executable} installed?" if missing_executable else str(error))


def run_reporting_on_stdout(command: Command, cwd: Path, environment: Mapping[str, str] | None = None) -> Result:
    """Run a command whose tool reports its errors on stdout, and report what it printed where it failed."""
    result = run(command, cwd, environment)
    if not result.succeeded and result.stdout:
        _LOG.command_failed(command, result.stdout)
    return result


def result_or_failure(command: Command, cwd: Path) -> Result | str:
    """Run the command, logging it at debug level, and return its result where it succeeds, or else why it failed."""
    _log_command(command, cwd, {})
    outcome = _run_unlogged(command, cwd)
    if isinstance(outcome, OSError):
        return str(outcome)
    if not outcome.succeeded:
        return outcome.error or f"{command.executable} failed without saying why"
    return outcome


def tool_version(executable: str, directory: Path) -> str | UnknownVersion | None:
    """Return the version the executable reports in the directory, or why it reports none, having warned about it.

    Where the system cannot run the executable, report that and return None.
    """
    if isinstance(outcome := _tool_version(executable, directory), OSError):
        _report_unrunnable(Command(executable, "--version"), outcome)
        return None
    return outcome


class Processes:
    """The processes a run started, which a signal can stop all at once."""

    def __init__(self) -> None:
        """Start with no processes."""
        self._running: set[subprocess.Popen] = set()
        self.stop_signal: Signals | None = None

    def run(self, *commands: Command) -> list[int]:
        """Run the commands at the same time and return their exit codes, that of SIGTERM for one kept from starting."""
        started = [self._start(command) for command in commands]
        return [self._wait(process) for process in started]

    def _start(self, command: Command) -> subprocess.Popen | None:
        """Start the command in a process group of its own, unless a signal stopped the run."""
        if self.stop_signal is not None:
            return None
        process = subprocess.Popen(command, process_group=0)  # noqa: S603 # nosec: B603
        self._running.add(process)
        if self.stop_signal is not None:  # The signal arrived while the process started, so stop did not see it
            _stop_group(process)
        return process

    def _wait(self, process: subprocess.Popen | None) -> int:
        """Wait for the process to end and return its exit code, or that of SIGTERM for one that never started."""
        if process is None:
            return -Signals.SIGTERM
        try:
            return process.wait()
        finally:
            self._running.discard(process)

    def stop(self, signal: Signals) -> None:
        """Send SIGTERM to the process group of every process still running, and start none after."""
        self.stop_signal = signal
        for process in self._running:
            _stop_group(process)


def _stop_group(process: subprocess.Popen) -> None:
    """Send SIGTERM to the process group the process leads."""
    # A process group that is gone belongs to a process that ended by itself, which is what stopping wants. macOS
    # refuses to signal the group of a process that ended but was not waited for yet, rather than reporting it gone.
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, Signals.SIGTERM)
