"""Unit tests for making a test kill the mutations it is meant to kill."""

import dataclasses
import functools
import imaplib
import importlib
import importlib.machinery
import os
import pickle  # nosec
import sys
import types
import unittest
from typing import Final
from unittest.mock import Mock, call, patch
lazy from collections.abc import Callable

from mutation_time import mutation as mutation_module
from mutation_time.mutation import (
    _CHECKED_TEST,
    _REGISTERED,
    CHECKS_OFF,
    OUTSIDE,
    KillsTestLoader,
    Mutation,
    Outcome,
    Registration,
    _attribute,
    _bind_on_parent,
    _Case,
    _definitions,
    _docstrings,
    _executed_module,
    _fail_unless_killed,
    _failure,
    _fixed_replacements,
    _function_holding,
    _killer,
    _Kills,
    _kills_helper,
    _loaded_test,
    _MutationResult,
    _named,
    _names_bound,
    _names_imported,
    _names_read,
    _node_span,
    _object_named,
    _occurrences,
    _RecordedRun,
    _register_above,
    _registration,
    _reports_of,
    _span,
    _unnamed_cases,
    _unnamed_registrations,
    kills,
    mutated_source,
    registered_mutations,
)

import tests.mutation_time.mutation_subject_package.limit

from . import mutation_subject, mutation_subject_package
from .mutation_subject import (
    FIVE,
    Banner,
    DelegatingDoubler,
    Doubler,
    DoublingError,
    Greeter,
    first,
    is_even,
    is_multiple_of_five,
    is_multiple_of_ten,
    is_multiple_of_three,
    is_multiple_of_twenty,
    is_odd,
    is_positive_even,
    quartered,
    scaled,
)
from .mutation_subject_package import step, tally
from .mutation_subject_package.pace import STEP
from .mutation_subject_package.stride import STRIDE

_EVEN: Final[str] = "number % 2 == 0"
_ODD: Final[str] = "number % 2 != 0"
# The doubler's two methods end on this snippet. So its class holds it twice, and each method holds it once.
_DOUBLING: Final[str] = "value * 2"
_TRIPLING: Final[str] = "value * 3"
_SUBJECT_TEST_NAME: Final[str] = f"{__name__}.IsEvenTest.test_an_even_number"
_TABLE_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_odd_numbers"
_TABLE_THEN_EVEN_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_odd_numbers_then_an_even_one"
_PARAMETERS_TABLE_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_odd_numbers_by_parameters"
# The cases of the `IsEvenTableTest` tables that name each case by a parameter called `case`.
_TABLE_CASES: Final[tuple[_Case, ...]] = tuple(
    _Case(message=None, params={"case": name}, description=f"(case={name!r})") for name in ("three", "five")
)
_UNNAMED_CASE: Final[_Case] = _Case(
    message=None, params={"case": "seven"}, description="(case='seven')"
)  # A case no registration of those tables names.
_EVEN_THEN_TABLE_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_two_then_odd_numbers"
_SHARED_MESSAGE_TABLE_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_odd_numbers_by_a_shared_message"
_TWICE_TABLE_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_odd_numbers_twice"
_NESTED_TABLE_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_odd_numbers_in_groups"
_MESSAGE_TABLE_TEST_NAME: Final[str] = f"{__name__}.IsEvenTableTest.test_odd_numbers_by_message"
# The module-level assignment of the subject that the tests of a mutated assignment change.
_FIVE_ASSIGNMENT: Final[str] = "FIVE: Final[int] = 5"
_SUBJECT_PATH: Final[str] = "tests/mutation_time/mutation_subject.py"
# The directory holding a subject package whose top-level name is not `tests`, and the test of its code.
_SECOND_ROOT: Final[str] = "tests/mutation_time/second_root"
_READING_TEST_NAME: Final[str] = "tests.mutation_time.second_root_subject.ReadingTest.test_the_reading"
_STEP_ASSIGNMENT: Final[str] = "STEP: Final[int] = 1"
_FIVE_TEST_NAME: Final[str] = f"{__name__}.IsMultipleOfFiveTest.test_a_multiple_of_five"
_MULTIPLES_TEST_NAME: Final[str] = f"{__name__}.IsMultipleOfFiveTest.test_multiples_of_five_and_ten"
_DOUBLER_TEST_NAME: Final[str] = f"{__name__}.DoublerTest.test_a_doubled_value"
_ONE_DOUBLED_TEST_NAME: Final[str] = f"{__name__}.DoublerTest.test_one_doubled"
_TWO_DOUBLED_TEST_NAME: Final[str] = f"{__name__}.DoublerTest.test_two_doubled"
_THREE_DOUBLED_TEST_NAME: Final[str] = f"{__name__}.DoublerTest.test_three_doubled"
_ODD_TEST_NAME: Final[str] = f"{__name__}.IsOddTest.test_an_odd_number"
_DELEGATING_TEST_NAME: Final[str] = f"{__name__}.DelegatingDoublerTest.test_a_doubled_value"
_GREETER_TEST_NAME: Final[str] = f"{__name__}.GreeterTest.test_a_greeting"
_SCALED_TEST_NAME: Final[str] = f"{__name__}.ScaledTest.test_a_value_scaled_by_the_defaults"
_INDENTED_BANNER_TEST_NAME: Final[str] = f"{__name__}.BannerTest.test_an_indented_banner"
_FLUSH_LEFT_BANNER_TEST_NAME: Final[str] = f"{__name__}.BannerTest.test_a_flush_left_banner"
_COUNTER_TEST_NAME: Final[str] = f"{__name__}.CounterTest.test_one_step"
_TALLY_TEST_NAME: Final[str] = f"{__name__}.TallyTest.test_the_summary"
_LIMIT_TEST_NAME: Final[str] = f"{__name__}.LimitTest.test_the_value"
_PACE_TEST_NAME: Final[str] = f"{__name__}.PaceTest.test_the_step"
_STRIDE_TEST_NAME: Final[str] = f"{__name__}.StrideTest.test_a_step_and_a_stride"
_QUARTERED_TEST_NAME: Final[str] = f"{__name__}.QuarteredTest.test_a_quarter_by_a_replaced_halving"
# The `IsEvenTest` tests `KillsTest` runs to exercise the decorator: one registers a single mutation, one several,
# one asserts inside a subTest, one has a patch above its decorator, and two stack their registrations, the second
# with a patch between them. `IsEvenPatchedInSetUpTest` gives its decorated test the name of the first.
_DECORATED_TEST: Final[str] = "test_an_odd_number"
# The `IsEvenTest` test that registers a replacement a helper writes. The suite does not run it, since that fails it.
_HELPER_WRITTEN_TEST: Final[str] = "an_odd_number_against_a_replacement_a_helper_writes"
# The `IsEvenTableTest` tests `KillsTest` runs to exercise the checks for what the registrations leave unnamed. The
# suite does not run `_PARTLY_NAMED_TEST` and `_HELPER_WRITTEN_TABLE_TEST` as tests, since a registration fails each.
_PARTLY_NAMED_TEST: Final[str] = "odd_numbers_partly_named_by_a_registration"
_OUTSIDE_NAMED_TEST: Final[str] = "test_odd_numbers_and_two_each_named_by_a_registration"
_HELPER_WRITTEN_TABLE_TEST: Final[str] = "odd_numbers_against_a_replacement_a_helper_writes"
_SEVERAL_MUTATIONS_TEST: Final[str] = "test_an_odd_number_against_several_mutations"
_STACKED_TEST: Final[str] = "test_an_odd_number_against_stacked_registrations"
_STACKED_ACROSS_A_PATCH_TEST: Final[str] = "test_an_odd_number_against_registrations_stacked_across_a_patch"
_SUBTEST_DECORATED_TEST: Final[str] = "test_an_odd_number_in_a_subtest"
_PATCHED_ABOVE_TEST: Final[str] = "test_an_odd_number_patched_above_the_decorator"
_CHANGE: Final[str] = (
    f"replaces `{_EVEN}` with `{_ODD}`"  # How `kills.replace` describes reporting an odd number as even.
)
# A description for the mutations that serve as test data. No assertion reads it.
_ANY_CHANGE: Final[str] = "changes the code"
# Make a mutation serving as test data.
_MUTATION: Final[functools.partial[Mutation]] = functools.partial(Mutation, change=_ANY_CHANGE)
_KILLED: Final[_MutationResult] = _MutationResult(outcome=Outcome.KILLED)
# What checking a mutation shows where a test running the cases `_TABLE_CASES` names kills it.
_KILLED_RUNNING_THE_TABLE: Final[_MutationResult] = _MutationResult(outcome=Outcome.KILLED, cases=_TABLE_CASES)
# Make the result of a mutation that is stale for the reason given.
_STALE: Final[functools.partial[_MutationResult]] = functools.partial(_MutationResult, outcome=Outcome.STALE)
_SURVIVED: Final[_MutationResult] = _MutationResult(outcome=Outcome.SURVIVED)
_ONLY_THREE: Final[str] = "number == 3"
_ONLY_THREE_CHANGE: Final[str] = f"replaces `{_EVEN}` with `{_ONLY_THREE}`"
# A replacement that leaves the subject importable but raises when the test calls it, and the error it raises.
_ERRORING: Final[str] = "nonexistent"
_NAME_ERROR: Final[str] = "NameError: name 'nonexistent' is not defined"
# A replacement that makes deciding whether two is even raise `_NAME_ERROR`, and leaves the other numbers alone.
_TWO_RAISES: Final[str] = f"(number != 2 or {_ERRORING}) and {_EVEN}"
_UNPARSABLE: Final[str] = "number %"  # A replacement that leaves the subject unparsable, so it does not import at all.
_SURVIVING: Final[str] = "number == 2"  # A replacement the test passes against, so nothing it asserts breaks.
_ODD_REPORTED_AS_EVEN: Final[Mutation] = Mutation(anchor=is_even, old=_EVEN, new=_ODD, change=_CHANGE, by_replace=True)
_KILLS_ODD_REPORTED_AS_EVEN: Final[Registration] = kills.replace(anchor=is_even, old=_EVEN, new=_ODD)
_ONLY_THREE_REPORTED_AS_EVEN: Final[Mutation] = Mutation(
    anchor=is_even, old=_EVEN, new=_ONLY_THREE, change=_ONLY_THREE_CHANGE, by_replace=True
)
_KILLS_ONLY_THREE_REPORTED_AS_EVEN: Final[Registration] = kills.replace(is_even, _EVEN, _ONLY_THREE)


# The regressions of the walk over a source's definitions that both an anchor and the anchor check rely on.
def _kills_classes_skipped(case: str | None = None) -> Registration:
    """Return a decorator registering the mutation that makes the walk over the definitions skip classes."""
    return kills.delete_statement(
        _named,
        'yield from _named(node.body, f"{prefix}{node.name}.")',
        case=case,
    )


def _kills_span_stopping_before_the_newline(case: str | None = None) -> Registration:
    """Return a decorator registering the mutation that ends a definition's span before its last newline."""
    return kills.delete(
        _node_span,
        '    if source.startswith("\\n", end):\n        end += 1\n',
        case=case,
    )


