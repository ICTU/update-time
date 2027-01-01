"""Report the registered mutations that another test of the registering test's module kills as well.

Usage: `python -m mutation_time.audit`. When another test of its module kills a registered mutation as well,
the module guards it without the registration, so the registration can go. A test of another module may kill it too,
as a test of a whole command reaches the code a unit test registers a mutation of.
"""

import argparse
import contextlib
import dataclasses
import io
import multiprocessing
import os
import sys
import time
import unittest
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import cache
from unittest.mock import patch
lazy from collections.abc import Callable, Generator, Iterable, Iterator, Mapping

from coverage import Coverage

from mutation_time.mutation import CHECKS_OFF, KillsTestLoader, Mutation, Outcome, registered_mutations

# Where the tests sit, the file names of their modules, and the directory their module names start from, unless the
# command line names others.
_TESTS, _TEST_MODULES, _TOP_LEVEL = "tests", "test_*.py", "."


def main() -> int:
    """Report each registered mutation that other tests of its module kill as well, and fail the run where there is one.

    A start directory or a test module that does not import fails the run before any audit, since its registrations
    would go unaudited.
    """
    arguments = _arguments()
    loader = unittest.TestLoader()
    try:
        suite = _discovered(loader, arguments)
    except ImportError as error:
        sys.stdout.write(f"{error}\n")
        return 1
    if loader.errors:
        # typeshed declares the errors as exception types, but the loader records each as the text of a traceback.
        sys.stdout.writelines(str(error) for error in loader.errors)
        return 1
    with patch.dict(os.environ, {CHECKS_OFF: "1"}):
        run = _suite_run(suite)
    discovered = _tests(_discovered(KillsTestLoader(), arguments))
    excluded = (f"{arguments.exclude}.",) if arguments.exclude else ()
    registered = [test for test in discovered if not test.id().startswith(excluded)]
    # Each mutation is audited once per test that registers it, however many classes inherit a mixin's test.
    registrations = {
        (_context(test), mutation): _MutationReference(
            test=test.id(), anchor_name=mutation.anchor_name, change=mutation.change
        )
        for test in registered
        for mutation in registered_mutations(test)
    }
    findings = _audit(registrations, run)
    for finding in findings:
        sys.stdout.write(f"{finding.registered}: {finding.change}; also killed by {', '.join(finding.killers)}\n")
    sys.stdout.write(f"registrations other tests kill as well: {len(findings)}\n")
    return 1 if findings else 0


def _arguments() -> argparse.Namespace:
    """Return the arguments the command line passes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-s",
        "--start-directory",
        default=_TESTS,
        help="the directory to discover the tests under (default: %(default)s)",
    )
    parser.add_argument(
        "-p",
        "--pattern",
        default=_TEST_MODULES,
        help="the file names of the test modules to discover (default: %(default)s)",
    )
    parser.add_argument(
        "-t",
        "--top-level-directory",
        default=_TOP_LEVEL,
        help="the directory to name the test modules from (default: %(default)s)",
    )
    parser.add_argument(
        "--exclude",
        metavar="PACKAGE",
        help="the package whose tests' registrations to leave out, such as the tests of the mutations themselves, "
        "which kill each other's mutations by design",
    )
    return parser.parse_args()


def _discovered(loader: unittest.TestLoader, arguments: argparse.Namespace) -> unittest.TestSuite:
    """Return the tests the loader discovers, looking in the directory and at the file names the arguments give."""
    return loader.discover(
        arguments.start_directory, pattern=arguments.pattern, top_level_dir=arguments.top_level_directory
    )


def _suite_run(suite: unittest.TestSuite) -> _SuiteRun:
    """Run the suite once under coverage, and return which of its tests ran each line."""
    ids_by_context: dict[str, list[str]] = {}
    for test in _tests(suite):  # Running the suite empties it, so its tests are read first.
        ids_by_context.setdefault(_context(test), []).append(test.id())
    coverage = Coverage(data_file=None)
    coverage.set_option("run:dynamic_context", "test_function")
    # Measuring processes too would make coverage start in every process the audit spawns later, for nothing.
    coverage.set_option("run:concurrency", ["thread"])
    coverage.start()
    try:
        unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    finally:
        coverage.stop()
    return _SuiteRun(contexts_of=cache(coverage.get_data().contexts_by_lineno), ids_by_context=ids_by_context)


@dataclass(frozen=True, slots=True, kw_only=True)
class _SuiteRun:
    """The suite's run under coverage: the tests that ran each line of a file, and the test ids each of them names.

    Coverage names a test after the class that defines it, so a test a mixin defines names that test in each class
    inheriting it.
    """

    contexts_of: Callable[[str], Mapping[int, Iterable[str]]]
    ids_by_context: Mapping[str, list[str]]

    def candidates(self, path: str, lines: range, registered: str) -> list[str]:
        """Return the ids of the tests of the registered test's modules that ran any of the lines, other than that test.

        A mixin's test runs in the module of each class inheriting it, and its copies count as that test.
        """
        contexts_by_line = self.contexts_of(path)
        ran = {*contexts_by_line.get(line, ()) for line in lines} - {registered, ""}
        modules = {_module(test) for test in self._ids(registered)}
        return [test for context in sorted(ran) for test in self._ids(context) if _module(test) in modules]

    def _ids(self, context: str) -> list[str]:
        """Return the ids of the tests the context names: one, or a copy in each class inheriting a mixin's test."""
        return self.ids_by_context.get(context, [context])


