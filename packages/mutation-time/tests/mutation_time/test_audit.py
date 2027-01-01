"""Unit tests for the audit of the mutations the tests register."""

import dataclasses
import io
import os
import sys
import time
import unittest
from contextlib import redirect_stdout
from typing import Final
from unittest.mock import MagicMock, Mock, call, patch
lazy from collections.abc import Iterable

from mutation_time import audit
from mutation_time.audit import (
    _audit,
    _Finding,
    _findings,
    _module,
    _MutationReference,
    _passes_unmutated,
    _RegisteredMutation,
    _SuiteRun,
    _time_zone,
    main,
)
from mutation_time.mutation import Mutation, Outcome, _MutationResult, kills, registered_mutations

from . import mutation_subject
from .worker_subject import tripled

# A registered test that kills a mutation of `is_even`, and another test that kills it as well.
_REGISTERED: Final[str] = "tests.mutation_time.test_mutation.IsEvenTest.test_an_odd_number"
_ANOTHER_KILLER: Final[str] = "tests.mutation_time.test_mutation.IsEvenTest.test_an_even_number"
# A test whose table kills that mutation too, though the table lacks a case named `three`.
_A_TABLE: Final[str] = "tests.mutation_time.test_mutation.IsEvenTableTest.test_odd_numbers_by_parameters"
_A_SURVIVOR: Final[str] = "tests.mutation_time.test_mutation.IsMultipleOfThreeTest.test_a_multiple_of_three"
_ODD_REPORTED_AS_EVEN: Final[Mutation] = Mutation(
    anchor=mutation_subject.is_even,
    old="number % 2 == 0",
    new="number % 2 != 0",
    change="replaces `number % 2 == 0` with `number % 2 != 0`",
)


# The directory and the package of the suite the audit discovers.
_SUBJECT_SUITE: Final[str] = "tests/mutation_time/audit_subject"
_SUBJECT_PACKAGE: Final[str] = "tests.mutation_time.audit_subject"
# The suite's two modules in its inner package, and its three tests that register a mutation.
_FIRST_MODULE: Final[str] = f"{_SUBJECT_PACKAGE}.inner.audited_first"
_SECOND_MODULE: Final[str] = f"{_SUBJECT_PACKAGE}.inner.audited_second"
_FIRST_TEST: Final[str] = f"{_FIRST_MODULE}.FirstTest.test_own"
_OUTER_TEST: Final[str] = f"{_SUBJECT_PACKAGE}.audited_outer.OuterTest.test_outer"
_MIXIN_SHARED_TEST: Final[str] = f"{_SUBJECT_PACKAGE}.mixin.SharedTestMixin.test_shared"
# The name of a mixin's test, and of its copies in the two classes that inherit it.
_MIXIN_TEST: Final[str] = "tests.m.Mixin.test_m"
_COPIES: Final[list[str]] = ["tests.a.ATest.test_m", "tests.c.CTest.test_m"]


