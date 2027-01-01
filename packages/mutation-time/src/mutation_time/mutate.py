"""Check that a test really guards a behaviour: replace a snippet in a file, run a command, and restore the file.

A command that then fails a test has killed the mutation. A command that still passes has not, so nothing guards
that code. A command that fails some other way has killed nothing either: its tests passed, and another gate failed,
such as a coverage threshold. The file is restored whether the command passes, fails, or raises, so a
probe never leaves the tree changed.

Usage: `python -m mutation_time.mutate [--tests-run PATTERN] FILE[:ANCHOR] [COMMAND ...]`, with the snippet to replace
and its replacement read from standard input, separated by a line holding only the separator. COMMAND defaults to
`python -m unittest`, run with the probe's own interpreter. Naming a definition after the file looks for the snippet
inside that definition, so the snippet has to be unique within that definition rather than across the whole file.
"""

import argparse
import functools
import os
import re
import subprocess  # nosec
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from mutation_time.mutation import CHECKS_OFF, StaleError, mutated_source

# The line separating the snippet to replace from its replacement on standard input.
_SEPARATOR: Final[str] = "@@"

# What separates a file from the definition inside it to change, as in `mutation.py:Mutation._mutated`.
_ANCHOR: Final[str] = ":"

# What unittest reports when a run broke rather than failed: a test that raised before it could assert. A stub
# naming something the file cannot resolve breaks every test that reaches it, and exits non-zero exactly as a
# guarding test does, so the count is read back out and reported.
_ERRORS: Final[re.Pattern[str]] = re.compile(r"^FAILED \(.*\berrors=(?P<errors>\d+)", re.MULTILINE)

# A failing test in the report of the run, as unittest names it: the method, its class, and the parameters of a
# `subTest` case. Those parameters tell one case of a table from another.
_KILLED_BY: Final[re.Pattern[str]] = re.compile(r"^(?:FAIL|ERROR): (?P<test>.+)$", re.MULTILINE)

# The exit code for a probe that never ran: it could not read the file or the input, the snippet does not apply to the
# anchor, or the command could not start. argparse exits with the same code where it cannot read the command line.
_NOT_RUN: Final[int] = 2

# The exit code for a run that was killed and reported errors: the stub may have broken the file rather than the
# behaviour, so the kill is the run's to explain. A guard firing through an exception is an error too, which is why
# this is neither a plain kill nor a probe that told nothing.
_UNCERTAIN: Final[int] = 3

# The exit code for a run that failed although its tests passed, because another gate failed, such as a coverage
# threshold. So this says as little about the guard as a survival does.
_UNGUARDED: Final[int] = 4

# unittest and pytest exit with this status when a test failed. A command failing with any other status passed its
# tests and failed another gate.
_TESTS_FAILED: Final[int] = 1

_DEFAULT_COMMAND: Final[tuple[str, ...]] = (sys.executable, "-m", "unittest")

# The command runs in this environment, which has the `@kills` checks switched off. With the checks on, a registered
# mutation that names a line this probe rewrote would be reported as stale or survived, and its test would fail. That
# says nothing about the probe. So the kill list holds just the tests that failed on the mutation of the probe.
_ENVIRONMENT: Final[dict[str, str]] = os.environ | {CHECKS_OFF: "1"}


def _snippets(text: str) -> tuple[str, str]:
    """Return the snippet to replace and its replacement, split on the separator line.

    The replacement drops the trailing newline the input ends with, so that both snippets are the text between the
    separators and nothing more.
    """
    before, separator, after = text.partition(f"\n{_SEPARATOR}\n")
    if not separator:
        message = f"standard input does not hold a {_SEPARATOR!r} line between the snippet and its replacement"
        raise ValueError(message)
    return before, after.removesuffix("\n")


def main() -> int:
    """Mutate the file named on the command line, run the command, and report whether the mutation was killed."""
    arguments = _arguments()
    file_name, _, anchor = arguments.target.partition(_ANCHOR)
    path = Path(file_name)
    command = _TestCommand(words=arguments.command or list(_DEFAULT_COMMAND), tests_run=arguments.tests_run)
    try:
        old, new = _snippets(sys.stdin.read())
    except ValueError as reason:
        sys.stderr.write(f"{reason}\n")
        return _NOT_RUN
    try:
        original = path.read_text()
        path.write_text(mutated_source(original, anchor, old, new))
    except (OSError, StaleError) as reason:
        sys.stderr.write(f"{path}: {reason}; nothing was changed\n")
        return _NOT_RUN
    try:
        result = command.run()
    except OSError as reason:
        sys.stderr.write(f"{command}: {reason}\n")
        return _NOT_RUN
    finally:
        path.write_text(original)
    # The verdict comes first, so the start of the report tells it, however long the run's output is. It is flushed,
    # since stdout is buffered where it goes to a file and stderr, which a test runner may report on, is not.
    status = _verdict(result, command)
    sys.stdout.flush()
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return status