class IsEvenTest(unittest.TestCase):
    """Unit tests for deciding whether a number is even, which the tests below use as their targets."""

    def test_an_even_number(self):
        """Test that an even number is even.

        Left undecorated, since checking a mutation runs this test and a decorated one would check a mutation of
        its own while doing so.
        """
        self.assertTrue(is_even(2))

    def test_a_positive_even_number(self):
        """Test that two is positive and even."""
        self.assertTrue(is_positive_even(2))

    @_KILLS_ODD_REPORTED_AS_EVEN
    def test_an_odd_number(self):
        """Test that an odd number is not even."""
        self.assertFalse(is_even(3))

    @kills.replace(is_even, _EVEN, _ODD, case="(number=3)")
    def test_an_odd_number_in_a_subtest(self):
        """Test that an odd number is not even, asserting inside a subTest."""
        with self.subTest(number=3):
            self.assertFalse(is_even(3))

    @_KILLS_ODD_REPORTED_AS_EVEN
    @patch("tests.mutation_time.mutation_subject.is_even")
    def test_an_odd_number_patched_beneath_the_decorator(self, patched_subject: Mock):
        """Test that an odd number is not even, with a patch handing this test a mock from beneath the decorator.

        The patch replaces the subject module's attribute, while the binding this module imported is the one the
        assertion reaches and the one the mutation breaks.
        """
        self.assertIsInstance(patched_subject, Mock)
        self.assertFalse(is_even(3))

    @patch("tests.mutation_time.mutation_subject.is_even")
    @_KILLS_ODD_REPORTED_AS_EVEN
    def test_an_odd_number_patched_above_the_decorator(self, patched_subject: Mock):
        """Test that an odd number is not even, with a patch above the decorator handing this test a mock.

        The patch calls the decorator's wrapper with the mock, so the wrapper has to hand on what it was called
        with rather than only the test case.
        """
        self.assertIsInstance(patched_subject, Mock)
        self.assertFalse(is_even(3))

    @_KILLS_ODD_REPORTED_AS_EVEN
    @_KILLS_ONLY_THREE_REPORTED_AS_EVEN
    def test_an_odd_number_against_several_mutations(self):
        """Test that an odd number is not even, killing each of the mutations its registration holds."""
        self.assertFalse(is_even(3))

    @_KILLS_ODD_REPORTED_AS_EVEN
    @_KILLS_ONLY_THREE_REPORTED_AS_EVEN
    def test_an_odd_number_against_stacked_registrations(self):
        """Test that an odd number is not even, killing the mutations of two registrations stacked on it."""
        self.assertFalse(is_even(3))

    @_KILLS_ODD_REPORTED_AS_EVEN
    @patch("tests.mutation_time.mutation_subject.is_even")
    @_KILLS_ONLY_THREE_REPORTED_AS_EVEN
    def test_an_odd_number_against_registrations_stacked_across_a_patch(self, patched_subject: Mock):
        """Test that an odd number is not even, killing the mutations of two registrations with a patch between."""
        self.assertIsInstance(patched_subject, Mock)
        self.assertFalse(is_even(3))

    @kills.replace(is_even, _EVEN, _ERRORING, raises=_NAME_ERROR)
    def test_an_odd_number_against_a_mutation_that_raises(self):
        """Test that an odd number is not even, killing a mutation by raising the error the mutation declares."""
        self.assertFalse(is_even(3))

    @kills.replace(is_even, _EVEN, "False")
    def an_odd_number_against_a_replacement_a_helper_writes(self):
        """Test that an odd number is not even, replacing the snippet with what `kills.force_false` writes."""
        self.assertFalse(is_even(3))


class IsMultipleOfThreeTest(unittest.TestCase):
    """Unit tests for deciding whether a value is a multiple of three, which an anchored mutation targets."""

    def test_a_multiple_of_three(self):
        """Test that three is a multiple of three."""
        self.assertTrue(is_multiple_of_three(3))


class IsMultipleOfFiveTest(unittest.TestCase):
    """Unit tests for deciding whether a value is a multiple of five, which a mutation of a constant targets."""

    def test_a_multiple_of_five(self):
        """Test that ten is a multiple of five, and seven is not."""
        self.assertTrue(is_multiple_of_five(10))
        self.assertFalse(is_multiple_of_five(7))

    def test_multiples_of_five_and_ten(self):
        """Test that ten is a multiple of five, twenty of ten, and forty of twenty, in a case each."""
        for case, is_multiple, value in (
            ("five", is_multiple_of_five, 10),
            ("ten", is_multiple_of_ten, 20),
            ("twenty", is_multiple_of_twenty, 40),
        ):
            with self.subTest(case=case):
                self.assertTrue(is_multiple(value))


class ScaledTest(unittest.TestCase):
    """Unit tests for scaling a value, whose defaults a mutation can change."""

    def test_a_value_scaled_by_the_defaults(self):
        """Test that two scaled by the default factor and offset is six."""
        self.assertEqual(scaled(2), 6)


class BannerTest(unittest.TestCase):
    """Unit tests for the banner, whose methods hold a string spanning lines."""

    def test_an_indented_banner(self):
        """Test that the indented banner keeps the indentation of its second line."""
        self.assertEqual(Banner().indented(), "first\n        second")

    def test_a_flush_left_banner(self):
        """Test that the flush-left banner starts its second line at the left margin."""
        self.assertEqual(Banner().flush_left(), "first\nsecond")


class GreeterTest(unittest.TestCase):
    """Unit tests for the greeter, whose method's default names a constant of its class."""

    def test_a_greeting(self):
        """Test that the greeting addresses the name with the class's greeting."""
        self.assertEqual(Greeter().greeting("world"), "hello, world")


class DelegatingDoublerTest(unittest.TestCase):
    """Unit tests for the doubler that delegates to the one it extends, whose method's code needs its class."""

    def test_a_doubled_value(self):
        """Test that two doubled is four."""
        self.assertEqual(DelegatingDoubler().doubled(2), 4)


class DoublerTest(unittest.TestCase):
    """Unit tests for the doubler's methods, which an anchored mutation targets."""

    def test_a_doubled_value(self):
        """Test that two doubled is four."""
        self.assertEqual(Doubler().doubled(2), 4)

    def test_a_quadrupled_value(self):
        """Test that two quadrupled is eight."""
        self.assertEqual(Doubler().quadrupled(2), 8)

    def test_one_doubled(self):
        """Test that one doubled is two."""
        self.assertEqual(Doubler().one_doubled, 2)

    def test_two_doubled(self):
        """Test that two doubled is four."""
        self.assertEqual(Doubler.two_doubled(), 4)

    def test_three_doubled(self):
        """Test that three doubled is six."""
        self.assertEqual(Doubler().three_doubled, 6)


class CounterTest(unittest.TestCase):
    """Unit tests for the counter of a package, which this module reaches as an attribute of the package's parent."""

    def test_one_step(self):
        """Test that the count after one step is one."""
        self.assertEqual(mutation_subject_package.Counter().count(), 1)


class TallyTest(unittest.TestCase):
    """Unit tests for a tally, whose summary a module that imports the tally's module back writes."""

    def test_the_summary(self):
        """Test that the summary of a tally names its start."""
        self.assertEqual(tally.Tally().summary(), "starts at 0")


class LimitTest(unittest.TestCase):
    """Unit tests for a limit, which this module reaches by the dotted name of the limit's module."""

    def test_the_value(self):
        """Test that the limit is ten."""
        self.assertEqual(tests.mutation_time.mutation_subject_package.limit.Limit.value, 10)


class PaceTest(unittest.TestCase):
    """Unit tests for a pace, whose step equals the counter's step without being imported from it."""

    def test_the_step(self):
        """Test that the step of a pace is one."""
        self.assertEqual(STEP, 1)


class StrideTest(unittest.TestCase):
    """Unit tests for a step and the stride another module computes from it, which a mutation of the step targets."""

    def test_a_step_and_a_stride(self):
        """Test that the count after one step is one and the stride is two, in a case each."""
        for case, value, expected in (("step", mutation_subject_package.Counter().count(), 1), ("stride", STRIDE, 2)):
            with self.subTest(case=case):
                self.assertEqual(value, expected)


class QuarteredTest(unittest.TestCase):
    """Unit tests for quartering a value, with the halving it calls replaced by a patch of its module."""

    def test_a_quarter_by_a_replaced_halving(self):
        """Test that ten quartered by a halving that subtracts one instead is eight."""
        with patch.object(mutation_subject, "_halved", lambda value: value - 1):
            self.assertEqual(quartered(10), 8)