class CandidatesTest(unittest.TestCase):
    """Unit tests for the tests of its module that may kill a mutation besides the test registering it."""

    @kills.append(audit._SuiteRun.candidates, "for line in lines", "[:1]")
    def test_the_other_tests_of_its_module_that_ran_the_mutated_lines(self):
        """Test that the candidates are the other tests of the registered test's module that ran a mutated line."""
        run = _run_of_lines(
            {
                8: ["tests.a.ATest.test_a", "tests.a.ATest.test_b", "tests.b.BTest.test_b", ""],
                9: ["tests.a.OtherTest.test_c"],
                10: ["tests.a.ATest.test_d"],
            }
        )
        self.assertEqual(
            run.candidates("subject.py", range(8, 10), "tests.a.ATest.test_a"),
            ["tests.a.ATest.test_b", "tests.a.OtherTest.test_c"],
        )

    @kills.replace(audit._SuiteRun.candidates, "if _module(test) in modules]", "if _module(context) in modules]")
    def test_a_test_a_mixin_defines_stands_for_its_copy_in_each_class_inheriting_it(self):
        """Test that a mixin's test is a candidate in each class of the registered test's module inheriting it."""
        run = _run_of_lines({8: [_MIXIN_TEST, "tests.a.ATest.test_a"]})
        self.assertEqual(run.candidates("subject.py", range(8, 9), "tests.a.ATest.test_a"), ["tests.a.ATest.test_m"])

    @kills.replace(
        audit._SuiteRun.candidates,
        "modules = {_module(test) for test in self._ids(registered)}",
        "modules = {_module(registered)}",
    )
    def test_a_registered_test_a_mixin_defines_is_no_candidate_in_any_class_inheriting_it(self):
        """Test that a registered test a mixin defines is audited in its copies' modules, the copies not counting."""
        run = _run_of_lines({8: [_MIXIN_TEST, "tests.a.ATest.test_a", "tests.b.BTest.test_b"]})
        self.assertEqual(run.candidates("subject.py", range(8, 9), _MIXIN_TEST), ["tests.a.ATest.test_a"])


def _run_of_lines(contexts_by_line: dict[int, list[str]]) -> _SuiteRun:
    """Return a run in which the contexts ran the lines of a subject, the mixin's test standing for its copies."""
    return _SuiteRun(contexts_of={"subject.py": contexts_by_line}.__getitem__, ids_by_context={_MIXIN_TEST: _COPIES})


class PassesUnmutatedTest(unittest.TestCase):
    """Unit tests for whether a candidate passes against the code as it is."""

    def test_a_test_that_passes_and_one_that_does_not(self):
        """Test that a passing test passes, and that a test the loader cannot find does not."""
        self.assertTrue(_passes_unmutated(_A_SURVIVOR))
        self.assertFalse(_passes_unmutated("tests.mutation_time.test_mutation.IsEvenTest.test_that_does_not_exist"))