def _module(test: str) -> str:
    """Return the module of the test that the id names."""
    return test.rsplit(".", 2)[0]


def _tests(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    """Yield the tests the suite holds, however deep its suites nest."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _tests(item)
        else:
            yield item


def _context(test: unittest.TestCase) -> str:
    """Return the name coverage gives the test: the name of its method in the class that defines it."""
    method = getattr(test, test.id().rpartition(".")[2])
    return f"{method.__module__}.{method.__qualname__}"


@dataclass(frozen=True, slots=True, kw_only=True)
class _MutationReference:
    """What a worker process finds a mutation by: the id of a test that registers it, its anchor's name, and its change.

    The process pool pickles what it sends to a worker, and pickle cannot send every anchor, such as a module.
    """

    test: str
    anchor_name: str
    change: str

    @property
    def mutation(self) -> Mutation:
        """Return the mutation as the test registers it in this process."""
        [test] = _tests(unittest.defaultTestLoader.loadTestsFromName(self.test))
        return next(
            mutation
            for mutation in registered_mutations(test)
            if (mutation.anchor_name, mutation.change) == (self.anchor_name, self.change)
        )


def _audit(registrations: Mapping[tuple[str, Mutation], _MutationReference], run: _SuiteRun) -> list[_Finding]:
    """Return a finding for each registered mutation that another test of the registering test's module kills too.

    The pool spreads the jobs over several processes. It spawns them, as a forked process can crash on macOS. The
    findings are sorted by the registering test, whatever order the jobs ran in.
    """
    with ProcessPoolExecutor(mp_context=multiprocessing.get_context("spawn")) as pool:
        findings = [*found for found in pool.map(_findings, _jobs(registrations, run))]
    return sorted(findings, key=lambda finding: finding.registered)


def _findings(mutations: Iterable[_RegisteredMutation]) -> list[_Finding]:
    """Return a finding for each registered mutation that one of its candidates kills as well.

    A candidate's own registrations stand aside, so checking it does not check them in turn. A candidate runs against
    the code as it is once, however many registrations it is a candidate for.
    """
    passes_unmutated = cache(_passes_unmutated)
    # A test that reads the local time can kill a mutation in one zone and let it survive in another.
    with patch.dict(os.environ, {CHECKS_OFF: "1"}), _time_zone("UTC"):
        findings = [_finding(registered, passes_unmutated) for registered in mutations]
    return [finding for finding in findings if finding.killers]


def _passes_unmutated(test: str) -> bool:
    """Return whether the test passes against the code as it is.

    A test can fail on state an earlier test in the same process left behind. Such a failure says nothing about the
    mutation.
    """
    loaded = unittest.defaultTestLoader.loadTestsFromName(test)
    return unittest.TextTestRunner(stream=io.StringIO()).run(loaded).wasSuccessful()


@contextlib.contextmanager
def _time_zone(name: str) -> Generator[None]:
    """Set the process's time zone, and restore the machine's own zone afterwards, whatever happens in between."""
    try:
        with patch.dict(os.environ, {"TZ": name}):
            time.tzset()
            yield
    finally:
        time.tzset()


def _finding(registered: _RegisteredMutation, passes_unmutated: Callable[[str], bool]) -> _Finding:
    """Return the registered mutation with the candidates that kill it.

    A mutation names a case of the registering test's table, so the audit checks the candidates without the name.
    """
    mutation = registered.reference.mutation
    unnamed = dataclasses.replace(mutation, case=None)
    killers = sorted(
        candidate
        for candidate in registered.candidates
        if passes_unmutated(candidate) and unnamed.check(candidate).outcome is Outcome.KILLED
    )
    return _Finding(registered=registered.test, change=mutation.change, killers=killers)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Finding:
    """What the audit finds: a registration, the change it describes, and the other tests of its module that kill it."""

    registered: str
    change: str
    killers: list[str]


def _jobs(
    registrations: Mapping[tuple[str, Mutation], _MutationReference], run: _SuiteRun
) -> list[list[_RegisteredMutation]]:
    """Return the registered mutations of each registering test's module, the module with the most candidates first.

    The longest job comes first, so it does not start last.
    """
    jobs: dict[str, list[_RegisteredMutation]] = {}
    for (test, mutation), reference in registrations.items():
        candidates = run.candidates(mutation.path, mutation.lines, test)
        jobs.setdefault(_module(test), []).append(
            _RegisteredMutation(test=test, reference=reference, candidates=candidates)
        )
    return sorted(jobs.values(), key=lambda job: sum(len(registered.candidates) for registered in job), reverse=True)


@dataclass(frozen=True, slots=True, kw_only=True)
class _RegisteredMutation:
    """A mutation, the test that registers it, and the other tests of that test's module that may kill it as well."""

    test: str
    reference: _MutationReference
    candidates: list[str]


if __name__ == "__main__":
    # A worker's findings travel back pickled, naming the module that defines their class. Under `coverage run -m`, the
    # `__main__` that name would point to is coverage's rather than this one, so run what the module defines instead.
    import mutation_time.audit  # noqa: PLW0406

    sys.exit(mutation_time.audit.main())