class CheckTest(unittest.TestCase):
    """Unit tests for checking a test against the mutation it is meant to kill."""

    @_kills_span_stopping_before_the_newline()
    def test_a_mutation_anchored_to_a_function_is_applied_inside_it(self):
        """Test that a mutation anchored to a function is applied to it, up to the newline after its last line."""
        self.assertEqual(_checked(_MUTATION(anchor=is_even, old=_EVEN, new=_ODD), _SUBJECT_TEST_NAME), (_KILLED, 0))
        self.assertEqual(
            _MUTATION(anchor=is_even, old=f"{_EVEN}\n", new=f"{_ODD}\n").check(_SUBJECT_TEST_NAME), _KILLED
        )

    @_kills_classes_skipped()
    @kills.append(_span, "(qualified_name", '.split(".")[-1]')
    def test_a_mutation_anchored_to_a_method_is_applied_inside_it(self):
        """Test that a mutation anchored to a method is applied to it, though its class holds the snippet twice."""
        ambiguous = _STALE(reason="the snippet occurs 2 times rather than once")
        whole_file = _MUTATION(anchor=mutation_subject, old=_DOUBLING, new=_TRIPLING)
        self.assertEqual(whole_file.check(_DOUBLER_TEST_NAME), ambiguous)
        anchored = _MUTATION(anchor=Doubler.doubled, old=_DOUBLING, new=_TRIPLING)
        self.assertEqual(_checked(anchored, _DOUBLER_TEST_NAME), (_KILLED, 0))

    @kills.delete(
        Mutation._unwrapped,
        'cast("_Function", self.anchor.fget) if isinstance(self.anchor, property) else ',
        raises="AttributeError: 'property' object has no attribute '__module__'. "
        "Did you mean '.__reduce__' instead of '.__module__'?",
    )
    def test_a_mutation_anchored_to_a_property_is_applied_inside_its_getter(self):
        """Test that a mutation anchored to a property reaches the getter, which is what carries its names."""
        mutation = _MUTATION(anchor=Doubler.one_doubled, old="self.doubled(1)", new="self.doubled(2)")
        self.assertEqual(_checked(mutation, _ONE_DOUBLED_TEST_NAME), (_KILLED, 0))

    @kills.replace(
        Mutation._unwrapped,
        'return cast("_Function", self.anchor.func)',
        "return self.anchor",
        raises="AttributeError: 'cached_property' object has no attribute '__qualname__'. "
        "Did you mean '.__set_name__' instead of '.__qualname__'?",
    )
    def test_a_mutation_anchored_to_a_cached_property_is_applied_inside_its_function(self):
        """Test that a mutation anchored to a cached property reaches its function, which is what carries its names."""
        mutation = _MUTATION(anchor=Doubler.three_doubled, old="self.doubled(3)", new="self.doubled(4)")
        self.assertEqual(_checked(mutation, _THREE_DOUBLED_TEST_NAME), (_KILLED, 0))

    @kills.delete(_named, "ast.ClassDef, ")
    def test_a_mutation_anchored_to_a_class_is_applied_inside_it(self):
        """Test that a mutation anchored to a class is applied to a snippet in its body, outside its methods."""
        self.assertEqual(_MUTATION(anchor=Greeter, old='"hello"', new='"hi"').check(_DOUBLER_TEST_NAME), _SURVIVED)

    def test_a_mutation_anchored_to_a_function_is_checked_without_executing_its_module_afresh(self):
        """Test that a mutation of a classmethod, cached function, or default kills its test in the loaded module."""
        is_odd(3)  # A check must not serve this cached answer to the test of the mutated function.
        classmethod_mutation = _MUTATION(anchor=Doubler.two_doubled, old="cls().doubled(2)", new="cls().doubled(3)")
        cached_function_mutation = _MUTATION(anchor=is_odd, old=_ODD, new=_EVEN)
        default_value_mutation = _MUTATION(anchor=scaled, old="factor: int = 3", new="factor: int = 4")
        keyword_only_default_value_mutation = _MUTATION(anchor=scaled, old="offset: int = 0", new="offset: int = 1")
        cases = (
            ("classmethod", classmethod_mutation, _TWO_DOUBLED_TEST_NAME),
            ("cached function", cached_function_mutation, _ODD_TEST_NAME),
            ("a default", default_value_mutation, _SCALED_TEST_NAME),
            ("a keyword-only default", keyword_only_default_value_mutation, _SCALED_TEST_NAME),
        )
        for case, mutation, test_name in cases:
            with self.subTest(case):
                self.assertEqual(_checked(mutation, test_name), (_KILLED, 0))

    @kills.replace(Mutation._mutated_bindings, '_occurrences(source, "", self.old)[0]', "source.index(self.old)")
    @kills.delete_statement(Mutation._run_test_with_names_bound, "delattr(holder, name)")
    def test_a_mutation_of_a_module_level_assignment_is_checked_without_executing_its_module_afresh(self):
        """Test that a mutation of a module-level assignment kills its test in the loaded module, then restores it.

        A docstring above the assignment repeats it. The module gets its name back afterwards, and loses the name only
        the mutated assignment binds.
        """
        mutation = _MUTATION(anchor=mutation_subject, old=_FIVE_ASSIGNMENT, new="FIVE = _SIX = 4")
        self.assertEqual(_checked(mutation, _FIVE_TEST_NAME), (_KILLED, 0))
        self.assertEqual(FIVE, 5)
        self.assertFalse(hasattr(mutation_subject, "_SIX"))

    @kills.force_false(_names_bound, "isinstance(statement, ast.AnnAssign) and statement.value is not None")
    def test_a_mutation_of_an_annotated_assignment_is_checked_without_executing_its_module_afresh(self):
        """Test that a mutation of an annotated module-level assignment kills its test in the loaded module."""
        mutation = _MUTATION(anchor=mutation_subject, old=_FIVE_ASSIGNMENT, new="FIVE: Final[int] = 4")
        self.assertEqual(_checked(mutation, _FIVE_TEST_NAME), (_KILLED, 0))
        self.assertEqual(FIVE, 5)

    @kills.force_false(Mutation._mutated_bindings, "swapped & _names_read(later)")
    def test_a_name_computed_from_a_mutated_assignment_is_computed_again_without_executing_its_module_afresh(self):
        """Test that a name a later assignment computes from the mutated one is computed again, then restored."""
        mutation = _MUTATION(anchor=mutation_subject, old=_FIVE_ASSIGNMENT, new="FIVE: Final[int] = 4", case="ten")
        result, executed = _checked(mutation, _MULTIPLES_TEST_NAME)
        self.assertEqual((result.outcome, executed), (Outcome.KILLED, 0))
        self.assertTrue(is_multiple_of_ten(20))

    @kills.delete_statement(Mutation._mutated_bindings, "swapped |= set(_names_bound(later) or ())")
    def test_a_name_computed_from_a_computed_name_is_computed_again_without_executing_its_module_afresh(self):
        """Test that a name computed from a name computed from the mutated assignment is computed again as well."""
        mutation = _MUTATION(anchor=mutation_subject, old=_FIVE_ASSIGNMENT, new="FIVE: Final[int] = 4", case="twenty")
        result, executed = _checked(mutation, _MULTIPLES_TEST_NAME)
        self.assertEqual((result.outcome, executed), (Outcome.KILLED, 0))

    @kills.force_false(
        Mutation._run_test_with_names_bound, "isinstance(holder, types.ModuleType) and holder is not module"
    )
    def test_a_mutation_of_an_assignment_another_module_imports_is_checked_without_executing_its_module_afresh(self):
        """Test that a mutated assignment kills a test reaching it through an importing module, restoring its value."""
        mutation = _MUTATION(anchor=step, old=_STEP_ASSIGNMENT, new="STEP: Final[int] = 2")
        self.assertEqual(_checked(mutation, _COUNTER_TEST_NAME), (_KILLED, 0))
        self.assertEqual(mutation_subject_package.STEP, 1)

    @kills.delete(Mutation._run_test_with_names_bound, " in _names_imported(holder)")
    def test_a_mutation_of_an_assignment_leaves_a_module_defining_an_equal_value_of_its_own_as_it_is(self):
        """Test that a mutated assignment is not bound in a module that defines the same name and value itself."""
        mutation = _MUTATION(anchor=step, old=_STEP_ASSIGNMENT, new="STEP: Final[int] = 2")
        self.assertEqual(_checked(mutation, _PACE_TEST_NAME), (_SURVIVED, 1))

    @kills.force_false(_names_bound, "isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef)")
    def test_a_mutation_of_a_function_with_its_decorator_is_checked_without_executing_its_module_afresh(self):
        """Test that a module anchor's mutation of a function and its decorator kills its test in the loaded module."""
        definition = (
            "@cache\ndef is_odd(number: int) -> bool:\n"
            '    """Return whether the number is odd, remembering each answer."""\n'
            "    return "
        )
        mutation = _MUTATION(anchor=mutation_subject, old=f"{definition}{_ODD}", new=f"{definition}{_EVEN}")
        self.assertEqual(_checked(mutation, _ODD_TEST_NAME), (_KILLED, 0))
        self.assertTrue(mutation_subject.is_odd(5))

    @kills.replace(Mutation._mutated_bindings, "= self._module.__dict__", "= dict(self._module.__dict__)")
    def test_a_function_a_module_anchor_swaps_in_reads_the_globals_of_its_module(self):
        """Test that a module anchor's mutation swaps in a function calling what the test patched on its module."""
        mutation = _MUTATION(
            anchor=mutation_subject,
            old="return _halved(_halved(value))\n\n\ndef _halved(",
            new="return _halved(_halved(value))\n\n\n\ndef _halved(",
        )
        self.assertEqual(_checked(mutation, _QUARTERED_TEST_NAME), (_SURVIVED, 1))

    @kills.force_false(_names_bound, "isinstance(statement, ast.ImportFrom)")
    @kills.delete(_names_bound, "alias.asname or ", raises="KeyError: 'FIVE'")
    @kills.delete(_names_read, "node.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else ")
    def test_a_mutation_of_an_import_is_checked_without_executing_its_module_afresh(self):
        """Test that a module anchor's mutation of an import kills its test in the loaded module, then restores it."""
        mutation = _MUTATION(
            anchor=mutation_subject_package,
            old="from .step import STEP",
            new="from ..mutation_subject import FIVE as STEP",
        )
        self.assertEqual(_checked(mutation, _COUNTER_TEST_NAME), (_KILLED, 0))
        self.assertEqual(mutation_subject_package.STEP, 1)

    @kills.force_false(_names_bound, '"*" in imported')
    def test_a_mutation_to_a_star_import_executes_its_module_afresh(self):
        """Test that a mutation to an import of every name is checked afresh, and leaves the module's names alone."""
        mutation = _MUTATION(anchor=mutation_subject_package, old="from .step import STEP", new="from .step import *")
        self.assertEqual(_checked(mutation, _COUNTER_TEST_NAME), (_SURVIVED, 1))
        self.assertFalse(hasattr(mutation_subject_package, "Final"))

    @kills.force_true(Mutation._run_test, "self._failed_in(result)", case="leaves its test passing")
    @kills.replace(
        Mutation._mutated_bindings,
        "SyntaxError",
        "ValueError",
        raises="SyntaxError: '(' was never closed",
        case="does not parse",
    )
    @kills.replace(
        Mutation._mutated_bindings,
        "Exception",
        "NameError",
        raises="ZeroDivisionError: division by zero",
        case="raises",
    )
    def test_a_mutation_of_an_assignment_the_loaded_module_cannot_judge_is_checked_afresh(self):
        """Test that a mutated assignment that does not parse, raises, or leaves its test passing is checked afresh."""
        for case, new, outcome in (
            ("does not parse", "FIVE: Final[int] = (5", Outcome.BROKEN),
            ("raises", "FIVE: Final[int] = 5 // 0", Outcome.BROKEN),
            ("leaves its test passing", "FIVE: Final[int] = 4 + 1", Outcome.SURVIVED),
        ):
            with self.subTest(case):
                mutation = _MUTATION(anchor=mutation_subject, old=_FIVE_ASSIGNMENT, new=new)
                result, executed = _checked(mutation, _FIVE_TEST_NAME)
                self.assertEqual((result.outcome, executed), (outcome, 1))

    @kills.replace(
        Mutation._failed_in, "return bool(failures)", "return bool(run.failures)", case="a case that passes in place"
    )
    @kills.force_true(Mutation._failed_in, "False", case="a case missing from the test")
    def test_a_mutation_of_an_assignment_naming_a_case_it_passes_in_place_is_checked_afresh(self):
        """Test that a mutated assignment is checked afresh where the case it names passes, or is missing, in place."""
        for case, named, outcome in (
            ("a case that passes in place", "stride", Outcome.KILLED),
            ("a case missing from the test", "leap", Outcome.STALE),
        ):
            with self.subTest(case):
                mutation = _MUTATION(anchor=step, old=_STEP_ASSIGNMENT, new="STEP: Final[int] = 2", case=named)
                result, executed = _checked(mutation, _STRIDE_TEST_NAME)
                self.assertEqual((result.outcome, executed), (outcome, 1))

    def test_a_mutation_leaves_a_string_spanning_the_methods_lines_as_it_is(self):
        """Test that a mutation of a method holding a string spanning lines changes nothing in the string."""
        cases = (
            ("indented", Banner.indented, "indented as the body is", _INDENTED_BANNER_TEST_NAME),
            ("at the left margin", Banner.flush_left, "flush left", _FLUSH_LEFT_BANNER_TEST_NAME),
        )
        for case, method, remark, test_name in cases:
            with self.subTest(case):
                mutation = _MUTATION(anchor=method, old=remark, new=f"{remark}, reworded")
                self.assertEqual(_checked(mutation, test_name), (_SURVIVED, 0))

    def test_a_mutation_of_a_method_whose_definition_needs_its_class_executes_its_module_afresh(self):
        """Test that a mutation of a method whose definition needs its class executes its module afresh."""
        method_calling_super_mutation = _MUTATION(
            anchor=DelegatingDoubler.doubled, old="super().doubled(value * 1)", new="super().doubled(value + 1)"
        )
        default_mutation = _MUTATION(anchor=Greeter.greeting, old="{greeting}, {name}", new="{greeting}; {name}")
        cases = (
            ("a method calling super()", method_calling_super_mutation, _DELEGATING_TEST_NAME),
            ("a default naming a class constant", default_mutation, _GREETER_TEST_NAME),
        )
        for case, mutation, test_name in cases:
            with self.subTest(case):
                self.assertEqual(_checked(mutation, test_name), (_KILLED, 1))

    def test_a_mutation_of_a_package_importing_its_own_submodule_is_killed(self):
        """Test that a mutation of a package whose module imports a submodule of its own reaches the test it breaks."""
        mutation = _MUTATION(anchor=mutation_subject_package, old="start = 0", new="start = 1")
        self.assertEqual(_checked(mutation, _COUNTER_TEST_NAME), (_KILLED, 1))

    @kills.swap(
        _executed_module,
        "sys.modules[module.__name__] = executed",
        "\n    ",
        "try:\n"
        '        exec(compile(source, executed.__file__ or "", "exec"), executed.__dict__)  # noqa: S102 # nosec\n'
        "    except Exception as error:\n"
        "        raise _SourceError(_reason(error)) from error",
    )
    def test_a_mutation_of_a_module_that_a_module_it_imports_imports_back_is_killed(self):
        """Test that a mutation reaches the test it breaks through a module that imports the mutated module back."""
        mutation = _MUTATION(anchor=tally, old="start = 0", new="start = 1")
        self.assertEqual(_checked(mutation, _TALLY_TEST_NAME), (_KILLED, 1))

    @kills.delete(_bind_on_parent, "setattr(package, child, module)")
    def test_a_mutation_of_a_module_the_test_reaches_by_its_dotted_name_is_killed(self):
        """Test that a mutation reaches the test it breaks where the test names the mutated module by a dotted name."""
        anchor = tests.mutation_time.mutation_subject_package.limit
        mutation = _MUTATION(anchor=anchor, old="value = 10", new="value = 11")
        self.assertEqual(_checked(mutation, _LIMIT_TEST_NAME), (_KILLED, 1))

    def test_a_mutation_of_the_module_holding_the_test_is_killed(self):
        """Test that a mutation reaches the test it breaks where the mutated module holds that test."""
        mutation = _MUTATION(anchor=IsOddTest, old="is_odd(3)", new="is_odd(4)")
        self.assertEqual(_checked(mutation, _ODD_TEST_NAME), (_KILLED, 1))

    @kills.force_false(_bind_on_parent, "not parent")
    def test_a_mutation_of_a_top_level_package_is_checked_afresh(self):
        """Test that a mutation of a package without a parent is checked afresh, with nothing to bind it on."""
        with patch.object(sys, "path", [_SECOND_ROOT, *sys.path]):
            mutation = _MUTATION(anchor=importlib.import_module("mutation_subject_root"), old='"bar"', new='"psi"')
            self.assertEqual(_checked(mutation, _SUBJECT_TEST_NAME), (_SURVIVED, 1))

    @kills.replace(Mutation._mutated_function, "defined.get(", "(vars(self._module) | defined).get(")
    def test_a_mutation_renaming_its_function_executes_its_module_afresh(self):
        """Test that a mutation renaming the function it is anchored to executes its module afresh, the name gone."""
        result, executed = _checked(
            _MUTATION(anchor=is_even, old="def is_even(", new="def is_even_renamed("), _SUBJECT_TEST_NAME
        )
        self.assertEqual((result.outcome, executed), (Outcome.BROKEN, 1))

    @kills.append(Mutation.check, "not failures and not errors", " and not self.raises")
    def test_a_test_that_passes_against_the_mutation(self):
        """Test that a mutation the registered test passes against is reported as survived, its declared error aside."""
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=_SURVIVING, raises=_NAME_ERROR)
        self.assertEqual(mutation.check(_SUBJECT_TEST_NAME), _SURVIVED)

    @kills.force_true(_RecordedRun.reports, "name is None", case="naming a case that passes")
    @kills.force_false(_reports_of, "case.is_named(name)", case="naming the case that fails")
    @kills.delete(Mutation.check, ", cases=tuple(run.cases)", case="naming the case that raises")
    @kills.replace(_RecordedRun.reports, "_reports_of(self.failures, name)", "[]", case="naming the case that fails")
    @kills.replace(_RecordedRun.reports, "_reports_of(self.errors, name)", "[]", case="naming the case that raises")
    @kills.replace(
        _reports_of,
        "if (case := _case_of(test)) and case.is_named(name)",
        "if not (case := _case_of(test)) or case.is_named(name)",
        case="naming a case that passes",
    )
    @kills.append(
        Mutation.check,
        "not self._declares(raised := errors[0][1])",
        " and self.case is None",
        case="naming a case raising an undeclared error",
    )
    @kills.replace(
        Mutation.check,
        "if errors and",
        "if run.errors and",
        raises="IndexError: list index out of range",
        case="naming the case that fails",
    )
    @kills.delete(Mutation.check, " and not errors", case="naming the case that raises")
    def test_a_mutation_naming_a_case_is_judged_by_that_case_alone(self):
        """Test that a mutation naming a case is judged on that case, whatever the others or the test itself report."""
        three_raises = f"(number != 3 or {_ERRORING}) and {_EVEN}"
        three_raises_and_five_fails = f"(number != 3 or 1 // 0) and (number == 5 or {_EVEN})"
        both_raise = f"(number != 3 or {_ERRORING}) and (number != 5 or 1 // 0) and {_EVEN}"
        broken = _MutationResult(outcome=Outcome.BROKEN, reason="ZeroDivisionError: division by zero")
        for case, named, new, raises, result in (
            ("naming a case that passes", "five", _ONLY_THREE, "", _SURVIVED),
            ("naming the case that raises", "three", three_raises, _NAME_ERROR, _KILLED_RUNNING_THE_TABLE),
            ("naming the case that fails", "five", three_raises_and_five_fails, "", _KILLED_RUNNING_THE_TABLE),
            ("naming a case raising an undeclared error", "five", both_raise, _NAME_ERROR, broken),
        ):
            with self.subTest(case):
                mutation = _MUTATION(anchor=is_even, old=_EVEN, new=new, raises=raises, case=named)
                self.assertEqual(mutation.check(_TABLE_THEN_EVEN_TEST_NAME), result)

    @kills.replace(_Case.is_named, "(self.message, self.description)", "(self.description,)")
    def test_a_mutation_naming_a_case_by_its_message(self):
        """Test that a mutation names a case by its message, as `subTest("five")` gives one, and that case alone."""
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=_ONLY_THREE, case="five")
        self.assertEqual(mutation.check(_MESSAGE_TABLE_TEST_NAME), _SURVIVED)

    @kills.force_false(_RecordedRun.addSubTest, "any(params.maps[0] is group for group in self._groups)")
    def test_a_mutation_naming_a_case_of_a_nested_table(self):
        """Test that a mutation names a case of a nested table, whose cases leave out the groups that hold them."""
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=_ONLY_THREE, case="(number=3)")
        nested_cases = tuple(
            _Case(message=None, params={"number": number}, description=f"(number={number})") for number in (3, 5)
        )
        expected_result = _MutationResult(outcome=Outcome.KILLED, cases=nested_cases)
        self.assertEqual(mutation.check(_NESTED_TABLE_TEST_NAME), expected_result)

    @kills.replace(
        _RecordedRun.cases_named,
        "len({case.description for case in self.cases if case.is_named(name)})",
        "len([case.description for case in self.cases if case.is_named(name)])",
    )
    def test_a_mutation_naming_a_case_the_test_runs_twice(self):
        """Test that a mutation naming a case the test runs twice is judged on that case, as on one it runs once."""
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=_ONLY_THREE, case="five")
        self.assertEqual(mutation.check(_TWICE_TABLE_TEST_NAME), _SURVIVED)

    @kills.delete(_Case.is_named, " self.description")
    def test_a_mutation_naming_a_case_by_its_description(self):
        """Test that a mutation names a case of several parameters by its description, as a report prints it."""
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=_ONLY_THREE, case="(number=5, parity='odd')")
        self.assertEqual(mutation.check(_PARAMETERS_TABLE_TEST_NAME), _SURVIVED)

    @kills.force_false(Mutation._reports, "outside_failures or outside_errors", case="raising before the table")
    @kills.replace(
        Mutation._reports, "(outside_failures or outside_errors)", "outside_errors", case="failing before the table"
    )
    @kills.replace(
        Mutation._reports,
        "(outside_failures or outside_errors)",
        "outside_failures",
        case="raising before the table",
    )
    def test_a_mutation_naming_a_case_the_test_does_not_reach_is_judged_on_what_stopped_the_test(self):
        """Test that a mutation naming a case is judged on what kept the test from reaching the case."""
        for case, new, raises in (
            ("raising before the table", _TWO_RAISES, _NAME_ERROR),
            ("failing before the table", _ODD, ""),
        ):
            with self.subTest(case):
                mutation = _MUTATION(anchor=is_even, old=_EVEN, new=new, raises=raises, case="five")
                self.assertEqual(mutation.check(_EVEN_THEN_TABLE_TEST_NAME), _KILLED)

    @kills.force_false(_reports_of, "name is OUTSIDE", case="failing after the table")
    @kills.force_true(_reports_of, "_case_of(test) is None", case="failing in a case alone")
    def test_a_mutation_naming_what_the_test_checks_outside_its_table(self):
        """Test that a mutation naming what a test checks outside its table is judged on that, whatever its cases do."""
        for case, test_name, result in (
            ("failing after the table", _TABLE_THEN_EVEN_TEST_NAME, _KILLED_RUNNING_THE_TABLE),
            ("failing in a case alone", _TABLE_TEST_NAME, _SURVIVED),
        ):
            with self.subTest(case):
                mutation = _MUTATION(anchor=is_even, old=_EVEN, new=_ONLY_THREE, case=OUTSIDE)
                self.assertEqual(mutation.check(test_name), result)

    @kills.replace(Mutation._reports, "if count:", "if count or run.cases:", case="missing case")
    @kills.replace(
        Mutation._reports,
        "if not isinstance(self.case, str):",
        "if not isinstance(self.case, str) or not run.cases:",
        case="no table",
    )
    @kills.force_false(Mutation._reports, "count > 1", case="repeated name")
    @kills.delete(Mutation._reports, "not run.cases and ", case="missing case and error")
    @kills.replace(
        _Case.is_named,
        "list(self.params.values()) == [name]",
        "name in self.params.values()",
        case="missing case",
    )
    def test_a_mutation_naming_no_single_case_of_the_test_is_stale(self):
        """Test that a mutation naming a case the test does not have, or has twice, is reported as stale."""
        for case, (named, test_name, new, raises, reason) in (
            (
                "missing case",
                ("odd", _PARAMETERS_TABLE_TEST_NAME, _ODD, "", "the test has no case named 'odd'"),
            ),
            (
                "no table",
                ("three", _SUBJECT_TEST_NAME, _SURVIVING, "", "the test has no case named 'three'"),
            ),
            (
                "repeated name",
                ("odd", _SHARED_MESSAGE_TABLE_TEST_NAME, _ODD, "", "the test has 2 cases named 'odd'"),
            ),
            (
                "missing case and error",
                ("sevne", _TABLE_THEN_EVEN_TEST_NAME, _TWO_RAISES, _NAME_ERROR, "the test has no case named 'sevne'"),
            ),
        ):
            with self.subTest(case):
                mutation = _MUTATION(anchor=is_even, old=_EVEN, new=new, raises=raises, case=named)
                self.assertEqual(mutation.check(test_name), _STALE(reason=reason))

    @kills.delete(Mutation._purge, "_root(self._module.__name__), ")
    def test_a_mutation_whose_file_and_test_are_in_different_packages(self):
        """Test that the package of the mutated file is purged as well as the package of its test.

        The module between the two is imported first, being the one that holds a binding to the mutated class.
        """
        with patch.object(sys, "path", [_SECOND_ROOT, *sys.path]):
            importlib.import_module("mutation_subject_root.reading")
            gauge = importlib.import_module("mutation_subject_root.gauge")
            mutation = _MUTATION(anchor=gauge.Gauge, old="value = 10", new="value = 11")
            self.assertEqual(mutation.check(_READING_TEST_NAME), _KILLED)

    @kills.replace(
        _loaded_test,
        "Exception",
        "SyntaxError",
        raises="AttributeError: 'function' object has no attribute '_registered_mutations'",
        case="the test module raises when imported",
    )
    @kills.delete(_loaded_test, "_reason(error)", case="the test module raises when imported")
    @kills.delete(_bind_on_parent, "_reason(error)", case="the parent package raises when imported")
    @kills.replace(
        _executed_module,
        "Exception",
        "ArithmeticError",
        raises="SyntaxError: invalid syntax",
        case="the mutated source does not import",
    )
    @kills.replace(
        _executed_module,
        "Exception",
        "SyntaxError",
        raises="ZeroDivisionError: division by zero",
        case="the mutated definition raises when executed",
    )
    def test_a_mutation_that_cannot_be_judged_is_reported_as_broken(self):
        """Test that a mutation the check could not judge is reported as broken rather than as survived."""
        deletes_the_registration = _MUTATION(
            anchor=_registration,
            old="setattr(wrapper, _REGISTERED, (mutation,))",
            new="delattr(wrapper, _REGISTERED)",
        )
        makes_unparsable = _MUTATION(anchor=is_even, old=_EVEN, new=_UNPARSABLE)
        raises = _MUTATION(anchor=is_even, old="number: int)", new="number: int = 1 // 0)")
        raises_on_import = _MUTATION(anchor=step, old=_STEP_ASSIGNMENT, new="STEPS: Final[int] = 1")
        for case, mutation, error in (
            ("the mutated source does not import", makes_unparsable, "SyntaxError"),
            ("the mutated definition raises when executed", raises, "ZeroDivisionError"),
            ("the test module raises when imported", deletes_the_registration, "AttributeError"),
            ("the parent package raises when imported", raises_on_import, "ImportError"),
        ):
            with self.subTest(case=case):
                result = mutation.check(_SUBJECT_TEST_NAME)
                self.assertEqual(result.outcome, Outcome.BROKEN)
                self.assertIn(error, result.reason)

    @kills.prepend(
        Mutation.check, "Outcome.BROKEN, reason=str(error))", "Outcome.KILLED if str(error) == self.raises else "
    )
    def test_a_source_that_does_not_import_though_its_error_is_declared(self):
        """Test that a mutation whose source does not import is reported as broken though it declares that error."""
        reported = _MUTATION(anchor=is_even, old=_EVEN, new=_UNPARSABLE).check(_SUBJECT_TEST_NAME).reason
        declaring = _MUTATION(anchor=is_even, old=_EVEN, new=_UNPARSABLE, raises=reported)
        self.assertEqual(declaring.check(_SUBJECT_TEST_NAME), _MutationResult(outcome=Outcome.BROKEN, reason=reported))

    @kills.append(_RecordedRun._exc_info_to_string, ".strip()", ".splitlines()[-1]")
    def test_a_test_that_raises_an_error_declared_by_its_last_line_alone(self):
        """Test that a mutation declaring only the last line of the error is reported as broken, naming the error."""
        raising = f"exec({r"raise ValueError('first line\nsecond line')"!r})"
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=raising, raises="second line")
        expected_result = _MutationResult(outcome=Outcome.BROKEN, reason="ValueError: first line\nsecond line")
        self.assertEqual(mutation.check(_SUBJECT_TEST_NAME), expected_result)

    @kills.delete(Mutation._declares, ".strip()")
    def test_a_test_that_raises_an_error_declared_with_the_newline_its_message_ends_in(self):
        """Test that a mutation declaring an error with the newline its message ends in is reported as killed."""
        raising = f"exec({r"raise ValueError('the message\n')"!r})"
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=raising, raises="ValueError: the message\n")
        self.assertEqual(mutation.check(_SUBJECT_TEST_NAME), _KILLED)

    @kills.delete(Mutation._declares, '.partition(":")[0]', case="an error of the type")
    @kills.prepend(Mutation._declares, "partition", "r", case="an error of the type without a message")
    @kills.replace(Mutation._declares, 'partition(":")[0] == (', "startswith(", case="an error of a subclass")
    @kills.replace(Mutation._declares, "__qualname__", "__name__", case="an error of a nested type")
    @kills.replace(
        Mutation._declares,
        "[0] == (",
        "[0].endswith(",
        case="an error of another module's type of the same name",
    )
    @kills.delete(Mutation._declares, ', "__main__"', case="an error of a type the main module defines")
    def test_a_test_that_raises_an_error_declared_by_its_type(self):
        """Test that a mutation declaring a type is killed by an error of exactly that type, whatever its message."""
        main_error = type("LocalError", (Exception,), {"__module__": "__main__"})
        main_statement = "raise type('LocalError', (Exception,), {'__module__': '__main__'})"
        other_statement = "raise type('ValueError', (Exception,), {'__module__': 'other'})"
        for case, statement, raises, outcome in (
            ("an error of the type", "raise ValueError('the message')", ValueError, Outcome.KILLED),
            ("an error of the type without a message", "raise ValueError", ValueError, Outcome.KILLED),
            ("an error of a subclass", "raise ExceptionGroup('the group', [ValueError()])", Exception, Outcome.BROKEN),
            (
                "an error of a nested type",
                "import imaplib; raise imaplib.IMAP4.error",
                imaplib.IMAP4.error,
                Outcome.KILLED,
            ),
            ("an error of another module's type of the same name", other_statement, ValueError, Outcome.BROKEN),
            ("an error of a type the main module defines", main_statement, main_error, Outcome.KILLED),
        ):
            with self.subTest(case=case):
                mutation = _MUTATION(anchor=is_even, old=_EVEN, new=f"exec({statement!r})", raises=raises)
                self.assertEqual(mutation.check(_SUBJECT_TEST_NAME).outcome, outcome)

    @kills.force_true(Mutation._declares, 'module in ("builtins", "__main__")')
    def test_a_test_that_raises_an_error_of_a_type_the_mutated_module_defines(self):
        """Test that a declared type matches the type of the same name that the module executed afresh defines."""
        mutation = _MUTATION(
            anchor=Doubler, old="return self.doubled(1)", new="raise DoublingError", raises=DoublingError
        )
        self.assertEqual(_checked(mutation, _ONE_DOUBLED_TEST_NAME), (_KILLED, 1))

    @kills.delete_statement(_RecordedRun._exc_info_to_string, "error.__notes__ = None", case="a note")
    @kills.append(
        _RecordedRun._exc_info_to_string, "format_exception_only(", "show_group=True", case="an exception group"
    )
    @kills.replace(_RecordedRun._exc_info_to_string, "[-1]", "[0]", case="a syntax error")
    @kills.replace(_RecordedRun._exc_info_to_string, ".strip()", "[:-1]", case="a message ending in a newline")
    def test_an_error_is_named_by_its_type_and_message(self):
        """Test that the reason of a broken mutation leaves out what Python prints around the type and message."""
        noted = "error = ValueError('the message'); error.add_note('the note'); raise error"
        for case, statements, reason in (
            ("a note", noted, "ValueError: the message"),
            (
                "an exception group",
                "raise ExceptionGroup('the group', [ValueError('a member')])",
                "ExceptionGroup: the group (1 sub-exception)",
            ),
            ("a syntax error", _UNPARSABLE, "SyntaxError: invalid syntax"),
            ("a message ending in a newline", r"raise ValueError('the message\n')", "ValueError: the message"),
        ):
            with self.subTest(case=case):
                mutation = _MUTATION(anchor=is_even, old=_EVEN, new=f"exec({statements!r})")
                expected_result = _MutationResult(outcome=Outcome.BROKEN, reason=reason)
                self.assertEqual(mutation.check(_SUBJECT_TEST_NAME), expected_result)

    @kills.replace(Mutation.check, "_SourceError", "Exception")
    def test_a_defect_in_the_checker_itself(self):
        """Test that an error from the checker is raised, rather than reported as the mutation being broken."""
        with patch.object(Mutation, "_run_test", Mock(side_effect=RuntimeError("the checker is broken"))):
            self.assertRaises(RuntimeError, _MUTATION(anchor=is_even, old=_EVEN, new=_ODD).check, _SUBJECT_TEST_NAME)

    @kills.delete_statement(Mutation._run_test_afresh, "sys.modules.clear()")
    def test_the_modules_are_left_as_they_were(self):
        """Test that a check restores sys.modules where the mutated source added a module.

        The outcome is asserted as well, since a check that returned before touching `sys.modules` would leave it
        alone too, and pass on that alone.
        """
        functools_import = "from functools import cache, cached_property"
        module_addition = "import sys, types\nsys.modules['added'] = types.ModuleType('added')\n"
        mutation = _MUTATION(anchor=mutation_subject, old=functools_import, new=module_addition + functools_import)
        imported = dict(sys.modules)
        self.assertEqual(mutation.check(_SUBJECT_TEST_NAME).outcome, Outcome.SURVIVED)
        names = sys.modules.keys() | imported.keys()
        self.assertEqual([name for name in names if sys.modules.get(name) is not imported.get(name)], [])

    @kills.delete(Mutation._source, "_reason(error)")
    def test_a_mutation_whose_file_cannot_be_read(self):
        """Test that a mutation naming a file that cannot be read is reported as stale, and says so."""
        with patch.object(
            mutation_module, "_READ_TEXT", Mock(side_effect=FileNotFoundError(2, "No such file or directory"))
        ):
            result = _MUTATION(anchor=is_even, old=_EVEN, new=_ODD).check(_SUBJECT_TEST_NAME)
        self.assertEqual(result.outcome, Outcome.STALE)
        self.assertIn("FileNotFoundError: [Errno 2] No such file or directory", result.reason)

    def test_a_mutation_checked_while_the_test_patches_reading_a_file_reads_the_real_source(self):
        """Test that a mutation checked while `Path.read_text` is patched is applied to the source on disk."""
        with patch("pathlib.Path.read_text", Mock(return_value="a fixture the test being checked reads")):
            result = _MUTATION(anchor=is_even, old=_EVEN, new=_ODD).check(_SUBJECT_TEST_NAME)
        self.assertEqual(result, _KILLED)

    @kills.delete(
        _definitions,
        "StaleError(_reason(error)) from ",
        raises="SyntaxError: '(' was never closed",
        case="function anchor",
    )
    @kills.force_false(
        Mutation._mutated,
        "not self._qualified_name and (function := _function_holding(source, self.old))",
        case="module anchor",
    )
    @kills.force_true(_span, "not qualified_name", case="function anchor")
    def test_a_mutation_whose_source_does_not_parse(self):
        """Test that a mutation whose file no longer parses is reported as stale, and says so, whatever its anchor."""
        for case, mutation in (
            ("function anchor", _MUTATION(anchor=Doubler.doubled, old=_DOUBLING, new=_TRIPLING)),
            ("module anchor", _MUTATION(anchor=mutation_subject, old="def broken(", new="def mended(")),
        ):
            with self.subTest(case=case), patch.object(mutation_module, "_READ_TEXT", Mock(return_value="def broken(")):
                result = mutation.check(_DOUBLER_TEST_NAME)
                self.assertEqual(result.outcome, Outcome.STALE)
                self.assertIn("SyntaxError", result.reason)

    @kills.replace(
        _definitions,
        "definitions.setdefault(name, node)",
        "definitions[name] = node",
        case="a getter whose property has a setter",
    )
    @kills.replace(
        _function_holding,
        '_occurrences(source, "", snippet)[0]',
        "source.index(snippet)",
        case="a snippet an earlier docstring repeats",
    )
    @kills.replace(
        _node_span,
        'source.startswith("\\n", end)',
        'source[end] == "\\n"',
        raises="IndexError: string index out of range",
        case="the last function of a file without a final newline",
    )
    def test_a_module_anchor_on_a_snippet_one_function_of_a_source_holds(self):
        """Test that a module anchor on a snippet one function of the source holds is stale, naming that function."""
        getter_and_setter = (
            "class A:\n    @property\n    def x(self):\n        return self._x + 1\n\n"
            "    @x.setter\n    def x(self, value):\n        self._x = value\n"
        )
        for case, (source, old, new, function) in {
            "the last function of a file without a final newline": (
                "def last():\n    return 1",
                "return 1",
                "return 2",
                "last",
            ),
            "a getter whose property has a setter": (getter_and_setter, "self._x + 1", "self._x + 2", "A.x"),
            "a snippet an earlier docstring repeats": (
                'def f():\n    """Return x or None."""\n\n\ndef g(x):\n    return x or None\n',
                " or None",
                "",
                "g",
            ),
        }.items():
            with self.subTest(case=case), patch.object(mutation_module, "_READ_TEXT", Mock(return_value=source)):
                result = _MUTATION(anchor=mutation_subject, old=old, new=new).check(_SUBJECT_TEST_NAME)
                self.assertEqual(result, _STALE(reason=_lies_inside(function)))

    @kills.force_false(mutated_source, "new == old")
    def test_a_mutation_that_would_change_nothing(self):
        """Test that a replacement equal to the snippet is reported as stale, rather than as the test's failing."""
        result = _MUTATION(anchor=is_even, old=_EVEN, new=_EVEN).check(_SUBJECT_TEST_NAME)
        self.assertEqual(result, _STALE(reason="the snippet and its replacement are the same, so nothing changes"))

    @kills.force_false(mutated_source, 'old[:1] in (" ", "\\t") and new[:1] == old[:1]', case="spaces")
    @kills.delete(mutated_source, ' "\\t"', case="a tab")
    @kills.replace(mutated_source, '(" ", "\\t")', '("\\t",)', case="spaces")
    @kills.force_true(mutated_source, "new[:1] == old[:1]", case=OUTSIDE)
    def test_a_snippet_and_replacement_opening_on_the_same_indentation(self):
        """Test that a snippet and a replacement opening on the same indentation are reported as stale."""
        stale = _STALE(
            reason="the snippet and its replacement open on the same indentation, so drop that indentation from both"
        )
        for case, indentation in (("spaces", "    "), ("a tab", "\t")):
            with self.subTest(case=case):
                old, new = f"{indentation}return {_EVEN}", f"{indentation}return {_ODD}"
                self.assertEqual(_MUTATION(anchor=is_even, old=old, new=new).check(_SUBJECT_TEST_NAME), stale)
        deleted_line = _MUTATION(anchor=is_even, old=f"    return {_EVEN}\n", new="")
        self.assertEqual(deleted_line.check(_SUBJECT_TEST_NAME), _KILLED)

    @kills.force_false(_function_holding, "first <= start and end <= last", case="method")
    @_kills_classes_skipped(case="method")
    @kills.replace(_named, 'f"{prefix}{node.name}."', "prefix", case="method")
    @kills.prepend(
        _named,
        'yield f"{prefix}{node.name}", node',
        'yield from _named(node.body, f"{prefix}{node.name}.")\n            ',
        case="nested function",
    )
    @_kills_span_stopping_before_the_newline(case="ending in the newline after the last line")
    def test_a_module_anchor_on_a_snippet_one_function_holds(self):
        """Test that a module anchor on a snippet one function or method holds is reported as stale, naming it."""
        for case, old, new, test_name, function in (
            ("method", "cls().doubled(2)", "cls().doubled(3)", _TWO_DOUBLED_TEST_NAME, "Doubler.two_doubled"),
            ("nested function", "count > 0", "count > 1", _SUBJECT_TEST_NAME, "is_positive_even"),
            ("ending in the newline after the last line", f"{_EVEN}\n", f"{_ODD}\n", _SUBJECT_TEST_NAME, "is_even"),
        ):
            with self.subTest(case=case):
                result = _MUTATION(anchor=mutation_subject, old=old, new=new).check(test_name)
                self.assertEqual(result, _STALE(reason=_lies_inside(function)))

    @kills.force_true(_function_holding, "first <= start and end <= last", case="decorator")
    @kills.replace(
        _node_span,
        "_offset(source, node.lineno, node.col_offset)",
        "_offset(source, min([node.lineno, "
        '*(decorator.lineno for decorator in getattr(node, "decorator_list", []))]), 0)',
        case="decorator",
    )
    @kills.delete(_function_holding, "and end ", case="two functions")
    def test_a_module_anchor_on_a_snippet_no_function_holds_on_its_own(self):
        """Test that a module anchor on a snippet no function or method holds on its own is applied."""
        for case, old, new in (
            ("decorator", "@property\n    def one_doubled(self)", "@property  # applied\n    def one_doubled(self)"),
            ("two functions", "is_even(count)\n\n\ndef is_even", "is_even(count)\n\n\n\ndef is_even"),
        ):
            with self.subTest(case=case):
                result = _MUTATION(anchor=mutation_subject, old=old, new=new).check(_SUBJECT_TEST_NAME)
                self.assertEqual(result, _SURVIVED)

    @kills.append(
        _occurrences,
        "start, end = _span(source, qualified_name)",
        "\n    if snippet not in source[start:end]:\n        start, end = 0, len(source)",
        case="in the file but outside the anchored function",
    )
    @kills.replace(mutated_source, ")) != 1:", ")) < 1:", case="repeated in the file")
    def test_a_snippet_the_anchor_does_not_hold_exactly_once(self):
        """Test that a snippet the anchor holds never, or more than once, is reported as stale, saying how often."""
        for case, anchor, old, occurrences in (
            ("repeated in the file", mutation_subject, "number", 4),
            ("in the file but outside the anchored function", is_multiple_of_three, _EVEN, 0),
        ):
            with self.subTest(case=case):
                result = _MUTATION(anchor=anchor, old=old, new="count").check(_SUBJECT_TEST_NAME)
                self.assertEqual(result, _STALE(reason=f"the snippet occurs {occurrences} times rather than once"))

    @kills.force_false(
        _span, "definition is None", raises="AttributeError: 'NoneType' object has no attribute 'lineno'"
    )
    def test_an_anchor_the_source_does_not_define(self):
        """Test that an anchor the source does not define is reported as stale, naming the anchor."""
        moved_on = Mock(return_value='"""A source defining nothing that an anchor names."""\n')
        with patch.object(mutation_module, "_READ_TEXT", moved_on):
            result = _MUTATION(anchor=Doubler.doubled, old=_DOUBLING, new=_TRIPLING).check(_DOUBLER_TEST_NAME)
        self.assertEqual(result, _STALE(reason="the source does not define Doubler.doubled"))