class AuditTest(unittest.TestCase):
    """Unit tests for checking each registered mutation against the other tests that ran its lines."""

    @kills.replace(audit._jobs, "_module(test)", "test")
    @kills.replace(audit._jobs, "sum(len(registered.candidates) for registered in job)", "len(job)")
    @kills.delete(audit._jobs, ", reverse=True")
    @kills.replace(audit._audit, '"spawn"', '"fork"')
    def test_the_registrations_of_each_module_are_one_job_of_a_spawned_pool_most_candidates_first(self):
        """Test that each module's registrations are one job of a spawned pool, the job with most candidates first."""
        # Module a registers more mutations, while module b holds more tests that ran the mutated line.
        a_first, a_second = "tests.a.ATest.test_1", "tests.a.ATest.test_2"
        b_first, *b_others = [f"tests.b.BTest.test_{number}" for number in range(1, 5)]
        run = _run_of_mutated_lines(_ODD_REPORTED_AS_EVEN, [a_first, a_second, b_first, *b_others])
        a_first_reference, a_second_reference, b_first_reference = (
            _MutationReference(test=test, anchor_name="", change="") for test in (a_first, a_second, b_first)
        )
        registrations = {
            (reference.test, _ODD_REPORTED_AS_EVEN): reference
            for reference in (a_first_reference, b_first_reference, a_second_reference)
        }
        _findings_of_the_stub, executor = _audit_in_a_stub_pool(registrations, run, [])
        self.assertEqual(executor.call_args.kwargs["mp_context"].get_start_method(), "spawn")
        function, jobs = executor.return_value.__enter__.return_value.map.call_args.args
        self.assertIs(function, _findings)
        self.assertEqual(
            jobs,
            [
                [_RegisteredMutation(test=b_first, reference=b_first_reference, candidates=b_others)],
                [
                    _RegisteredMutation(test=a_first, reference=a_first_reference, candidates=[a_second]),
                    _RegisteredMutation(test=a_second, reference=a_second_reference, candidates=[a_first]),
                ],
            ],
        )

    def test_the_findings_come_in_the_order_of_the_registering_tests(self):
        """Test that the findings come in the order of the registering tests, rather than in the order of the jobs."""
        found_in_b = [_Finding(registered="tests.b.BTest.test_1", change="b", killers=["tests.b.BTest.test_2"])]
        found_in_a = [_Finding(registered="tests.a.ATest.test_1", change="a", killers=["tests.a.ATest.test_2"])]
        run = _run_of_mutated_lines(_ODD_REPORTED_AS_EVEN, [])
        findings, _executor = _audit_in_a_stub_pool({}, run, [found_in_b, found_in_a])
        self.assertEqual(findings, [*found_in_a, *found_in_b])

    @kills.replace(audit.main, "test=test.id()", "test=_context(test)", raises=TypeError)
    def test_a_spawned_process_audits_the_mutations_as_their_tests_register_them(self):
        """Test that a spawned process audits a mutation of a function that the function's name does not lead to.

        One test registers three mutations, of which the other test, a mixin's, kills one. The spawned process
        registers them in another order, as it can for the values of a set.
        """
        mutation = Mutation(anchor=tripled.get, old="value * 3", new="value", change="")
        module = tripled.get.__module__
        one_tripled = f"{module}._OneTripledTestMixin.test_one_tripled"
        two_tripled = f"{module}.TripledTest.test_two_tripled"
        copy = f"{module}.TripledTest.test_one_tripled"
        run = dataclasses.replace(
            _run_of_mutated_lines(mutation, [one_tripled, two_tripled]), ids_by_context={one_tripled: [copy]}
        )
        written = io.StringIO()
        with (
            patch.object(sys, "argv", ["audit.py", "-s", "tests/mutation_time", "-p", "worker_subject.py"]),
            patch.object(audit, "_suite_run", return_value=run),
            patch.object(audit, "registered_mutations", side_effect=lambda test: registered_mutations(test)[::-1]),
            redirect_stdout(written),
        ):
            main()
        self.assertEqual(
            written.getvalue(),
            f"{two_tripled}: replaces `value * 3` with `value`; also killed by {copy}\n"
            f"{one_tripled}: replaces `value * 3` with `value`; also killed by {two_tripled}\n"
            "registrations other tests kill as well: 2\n",
        )

    @kills.delete(audit._findings, "finding for finding in findings if finding.killers")
    @kills.replace(audit._finding, "unnamed.check(candidate)", "mutation.check(candidate)")
    def test_a_registration_another_test_kills_too(self):
        """Test that a registration whose mutation another test kills as well is reported, though it names a case."""
        mutation = dataclasses.replace(_ODD_REPORTED_AS_EVEN, case="three")
        findings = _findings([_registered_with(_A_TABLE, mutation)])
        self.assertEqual(findings, [_Finding(registered=_REGISTERED, change=mutation.change, killers=[_A_TABLE])])

    @kills.delete(audit._finding, "is Outcome.KILLED")
    def test_a_registration_only_its_own_test_kills(self):
        """Test that a registration whose mutation the other tests that ran its lines survive is not reported."""
        with patch.object(Mutation, "check", autospec=True, side_effect=Mutation.check) as checked:
            findings = _findings([_registered_with(_A_SURVIVOR)])
        self.assertEqual(findings, [])
        checked.assert_called_once_with(_ODD_REPORTED_AS_EVEN, _A_SURVIVOR)

    def test_a_candidate_that_fails_without_the_mutation_is_not_counted(self):
        """Test that a candidate failing against the unmutated code is not checked, so it does not count as a kill."""
        with (
            patch.object(audit, "_passes_unmutated", Mock(return_value=False)) as passes,
            patch.object(Mutation, "check") as checked,
        ):
            findings = _findings([_registered_with(_ANOTHER_KILLER)])
        self.assertEqual(findings, [])
        passes.assert_called_once_with(_ANOTHER_KILLER)
        checked.assert_not_called()

    @kills.replace(audit._findings, "cache(_passes_unmutated)", "_passes_unmutated")
    def test_a_candidate_of_several_registrations_is_run_against_the_unmutated_code_once(self):
        """Test that a candidate is run against the code as it is once, however many registrations it is checked for."""
        even_reported_as_odd = Mutation(
            anchor=mutation_subject.is_even,
            old="number % 2 == 0",
            new="number % 2 == 1",
            change="replaces `number % 2 == 0` with `number % 2 == 1`",
        )
        with (
            patch.object(audit, "_passes_unmutated", Mock(return_value=True)) as passes,
            patch.object(Mutation, "check", return_value=_MutationResult(outcome=Outcome.SURVIVED)) as checked,
        ):
            _findings([_registered_with(_A_SURVIVOR), _registered_with(_A_SURVIVOR, mutation=even_reported_as_odd)])
        passes.assert_called_once_with(_A_SURVIVOR)
        self.assertEqual(checked.call_count, 2)

    def test_the_candidates_are_checked_in_utc(self):
        """Test that a candidate is checked in UTC, and that the machine's own zone is restored afterwards."""
        zones = []

        def check(_mutation: Mutation, _test: str) -> _MutationResult:
            zones.append((os.environ["TZ"], time.timezone))
            return _MutationResult(outcome=Outcome.SURVIVED)

        with _time_zone("Asia/Tokyo"):
            with patch.object(Mutation, "check", autospec=True, side_effect=check):
                _findings([_registered_with(_A_SURVIVOR)])
            zone_after = (os.environ["TZ"], time.timezone)
        # `time.timezone` holds the seconds west of UTC, as of the last `time.tzset()`.
        self.assertEqual(zones, [("UTC", 0)])
        self.assertEqual(zone_after, ("Asia/Tokyo", -9 * 3600))

    def test_the_machine_zone_is_restored_when_a_check_raises(self):
        """Test that the machine's own zone is restored when checking a candidate raises."""
        with _time_zone("Asia/Tokyo"):
            with patch.object(Mutation, "check", side_effect=RuntimeError), self.assertRaises(RuntimeError):
                _findings([_registered_with(_A_SURVIVOR)])
            self.assertEqual((os.environ["TZ"], time.timezone), ("Asia/Tokyo", -9 * 3600))