def _arguments() -> argparse.Namespace:
    """Return the arguments the command line passes."""
    parser = argparse.ArgumentParser(
        description=f"Read a snippet and its replacement from stdin, separated by a line holding only {_SEPARATOR}."
    )
    parser.add_argument(
        "target",
        metavar="FILE[:ANCHOR]",
        help="the file to mutate, and the definition in it that holds the snippet (default: the whole file)",
    )
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help=f"the command to run against the mutated file (default: {' '.join(_DEFAULT_COMMAND)})",
    )
    parser.add_argument(
        "--tests-run",
        metavar="PATTERN",
        type=functools.partial(re.compile, flags=re.MULTILINE),
        # How many tests a run reported running, which a stub that broke the file cuts short, as unittest reports it.
        default=r"^Ran (?P<tests>\d+) tests?\b",
        help="the regular expression whose group named `tests` reads how many tests a run of the command ran "
        "(default: unittest's `Ran N tests`)",
    )
    return parser.parse_args()


@dataclass(frozen=True, slots=True, kw_only=True)
class _TestCommand:
    """A command that runs the tests, with the pattern reading how many tests a run of it ran."""

    words: list[str]
    tests_run: re.Pattern[str]

    def __str__(self) -> str:
        """Return the command as a shell would spell it."""
        return " ".join(self.words)

    def run(self) -> subprocess.CompletedProcess[str]:
        """Run the command, capturing what it writes, so the probe can read it back and write it through."""
        return subprocess.run(  # noqa: S603 # nosec
            self.words, check=False, capture_output=True, text=True, env=_ENVIRONMENT
        )

    def tests_reported(self, output: str) -> int | None:
        """Return how many tests the run reported running in total, or None where it does not report a count."""
        counts = [match.group("tests") for match in self.tests_run.finditer(output)]
        return int(counts[-1]) if counts else None


def _verdict(result: subprocess.CompletedProcess[str], command: _TestCommand) -> int:
    """Report whether the run killed the mutation and which tests did, and return the probe's exit code."""
    killed = result.returncode != 0
    spelled = str(command)
    output = result.stdout + result.stderr
    if killed and result.returncode != _TESTS_FAILED:
        sys.stdout.write(
            f"{spelled} exited {result.returncode} rather than {_TESTS_FAILED}: a gate failed, not a test\n"
        )
        return _UNGUARDED
    sys.stdout.write(f"The mutation was killed: {spelled} failed\n" if killed else f"The mutation survived {spelled}\n")
    for test in _killed_by(output):
        sys.stdout.write(f"  killed by {test}\n")
    if killed and (errors := _ERRORS.search(output)):
        return _report_errors(errors.group("errors"), output, command)
    return 0 if killed else 1


def _report_errors(errors: str, output: str, command: _TestCommand) -> int:
    """Report what a killed run's errors mean, and return the corresponding exit code.

    Errors leave two readings open: a guard that fired by raising, or a stub that broke the file so the tests never
    ran. A clean run's test count tells them apart, and the file is restored by now, so running the command again
    is where that count comes from.
    """
    sys.stdout.write("The command runs again on the restored file, to count the tests a clean run reaches\n")
    baseline = command.run()
    mutated_tests = command.tests_reported(output)
    baseline_tests = command.tests_reported(baseline.stdout + baseline.stderr)
    if mutated_tests is None or baseline_tests is None:
        sys.stdout.write(
            f"The run reported {errors} errors rather than failures, so the stub may have broken the file rather "
            "than the behaviour a test guards\n"
        )
        return _UNCERTAIN
    if mutated_tests < baseline_tests:
        sys.stdout.write(
            f"{baseline_tests - mutated_tests} of {baseline_tests} tests never ran, so the stub broke the file "
            "rather than the behaviour a test guards\n"
        )
        return _UNCERTAIN
    return 0


def _killed_by(output: str) -> list[str]:
    """Return each failing test in the output of the run, once, in the order reported."""
    return list(dict.fromkeys(_KILLED_BY.findall(output)))


if __name__ == "__main__":
    sys.exit(main())