def _checked(mutation: Mutation, test_name: str) -> tuple[_MutationResult, int]:
    """Return what checking the mutation showed, and how many times the check executed the module afresh."""
    with patch.object(mutation_module, "_executed_module", wraps=_executed_module) as executed:
        return mutation.check(test_name), executed.call_count


class IsOddTest(unittest.TestCase):
    """Unit tests for deciding whether a number is odd, whose answers are cached, which a cached anchor targets.

    An anchor on this class targets them too, so that a mutation changes the module holding the test it breaks.
    """

    def test_an_odd_number(self):
        """Test that three is odd."""
        self.assertTrue(is_odd(3))


def _lies_inside(function: str) -> str:
    """Return the reason a module anchor on a snippet the function holds is stale."""
    return f"the snippet lies inside {function}, so anchor the mutation on {function}"


# What a mutation raises where a docstring repeats its snippet and the docstring counts as code.
_SNIPPET_TWICE: Final[str] = "mutation_time.mutation.StaleError: the snippet occurs 2 times rather than once"


class MutatedSourceTest(unittest.TestCase):
    """Unit tests for the source a mutation turns the file into."""

    @kills.replace(
        _docstrings, "ast.walk(tree)", "[tree, *tree.body]", raises=_SNIPPET_TWICE, case="a nested function's docstring"
    )
    @kills.delete(_docstrings, "ast.Module, ", raises=_SNIPPET_TWICE, case="the module's docstring")
    @kills.delete(_docstrings, "ast.ClassDef, ", raises=_SNIPPET_TWICE, case="a class's docstring")
    def test_a_docstring_repeating_the_snippet_is_left_as_written(self):
        """Test that a snippet a docstring repeats is replaced in the code, and left as written in the docstring."""
        for case, anchor, source, mutated in (
            (
                "a nested function's docstring",
                "f",
                'def f(x):\n    def g():\n        """Return x or None."""\n\n    return x or None\n',
                'def f(x):\n    def g():\n        """Return x or None."""\n\n    return x\n',
            ),
            (
                "a class's docstring",
                "C",
                'class C:\n    """Hold x or None."""\n\n    X = x or None\n',
                'class C:\n    """Hold x or None."""\n\n    X = x\n',
            ),
            (
                "the module's docstring",
                "",
                '"""Hold x or None."""\n\nX = x or None\n',
                '"""Hold x or None."""\n\nX = x\n',
            ),
        ):
            with self.subTest(case):
                self.assertEqual(mutated_source(source, anchor, " or None", ""), mutated)