def _run_of_mutated_lines(mutation: Mutation, tests: list[str]) -> _SuiteRun:
    """Return a run in which the tests ran the lines the mutation changes."""
    return _SuiteRun(contexts_of={mutation.path: dict.fromkeys(mutation.lines, tests)}.__getitem__, ids_by_context={})


def _audit_in_a_stub_pool(
    registrations: dict[tuple[str, Mutation], _MutationReference], run: _SuiteRun, found: list[list[_Finding]]
) -> tuple[list[_Finding], MagicMock]:
    """Return what the audit finds with a stub for its process pool, whose jobs find what was found, and the stub."""
    executor = MagicMock()
    executor.return_value.__enter__.return_value.map.return_value = found
    with patch.object(audit, "ProcessPoolExecutor", executor):
        return _audit(registrations, run), executor


def _registered_with(candidate: str, mutation: Mutation = _ODD_REPORTED_AS_EVEN) -> _RegisteredMutation:
    """Return the registered test's mutation with one candidate."""
    reference = Mock(spec=_MutationReference, mutation=mutation)
    return _RegisteredMutation(test=_REGISTERED, reference=reference, candidates=[candidate])


class MainTest(unittest.TestCase):
    """Unit tests for the report the command line writes."""

    def test_the_registrations_other_tests_kill_as_well(self):
        """Test that each registration other tests kill as well is reported with them, and that the run fails."""
        self.assertEqual(
            self.report(
                [_Finding(registered=_REGISTERED, change="deletes `x`", killers=[_ANOTHER_KILLER, _A_SURVIVOR])]
            ),
            1,
        )
        self.assertEqual(
            self.written.getvalue(),
            f"{_REGISTERED}: deletes `x`; also killed by {_ANOTHER_KILLER}, {_A_SURVIVOR}\n"
            "registrations other tests kill as well: 1\n",
        )

    def report(self, findings: list[_Finding], *arguments: str) -> int:
        """Run the audit over the subject suite, with coverage and the run stood in for, and return its exit code.

        The audit finds what the findings say. The arguments follow the ones naming the subject suite, so they win.
        """
        self.written = io.StringIO()
        self.coverage = Mock()
        self.audited = Mock(return_value=findings)
        subject_suite = ["--start-directory", _SUBJECT_SUITE, "--pattern", "audited_*.py"]
        with (
            patch.object(sys, "argv", ["audit.py", *subject_suite, *arguments]),
            patch("mutation_time.audit.Coverage", Mock(return_value=self.coverage)),
            patch("unittest.TextTestRunner.run"),
            patch("mutation_time.audit._audit", self.audited),
            redirect_stdout(self.written),
        ):
            return main()

    @kills.replace(audit.main, "if loader.errors:", "if False:")
    def test_a_test_module_that_fails_to_import_fails_the_run_unaudited(self):
        """Test that a test module discovery cannot import is reported, and fails the run before any audit."""

        def discover(loader: unittest.TestLoader, *_args: object, **_kwargs: object) -> unittest.TestSuite:
            return loader.loadTestsFromName("tests.no_such_module")

        with patch.object(unittest.TestLoader, "discover", autospec=True, side_effect=discover):
            self.assertEqual(self.report([]), 1)
        self.assertIn("Failed to import test module: no_such_module", self.written.getvalue())
        self.audited.assert_not_called()

    @kills.delete_statement(audit.main, 'sys.stdout.write(f"{error}\\n")')
    def test_a_start_directory_that_is_not_importable_fails_the_run_unaudited(self):
        """Test that a start directory the top-level directory cannot import is reported, and fails the run."""
        # A directory without an `__init__.py`, so it is not a package the top-level directory can import.
        self.assertEqual(self.report([], "--start-directory", "tests/mutation_time/second_root"), 1)
        self.assertIn("Start directory is not importable", self.written.getvalue())
        self.audited.assert_not_called()

    def test_the_registrations_are_audited_against_the_contexts_of_one_run(self):
        """Test that each registration is audited against the contexts the run records, and a clean audit passes."""
        self.assertEqual(self.report([]), 0)
        self.assertEqual(self.written.getvalue(), "registrations other tests kill as well: 0\n")
        self.coverage.set_option.assert_any_call("run:dynamic_context", "test_function")
        registrations, run = self.audited.call_args.args
        self.assertEqual(_registered_tests(registrations), [_OUTER_TEST, _FIRST_TEST, _MIXIN_SHARED_TEST])
        self.coverage.get_data.return_value.contexts_by_lineno.side_effect = lambda path: {1: [f"test of {path}"]}
        self.assertEqual(
            [run.contexts_of(path) for path in ("a.py", "b.py")], [{1: ["test of a.py"]}, {1: ["test of b.py"]}]
        )

    @kills.replace(
        audit._suite_run, "cache(coverage.get_data().contexts_by_lineno)", "coverage.get_data().contexts_by_lineno"
    )
    def test_the_run_asks_coverage_for_the_contexts_of_each_file_once(self):
        """Test that the run asks coverage for the contexts of each file once, however often it is asked for them."""
        self.report([])
        _registrations, run = self.audited.call_args.args
        for path in ("a.py", "b.py", "a.py"):
            run.contexts_of(path)
        contexts_by_lineno = self.coverage.get_data.return_value.contexts_by_lineno
        self.assertEqual(contexts_by_lineno.call_args_list, [call("a.py"), call("b.py")])

    @kills.delete_statement(audit._suite_run, 'coverage.set_option("run:concurrency", ["thread"])')
    def test_the_processes_started_after_the_run_under_coverage_run_without_it(self):
        """Test that the run under coverage measures threads alone, so the processes of the audit run unmeasured."""
        self.report([])
        self.coverage.set_option.assert_any_call("run:concurrency", ["thread"])

    def test_the_tests_under_the_start_directory_alone_are_audited(self):
        """Test that the audit discovers the tests under the start directory, rather than every test."""
        self.report([], "--start-directory", f"{_SUBJECT_SUITE}/inner")
        registrations, run = self.audited.call_args.args
        self.assertEqual(_registered_tests(registrations), [_FIRST_TEST, _MIXIN_SHARED_TEST])
        self.assertEqual(_modules(run), [_FIRST_MODULE, _SECOND_MODULE])

    @kills.replace(audit._discovered, "top_level_dir=arguments.top_level_directory", "top_level_dir=_TOP_LEVEL")
    def test_the_module_names_start_from_the_top_level_directory(self):
        """Test that the audit names the discovered tests from the top-level directory the command line gives."""
        # Discovery puts the top-level directory on the path and imports the modules under the names it gives them.
        with patch.object(sys, "path", list(sys.path)), patch.dict(sys.modules):
            self.report([], "--top-level-directory", "tests/mutation_time")
        registered = _registered_tests(self.audited.call_args.args[0])
        self.assertIn("audit_subject.inner.audited_first.FirstTest.test_own", registered)

    def test_the_test_modules_matching_the_pattern_alone_are_audited(self):
        """Test that the audit discovers the test modules whose file name matches the pattern, rather than every one."""
        self.report([], "--pattern", "audited_first.py")
        registrations, run = self.audited.call_args.args
        self.assertEqual(_registered_tests(registrations), [_FIRST_TEST, _MIXIN_SHARED_TEST])
        self.assertEqual(_modules(run), [_FIRST_MODULE])

    def test_a_test_a_mixin_defines_stands_for_the_test_of_each_class_inheriting_it(self):
        """Test that the context naming a test a mixin defines stands for that test in each class inheriting it."""
        self.report([])
        _registrations, run = self.audited.call_args.args
        expected = [f"{_FIRST_MODULE}.FirstTest.test_shared", f"{_SECOND_MODULE}.SecondTest.test_shared"]
        self.assertEqual(sorted(run.ids_by_context[_MIXIN_SHARED_TEST]), expected)

    @kills.replace(audit.main, "if arguments.exclude else", "if False else", case="the package excluded")
    @kills.replace(
        audit.main,
        '(f"{arguments.exclude}.",)',
        '(f"{arguments.exclude}",)',
        case="a package its name starts with excluded",
    )
    def test_the_registrations_of_the_tests_in_the_excluded_package_alone_are_not_audited(self):
        """Test that the registrations of the tests in the excluded package are left out, and only those."""
        for case, arguments, audited in (
            ("the package excluded", ("--exclude", f"{_SUBJECT_PACKAGE}.inner"), False),
            ("a package its name starts with excluded", ("--exclude", f"{_SUBJECT_PACKAGE}.inn"), True),
        ):
            with self.subTest(case=case):
                self.report([], *arguments)
                registered = _registered_tests(self.audited.call_args.args[0])
                self.assertIn(_OUTER_TEST, registered)
                self.assertEqual(_FIRST_TEST in registered, audited)


def _registered_tests(registrations: Iterable[tuple[str, Mutation]]) -> list[str]:
    """Return the registered tests, sorted."""
    return sorted(test for test, _mutation in registrations)


def _modules(run: _SuiteRun) -> list[str]:
    """Return the modules of the tests the run ran, sorted."""
    return sorted({_module(test) for tests in run.ids_by_context.values() for test in tests})