class LinesTest(unittest.TestCase):
    """Unit tests for the lines of its file that a mutation changes."""

    def test_the_lines_the_snippet_covers_inside_its_anchor(self):
        """Test that a mutation's lines are the snippet's, found inside the anchor, however many lines it spans."""
        cases = {
            "one line": (_MUTATION(anchor=is_even, old=_EVEN, new=_ODD), range(18, 19)),
            "a snippet in two methods": (
                _MUTATION(anchor=Doubler.quadrupled, old=_DOUBLING, new=_TRIPLING),
                range(55, 56),
            ),
            "two lines": (_MUTATION(anchor=Banner.indented, old="first\n        second", new="first"), range(69, 71)),
        }
        for case, (mutation, lines) in cases.items():
            with self.subTest(case):
                self.assertEqual(mutation.lines, lines)

    def test_the_lines_of_the_code_rather_than_of_a_docstring_repeating_the_snippet(self):
        """Test that a mutation's lines are the code's, though the docstring above the code repeats the snippet."""
        source = 'def is_even(number):\n    """Return number or None."""\n    return number or None\n'
        with patch.object(mutation_module, "_READ_TEXT", Mock(return_value=source)):
            lines = _MUTATION(anchor=is_even, old=" or None", new="").lines
        self.assertEqual(lines, range(3, 4))


class PickleTest(unittest.TestCase):
    """Unit tests for pickling a mutation."""

    @kills.replace(
        _object_named,
        'filter(None, qualified_name.split("."))',
        'qualified_name.split(".")',
        raises="AttributeError: module 'tests.mutation_time.mutation_subject' has no attribute ''",
        case="a module",
    )
    @kills.append(_object_named, 'qualified_name.split(".")', "[:1]", case="a property")
    @kills.delete(
        _attribute,
        ' and not name.endswith("__")',
        raises="AttributeError: type object '_Vault' has no attribute '_Vault__init__'",
        case="a dunder method",
    )
    @kills.force_false(
        _attribute,
        'name.startswith("__") and not name.endswith("__")',
        raises="AttributeError: type object '_Vault' has no attribute '__secret'",
        case="a name-mangled method",
    )
    @kills.replace(
        _attribute,
        "owner.lstrip('_')",
        "owner",
        raises="AttributeError: type object '_Vault' has no attribute '__Vault__secret'. "
        "Did you mean '._Vault__secret' instead of '.__Vault__secret'?",
        case="a name-mangled method",
    )
    def test_a_mutation_comes_back_from_pickling_equal_to_the_original(self):
        """Test that a mutation comes back from pickling equal to the original, whatever names lead to its anchor."""
        for case, anchor in (
            ("a module", mutation_subject),
            ("a property", Doubler.one_doubled),
            ("a name-mangled method", mutation_subject._Vault._Vault__secret),  # ty: ignore[missing-attribute] # mangled
            ("a dunder method", mutation_subject._Vault.__init__),
        ):
            with self.subTest(case):
                mutation = _MUTATION(anchor=anchor, old=_EVEN, new=_ODD, raises="E", case=OUTSIDE, by_replace=True)
                self.assertEqual(pickle.loads(pickle.dumps(mutation)), mutation)  # noqa: S301 # nosec # pickled here

    @kills.force_false(Mutation.__getstate__, "not isinstance(self.raises, str)", raises=pickle.PicklingError)
    def test_a_declared_type_comes_back_from_pickling_as_the_type_its_module_now_holds(self):
        """Test that a declared type whose module was reloaded comes back as the type the reloaded module holds."""
        mutation = _MUTATION(anchor=is_even, old=_EVEN, new=_ODD, raises=DoublingError)
        reloaded = type("DoublingError", (Exception,), {"__module__": DoublingError.__module__})
        with patch.object(mutation_subject, "DoublingError", reloaded):
            unpickled = pickle.loads(pickle.dumps(mutation))  # noqa: S301 # nosec # pickled here
        self.assertIs(unpickled.raises, reloaded)


class NamesImportedTest(unittest.TestCase):
    """Unit tests for the names a module imports from other modules."""

    @kills.force_false(
        _names_imported, 'not path.endswith(".py")', raises="IsADirectoryError: [Errno 21] Is a directory: '.'"
    )
    def test_a_module_not_loaded_from_a_python_file_imports_no_names(self):
        """Test that a built-in module is reported to import nothing, since it does not have a source to read."""
        self.assertEqual(_names_imported(sys), frozenset())


class CapturedMethodsTest(unittest.TestCase):
    """Unit tests for the `Path` methods the module holds when it is imported."""

    def test_importing_while_a_path_method_is_patched_fails(self):
        """Test that importing fails while `Path.read_text` is patched, since the module would hold the patch."""
        with patch("pathlib.Path.read_text", Mock()):
            self.assertRaises(TypeError, self.import_copy)

    @staticmethod
    def import_copy() -> None:
        """Import a copy of the mutation module under a name of its own, leaving the one the suite runs on alone."""
        loader = importlib.machinery.SourceFileLoader("mutation_imported_afresh", mutation_module.__file__)
        loader.exec_module(types.ModuleType(loader.name))

    def test_importing_succeeds_while_nothing_is_patched(self):
        """Test that importing a copy succeeds while nothing is patched, so a refusal names the patch, not the copy."""
        self.import_copy()

    def test_importing_succeeds_inside_a_mutation_check(self):
        """Test that importing succeeds inside a mutation check, whose test may have patched a `Path` method."""
        with patch("pathlib.Path.read_text", Mock()), patch.dict(os.environ, {_CHECKED_TEST: _SUBJECT_TEST_NAME}):
            self.import_copy()


class FailureMessageTest(unittest.TestCase):
    """Unit tests for the message that reports a mutation the test did not kill."""

    @kills.replace(
        Mutation.anchor_name,
        '".".join(filter(None, (self._module.__name__, self._qualified_name)))',
        "self._module.__name__",
        case="tests.mutation_time.mutation_subject.Doubler.doubled",
    )
    @kills.replace(
        Mutation.anchor_name,
        "filter(None, (self._module.__name__, self._qualified_name))",
        "(self._module.__name__, self._qualified_name)",
        case="tests.mutation_time.mutation_subject",
    )
    @kills.replace(
        Mutation._qualified_name,
        "anchor.__qualname__",
        "anchor.__name__",
        raises="mutation_time.mutation.StaleError: the source does not define doubled",
        case="tests.mutation_time.mutation_subject.Doubler.doubled",
    )
    def test_the_message_names_the_anchor(self):
        """Test that the message names the anchored definition, or the module, and the line a survivor changes."""
        for anchor, name, old, line in (
            (mutation_subject, "tests.mutation_time.mutation_subject", _FIVE_ASSIGNMENT, 109),
            (Doubler.doubled, "tests.mutation_time.mutation_subject.Doubler.doubled", _DOUBLING, 46),
        ):
            with self.subTest(name=name):
                mutation = Mutation(anchor=anchor, old=old, new=_ODD, change=_CHANGE)
                survived, stale = (_SURVIVED, _STALE(reason="why"))
                location = f"{_SUBJECT_PATH}:{line}"
                self.assertEqual(
                    _failure(mutation, survived),
                    f"{_CHANGE} — the test did not kill this mutation of {name} ({location})",
                )
                self.assertEqual(_failure(mutation, stale), f"{_CHANGE} — this mutation of {name} is stale: why")

    @kills.force_false(_killer, "mutation.case is OUTSIDE", case="the checks outside the table")
    @kills.replace(_killer, 'f"the case {mutation.case!r}"', '"the test"', case="a case")
    def test_the_message_of_a_survivor_names_what_was_to_kill_it(self):
        """Test that the message of a survivor naming a case, or the checks outside the table, names that instead."""
        for case, named, killer in (
            ("a case", "five", "the case 'five'"),
            ("the checks outside the table", OUTSIDE, "the checks outside the table"),
        ):
            with self.subTest(case):
                mutation = dataclasses.replace(_ODD_REPORTED_AS_EVEN, case=named)
                self.assertEqual(
                    _failure(mutation, _SURVIVED),
                    f"{_CHANGE} — {killer} did not kill this mutation of {is_even.__module__}.is_even "
                    f"({_SUBJECT_PATH}:18)",
                )


class KillsTest(unittest.TestCase):
    """Unit tests for the decorator that makes a test check its mutations."""

    @kills.replace(_fail_unless_killed, "for mutation in mutations:", "for mutation in mutations[:1]:")
    @kills.append(_fail_unless_killed, "result = mutation.check(test_name", '.split(".")[-1]')
    def test_a_decorated_test_checks_every_mutation_it_registers(self):
        """Test that a registration holding several mutations checks each of them, in order, naming the test."""
        result = self.run_decorated_test(_KILLED, _SEVERAL_MUTATIONS_TEST)
        self.assertEqual((result.failures, result.errors), ([], []))
        self.assertEqual(
            self.checked.call_args_list,
            [call(_ODD_REPORTED_AS_EVEN, self.decorated_id), call(_ONLY_THREE_REPORTED_AS_EVEN, self.decorated_id)],
        )

    def run_decorated_test(
        self,
        checked: _MutationResult | Callable[..., _MutationResult],
        test_name: str = _DECORATED_TEST,
        sentinels: dict[str, str] | None = None,
        test_class: type[unittest.TestCase] = IsEvenTest,
    ) -> unittest.TestResult:
        """Run the class's named decorated test with the check answering as given, and return what unittest recorded.

        The check is stood in for, so that a test of the decorator does not pay for a real one; the decorated test
        the suite runs of its own accord is what exercises the real check. The run sees the sentinels named and no
        others, so what holds the decorated test back is what the test asked for rather than what a `just mutate`
        run set. A function given as the answer runs when the check is called, so a test can look at the state it is
        called in.
        """
        result = unittest.TestResult()
        decorated = test_class(test_name)
        self.decorated_id = decorated.id()
        with patch.dict(os.environ), patch.object(Mutation, "check", autospec=True) as self.checked:
            os.environ.pop(_CHECKED_TEST, None)
            os.environ.pop(CHECKS_OFF, None)
            os.environ.update(sentinels or {})
            if callable(checked):
                self.checked.side_effect = checked
            else:
                self.checked.return_value = checked
            decorated.run(result)
        return result

    @kills.replace(_Kills.prepend, "new + old", "old + new", case="prepend")
    @kills.replace(_Kills.append, "old + new", "new + old", case="append")
    @kills.replace(_Kills.uncache, "Mutation(anchor=module,", "Mutation(anchor=function,", case="uncache")
    @kills.delete(_Kills.uncache, "'[' if type_parameters else ", case="uncache generic")
    @kills.replace(_Kills.force_true, '"True", change', '"False", change', case="force_true")
    @kills.replace(_Kills.force_false, '"False", change', '"True", change', case="force_false")
    @kills.replace(_Kills.force_none, '"None", change', '"False", change', case="force_none")
    @kills.replace(_Kills.force_empty_string, """'""', change""", '"False", change', case="force_empty_string")
    @kills.replace(_Kills.delete_statement, '"pass", change', '"", change', case="delete_statement")
    @kills.replace(_Kills.swap, "second + between + first", "first + between + second", case="swap")
    @kills.each(
        (
            "replace",
            "delete",
            "prepend",
            "append",
            "swap",
            "force_true",
            "force_false",
            "force_none",
            "delete_statement",
            "uncache",
        ),
        lambda verb: kills.replace(getattr(_Kills, verb), ", **kill)", ")", case=verb),
    )
    @kills.each(
        (
            "delete",
            "prepend",
            "append",
            "swap",
            "uncache",
            "force_true",
            "force_false",
            "delete_statement",
            "force_none",
            "force_empty_string",
        ),
        lambda verb: kills.append(getattr(_Kills, verb), "change=", '"" and ', case=verb),
    )
    def test_each_verb_on_kills_registers_the_plain_mutation_making_its_change(self):
        """Test that each verb on kills registers the one mutation making its change, and describes that change."""
        kill = {"raises": _NAME_ERROR, "case": "the named case"}
        subject = mutation_subject
        prepend = kills.prepend(is_even, _EVEN, "not ", **kill)
        append = kills.append(is_even, _EVEN, " + 1", **kill)
        swap = kills.swap(is_even, "number % 2", " == ", "0", **kill)
        uncache = kills.uncache(is_odd, **kill)
        generic = kills.uncache(first, **kill)
        force_true = kills.force_true(is_even, _EVEN, **kill)
        force_false = kills.force_false(is_even, _EVEN, **kill)
        delete_statement = kills.delete_statement(is_even, f"return {_EVEN}", **kill)
        force_none = kills.force_none(is_even, _EVEN, **kill)
        force_empty_string = kills.force_empty_string(is_even, _EVEN, **kill)
        cases = {
            "replace": (kills.replace(is_even, _EVEN, _ODD, **kill), is_even, _EVEN, _ODD, _CHANGE),
            "delete": (kills.delete(is_even, _EVEN, **kill), is_even, _EVEN, "", f"deletes `{_EVEN}`"),
            "prepend": (prepend, is_even, _EVEN, f"not {_EVEN}", f"prepends `not ` to `{_EVEN}`"),
            "append": (append, is_even, _EVEN, f"{_EVEN} + 1", f"appends ` + 1` to `{_EVEN}`"),
            "swap": (swap, is_even, _EVEN, "0 == number % 2", "swaps `number % 2` and `0`"),
            "uncache": (uncache, subject, "@cache\ndef is_odd(", "def is_odd(", "removes the cache of `is_odd`"),
            "uncache generic": (generic, subject, "@cache\ndef first[", "def first[", "removes the cache of `first`"),
            "force_true": (force_true, is_even, _EVEN, "True", f"forces `{_EVEN}` to `True`"),
            "force_false": (force_false, is_even, _EVEN, "False", f"forces `{_EVEN}` to `False`"),
            "delete_statement": (delete_statement, is_even, f"return {_EVEN}", "pass", f"deletes `return {_EVEN}`"),
            "force_none": (force_none, is_even, _EVEN, "None", f"forces `{_EVEN}` to `None`"),
            "force_empty_string": (force_empty_string, is_even, _EVEN, '""', f'forces `{_EVEN}` to `""`'),
        }
        for case, (decorator, anchor, old, new, change) in cases.items():
            with self.subTest(case):
                mutation = Mutation(
                    anchor=anchor, old=old, new=new, change=change, by_replace=case == "replace", **kill
                )
                self.assertEqual(getattr(decorator(_stand_in), _REGISTERED), (mutation,))

    @kills.delete(
        _fixed_replacements,
        ' == ["kill"]',
        raises="TypeError: _Kills.append() missing 1 required positional argument: 'new'",
    )
    def test_the_fixed_replacements_are_those_of_the_helpers_taking_an_anchor_and_a_snippet_alone(self):
        """Test that the fixed replacements are what each helper taking an anchor and a snippet alone writes."""
        expected = {
            "delete": "",
            "delete_statement": "pass",
            "force_empty_string": '""',
            "force_false": "False",
            "force_none": "None",
            "force_true": "True",
        }
        self.assertEqual(_fixed_replacements(), expected)

    @kills.delete(_kills_helper, "not old or ", case="a replacement for an empty snippet")
    @kills.delete(_kills_helper, " or new == old", case="a replacement repeating the snippet")
    @kills.force_false(_kills_helper, "new.startswith(old)", case="code after the snippet")
    @kills.force_false(_kills_helper, "new.endswith(old)", case="code before the snippet")
    @kills.force_false(_kills_helper, 'old == f"@cache\\n{new}"', case="a cache decorator removed")
    @kills.delete(_kills_helper, 'new.startswith("def ") and ', case="a cache decorator removed from a class")
    def test_the_helper_for_a_replacement_is_the_one_writing_it(self):
        """Test that the helper named for a snippet and its replacement is the one writing that replacement, if any."""
        cases = {
            "a replacement for an empty snippet": ("", "x > 1 or y", None),
            "a replacement repeating the snippet": ("x > 1", "x > 1", None),
            "code after the snippet": ("x > 1", "x > 1 or y", "append"),
            "code before the snippet": ("x > 1", "not x > 1", "prepend"),
            "a cache decorator removed": ("@cache\ndef f(", "def f(", "uncache"),
            "a cache decorator removed from a class": ("@cache\nclass C", "class C", None),
        }
        for case, (old, new, helper) in cases.items():
            with self.subTest(case):
                self.assertEqual(_kills_helper(old, new), helper)

    @kills.replace(_Kills.each, "for register in reversed(registrations):", "for register in registrations:")
    @kills.replace(_Kills.each, "reversed(registrations)", "reversed(registrations[:1])")
    def test_each_registers_the_mutation_of_every_value_in_their_order(self):
        """Test that `kills.each` registers the mutation each value's registration makes, in the order of the values."""
        names = ("three", "five")
        decorator = kills.each(names, lambda name: kills.replace(is_even, _EVEN, _ODD, case=name))
        expected = tuple(dataclasses.replace(_ODD_REPORTED_AS_EVEN, case=name) for name in names)
        self.assertEqual(getattr(decorator(_stand_in), _REGISTERED), expected)

    @kills.replace(
        _register_above, "(mutation, *getattr(layer, _REGISTERED))", "(*getattr(layer, _REGISTERED), mutation)"
    )
    @kills.force_none(_register_above, 'getattr(layer, "__wrapped__", None)')
    @kills.replace(_registration, "getattr(wrapper, _REGISTERED)", "[mutation]")
    def test_stacked_registrations_check_their_mutations_top_to_bottom(self):
        """Test that a test with stacked registrations checks each of their mutations, top to bottom, naming the test.

        A patch between the registrations changes nothing.
        """
        expected = (_ODD_REPORTED_AS_EVEN, _ONLY_THREE_REPORTED_AS_EVEN)
        result = self.run_decorated_test(_KILLED, _STACKED_ACROSS_A_PATCH_TEST)
        self.assertEqual((result.failures, result.errors), ([], []))
        self.assertEqual(self.checked.call_args_list, [call(each, self.decorated_id) for each in expected])
        self.assertEqual(registered_mutations(IsEvenTest(_STACKED_ACROSS_A_PATCH_TEST)), expected)

    @kills.replace(_failure, "{mutation.change} — {_killer(mutation)} did not kill", "{_killer(mutation)} did not kill")
    def test_a_surviving_mutation_fails_the_test(self):
        """Test that a survivor fails the test, leading with the change its mutation makes."""
        result = self.run_decorated_test(_SURVIVED)
        self.assertEqual(len(result.failures), 1)
        message = result.failures[0][1]
        self.assertIn(f"{_CHANGE} — the test did not kill this mutation of {mutation_subject.__name__}", message)

    @kills.replace(
        _fail_unless_killed,
        "with unittest.TestCase.subTest(test_case, change=mutation.change):",
        "if True:",
        case=OUTSIDE,
    )
    @kills.delete(_fail_unless_killed, ", change=mutation.change", case=_CHANGE)
    @kills.replace(
        _fail_unless_killed,
        "_failure(mutation, result))",
        "_failure(mutations[0], result))",
        case=_ONLY_THREE_CHANGE,
    )
    @kills.replace(_fail_unless_killed, "_failure(mutation, result))", "_failure(mutations[-1], result))", case=_CHANGE)
    def test_every_surviving_mutation_is_reported_separately(self):
        """Test that each mutation a test does not kill fails it as a case of its own, naming the change it makes."""
        result = self.run_decorated_test(_SURVIVED, _SEVERAL_MUTATIONS_TEST)
        self.assertEqual(len(result.failures), 2)
        for (subtest, message), change in zip(result.failures, (_CHANGE, _ONLY_THREE_CHANGE), strict=True):
            with self.subTest(change=change):
                self.assertIn(f"(change={change!r})", str(subtest))
                self.assertIn(change, message)

    @kills.replace(_failure, "{mutation.change} — this mutation of", "this mutation of", case="stale")
    @kills.replace(_failure, "is {result.outcome}:", "is stale:", case="broken")
    @kills.replace(_failure, "is {result.outcome}:", "is broken:", case="stale")
    def test_a_mutation_the_test_could_not_judge_fails_it_with_the_reason(self):
        """Test that a stale or broken mutation fails the test, leading with the change it makes and then the reason."""
        for case, outcome, reason in (
            ("stale", Outcome.STALE, "FileNotFoundError: no such file"),
            ("broken", Outcome.BROKEN, "SyntaxError: invalid syntax"),
        ):
            with self.subTest(case=case):
                result = self.run_decorated_test(_MutationResult(outcome=outcome, reason=reason))
                self.assertEqual(len(result.failures), 1)
                message = result.failures[0][1]
                self.assertIn(
                    f"{_CHANGE} — this mutation of {is_even.__module__}.{is_even.__name__} is {outcome}: {reason}",
                    message,
                )

    def test_a_replacement_a_helper_writes_fails_the_test_naming_the_helper(self):
        """Test that a `kills.replace` whose replacement a helper writes fails the test unchecked, naming the helper."""
        result = self.run_decorated_test(_KILLED, _HELPER_WRITTEN_TEST)
        self.checked.assert_not_called()
        self.assertEqual(len(result.failures), 1)
        self.assertIn(
            f"replaces `{_EVEN}` with `False` — register this mutation with `kills.force_false` instead",
            result.failures[0][1],
        )

    def test_a_test_checks_its_mutations_once_its_patches_have_stopped(self):
        """Test that a test checks its mutations outside a patch above its decorator and one its set-up entered."""
        cases = {
            "a patch above the decorator": (IsEvenTest, _PATCHED_ABOVE_TEST),
            "a patch in the set-up": (IsEvenPatchedInSetUpTest, _DECORATED_TEST),
        }
        for case, (test_class, test_name) in cases.items():
            with self.subTest(case):
                patched_while_checking: list[bool] = []

                def check(*_args: object, patched: list[bool] = patched_while_checking) -> _MutationResult:
                    patched.append(isinstance(is_even, Mock))
                    return _KILLED

                result = self.run_decorated_test(check, test_name, test_class=test_class)
                self.assertEqual((result.failures, result.errors), ([], []))
                self.assertEqual(patched_while_checking, [False])

    @kills.delete_statement(
        _unnamed_cases,
        'yield _NamingFailure(message="no registration names this case", description=(case.description,))',
        case="one registration names what the test checks outside its table",
    )
    @kills.force_false(_unnamed_registrations, "mutation.case is None", case="one registration leaves its case unnamed")
    @kills.force_true(
        _unnamed_cases,
        "not any(case.is_named(name) for name in case_names)",
        case="one registration names what the test checks outside its table",
    )
    @kills.force_true(
        _fail_unless_killed, "len(names) == len(mutations)", case="one registration leaves its case unnamed"
    )
    @kills.replace(
        _fail_unless_killed,
        "if mutation.case is not None]",
        "if isinstance(mutation.case, str)]",
        case="one registration names what the test checks outside its table",
    )
    def test_a_case_no_registration_names_fails_the_test(self):
        """Test that a test fails on a case none of its registrations names, and on one that does not name a case."""
        stubbed_result = _MutationResult(outcome=Outcome.KILLED, cases=(*_TABLE_CASES, _UNNAMED_CASE))
        unnamed_registration = (
            "(change='replaces `number % 2 == 0` with `number == 5`')",
            "AssertionError: this registration does not name a case of the test's table",
        )
        unnamed_case = ("[(case='seven')]", "AssertionError: no registration names this case")
        for case, test_name, expected in (
            ("one registration leaves its case unnamed", _PARTLY_NAMED_TEST, [unnamed_registration]),
            ("one registration names what the test checks outside its table", _OUTSIDE_NAMED_TEST, [unnamed_case]),
        ):
            with self.subTest(case):
                result = self.run_decorated_test(stubbed_result, test_name, test_class=IsEvenTableTest)
                failures = [
                    (str(subtest).partition(") ")[2], traceback.strip().splitlines()[-1])
                    for subtest, traceback in result.failures
                ]
                self.assertEqual((failures, result.errors), (expected, []))

    @kills.force_true(
        _fail_unless_killed,
        'cast("_RunningTestCase", test_case)._outcome.success',
        case="a replacement a helper writes",
    )
    @kills.replace(
        _fail_unless_killed,
        'not cast("_RunningTestCase", test_case)._outcome.success',
        "len(results) < len(mutations)",
        case="a surviving mutation",
    )
    def test_a_test_failing_on_a_registration_reports_no_unnamed_case(self):
        """Test that a test failing on a registration fails on that registration alone, not on an unnamed case too."""

        def check(mutation: Mutation, _test_name: str) -> _MutationResult:
            if mutation.case == "three":
                return _SURVIVED
            return _MutationResult(outcome=Outcome.KILLED, cases=(*_TABLE_CASES, _UNNAMED_CASE))

        for case, test_name, checks, message in (
            ("a surviving mutation", _OUTSIDE_NAMED_TEST, 3, "did not kill this mutation"),
            ("a replacement a helper writes", _HELPER_WRITTEN_TABLE_TEST, 1, "register this mutation with"),
        ):
            with self.subTest(case):
                result = self.run_decorated_test(check, test_name, test_class=IsEvenTableTest)
                self.assertEqual(self.checked.call_count, checks)
                self.assertEqual(len(result.failures), 1)
                self.assertIn(message, result.failures[0][1])

    def test_a_test_class_overriding_subtest_takes_no_part_in_the_checks(self):
        """Test that the checks run in unittest's own subTests, rather than in the one the test's class overrides."""
        with patch.object(IsEvenTest, "subTest") as overridden:
            result = self.run_decorated_test(_KILLED)
        self.assertEqual((result.failures, result.errors), ([], []))
        self.checked.assert_called_once()
        overridden.assert_not_called()

    def test_a_test_failing_of_its_own_accord_is_not_checked(self):
        """Test that a test already failing fails on that, rather than its mutation being reported as killed."""
        for case, test_name in (("raised", _DECORATED_TEST), ("in a subTest", _SUBTEST_DECORATED_TEST)):
            with self.subTest(case=case):
                with patch("tests.mutation_time.test_mutation.is_even", Mock(return_value=True)):
                    result = self.run_decorated_test(_KILLED, test_name)
                self.assertEqual(len(result.failures), 1)
                self.checked.assert_not_called()

    @kills.replace(
        _registration,
        'if os.environ.get(_CHECKED_TEST) == self.id() or os.environ.get(CHECKS_OFF) == "1":',
        "if os.environ.get(CHECKS_OFF):",
        case="re-run against its mutation",
    )
    @kills.delete(_registration, ' or os.environ.get(CHECKS_OFF) == "1"', case="checks switched off")
    def test_a_test_held_back_by_a_sentinel_checks_nothing(self):
        """Test that a test held back by either sentinel runs its body and checks none of its registrations."""
        cases = (
            ("re-run against its mutation", {_CHECKED_TEST: IsEvenTest(_DECORATED_TEST).id()}, _DECORATED_TEST),
            ("checks switched off", {CHECKS_OFF: "1"}, _HELPER_WRITTEN_TEST),
        )
        for case, sentinels, test_name in cases:
            with self.subTest(case=case):
                is_even_stub = Mock(return_value=False)
                with patch("tests.mutation_time.test_mutation.is_even", is_even_stub):
                    result = self.run_decorated_test(_KILLED, test_name, sentinels=sentinels)
                self.assertEqual((result.failures, result.errors), ([], []))
                is_even_stub.assert_called_once_with(3)
                self.checked.assert_not_called()

    @kills.replace(mutation_module.sentinels, "(CHECKS_OFF, _CHECKED_TEST)", "(_CHECKED_TEST,)", case=CHECKS_OFF)
    @kills.delete(mutation_module.sentinels, " _CHECKED_TEST", case=_CHECKED_TEST)
    @kills.each(
        (CHECKS_OFF, _CHECKED_TEST),
        lambda case: kills.replace(
            mutation_module.sentinels,
            "for variable in (CHECKS_OFF, _CHECKED_TEST) if (value := os.environ.get(variable)) is not None",
            "for variable, value in os.environ.items()",
            case=case,
        ),
    )
    def test_the_sentinels_hold_each_sentinel_the_environment_sets(self):
        """Test that the sentinels hold either mutation-check sentinel the environment sets, and leave out the rest."""
        for variable, value in ((CHECKS_OFF, "1"), (_CHECKED_TEST, _SUBJECT_TEST_NAME)):
            with self.subTest(variable), patch.dict(os.environ, {variable: value, "OTHER": "x"}, clear=True):
                self.assertEqual(mutation_module.sentinels(), {variable: value})

    @kills.replace(
        _registration,
        'if os.environ.get(_CHECKED_TEST) == self.id() or os.environ.get(CHECKS_OFF) == "1":',
        "if os.environ.get(_CHECKED_TEST) or os.environ.get(CHECKS_OFF):",
    )
    def test_a_test_the_sentinel_does_not_name_checks_its_mutations(self):
        """Test that a decorated test checks its mutations while another test is the one being checked."""
        result = self.run_decorated_test(_KILLED, sentinels={_CHECKED_TEST: _SUBJECT_TEST_NAME})
        self.assertEqual((result.failures, result.errors), ([], []))
        self.checked.assert_called_once()

    @kills.delete(_registration, "@functools.wraps(method)")
    def test_the_decorated_test_reports_as_the_test_it_decorates(self):
        """Test that the wrapper carries the name and the docstring unittest prints for the test it decorates."""
        method = IsEvenTest.test_an_even_number
        wrapped = _registration(_ODD_REPORTED_AS_EVEN)(method)
        self.assertEqual((wrapped.__qualname__, wrapped.__doc__), (method.__qualname__, method.__doc__))


def _stand_in(_test_case: unittest.TestCase, *_args: object) -> None:
    """Stand in for the test that a registration under test decorates."""


class IsEvenPatchedInSetUpTest(unittest.TestCase):
    """Unit tests for deciding whether a number is even, with a patch the set-up enters, which `KillsTest` runs."""

    def setUp(self) -> None:
        """Patch the subject module's attribute until the test's cleanups run."""
        self.enterContext(patch("tests.mutation_time.mutation_subject.is_even"))

    @_KILLS_ODD_REPORTED_AS_EVEN
    def test_an_odd_number(self):
        """Test that an odd number is not even, while the set-up's patch hands the subject module a mock."""
        self.assertFalse(is_even(3))


class IsEvenTableTest(unittest.TestCase):
    """Unit tests for deciding whether a number is even, in tables whose cases a mutation can fail one at a time."""

    def test_odd_numbers(self):
        """Test that three and five are not even."""
        for case, number in (("three", 3), ("five", 5)):
            with self.subTest(case=case):
                self.assertFalse(is_even(number))

    @kills.replace(is_even, _EVEN, _ONLY_THREE, case="three")
    @kills.replace(is_even, _EVEN, "number == 5")
    def odd_numbers_partly_named_by_a_registration(self):
        """Test that three and five are not even, with one registration naming a case and the other naming none."""
        for case, number in (("three", 3), ("five", 5)):
            with self.subTest(case=case):
                self.assertFalse(is_even(number))

    @kills.replace(is_even, _EVEN, _ONLY_THREE, case="three")
    @kills.replace(is_even, _EVEN, "number == 5", case="five")
    @kills.replace(is_even, _EVEN, _ODD, case=OUTSIDE)
    def test_odd_numbers_and_two_each_named_by_a_registration(self):
        """Test that three and five are not even and two is, each case and the last check named by a registration."""
        for case, number in (("three", 3), ("five", 5)):
            with self.subTest(case=case):
                self.assertFalse(is_even(number))
        self.assertTrue(is_even(2))

    @kills.replace(is_even, _EVEN, "False", case="three")
    @kills.replace(is_even, _EVEN, "number == 5", case="five")
    def odd_numbers_against_a_replacement_a_helper_writes(self):
        """Test that three and five are not even, one registration replacing the snippet with what a helper writes."""
        for case, number in (("three", 3), ("five", 5)):
            with self.subTest(case=case):
                self.assertFalse(is_even(number))

    def test_odd_numbers_then_an_even_one(self):
        """Test that three and five are not even, and that two, which the table leaves out, is."""
        for case, number in (("three", 3), ("five", 5)):
            with self.subTest(case=case):
                self.assertFalse(is_even(number))
        self.assertTrue(is_even(2))

    def test_odd_numbers_by_parameters(self):
        """Test that three and five are not even, naming each case by more than one parameter."""
        for number in (3, 5):
            with self.subTest(number=number, parity="odd"):
                self.assertFalse(is_even(number))

    def test_two_then_odd_numbers(self):
        """Test that two is even, before the table tests that three and five are not."""
        self.assertTrue(is_even(2))
        for case, number in (("three", 3), ("five", 5)):
            with self.subTest(case=case):
                self.assertFalse(is_even(number))

    def test_odd_numbers_by_a_shared_message(self):
        """Test that three and five are not even, both cases given the same message."""
        for number in (3, 5):
            with self.subTest("odd", number=number):
                self.assertFalse(is_even(number))

    def test_odd_numbers_twice(self):
        """Test that three and five are not even, running each case twice."""
        for _ in range(2):
            for case, number in (("three", 3), ("five", 5)):
                with self.subTest(case=case):
                    self.assertFalse(is_even(number))

    def test_odd_numbers_in_groups(self):
        """Test that three and five are not even, in a table nested in a table of groups."""
        for group, numbers in (("low", (3,)), ("high", (5,))):
            with self.subTest(group):
                for number in numbers:
                    with self.subTest(number=number):
                        self.assertFalse(is_even(number))

    def test_odd_numbers_by_message(self):
        """Test that three and five are not even, naming each case by its message."""
        for case, number in (("three", 3), ("five", 5)):
            with self.subTest(case):
                self.assertFalse(is_even(number))


class KillsTestLoaderTest(unittest.TestCase):
    """Unit tests for the loader of the tests that carry a kills decorator."""

    def test_only_the_tests_carrying_a_kills_decorator_are_loaded(self):
        """Test that the loader loads only the tests carrying a kills decorator, beneath a patch or not."""
        self.assertEqual(
            sorted(KillsTestLoader().getTestCaseNames(IsEvenTest)),
            sorted(
                (
                    _DECORATED_TEST,
                    _SUBTEST_DECORATED_TEST,
                    "test_an_odd_number_patched_beneath_the_decorator",
                    _PATCHED_ABOVE_TEST,
                    _SEVERAL_MUTATIONS_TEST,
                    _STACKED_TEST,
                    _STACKED_ACROSS_A_PATCH_TEST,
                    "test_an_odd_number_against_a_mutation_that_raises",
                )
            ),
        )
