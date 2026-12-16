"""Unit tests for the outcome of a lookup."""

import unittest
from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.primitives import lookup as lookup_module
from update_time.primitives.lookup import DeferredLookup, LookedUp


class LookedUpTest(unittest.TestCase):
    """Unit tests for a lookup made at once."""

    @kills.delete(LookedUp.failure, ", absent=self.absent", case="absent")
    @kills.force_true(LookedUp.failure, "self.absent", case="failed")
    def test_failure_keeps_the_reason_and_whether_the_source_answered_absent(self):
        """Test that a failed lookup, passed on as another type, keeps why it failed and whether it was absent."""
        cases = {
            "absent": LookedUp[str](None, "HTTP 404", absent=True),
            "failed": LookedUp[str](None, "the request failed"),
        }
        for case, found in cases.items():
            with self.subTest(case=case):
                failure: LookedUp[int] = found.failure()
                self.assertEqual(failure, found)


class DeferredLookupTest(unittest.TestCase):
    """Unit tests for a lookup made the first time its outcome is read."""

    @kills.append(
        lookup_module, "@dataclass(frozen=True, init=False", ", eq=False", case="the same function and arguments"
    )
    @kills.delete(DeferredLookup, "    _arguments: tuple[*Arguments]\n", case="another argument")
    @kills.delete(DeferredLookup, "    _look_up: Callable[[*Arguments], LookedUp[T]]\n", case="another function")
    def test_lookups_of_one_function_and_its_arguments_compare_equal(self):
        """Test that lookups calling the same function with the same arguments are equal, also in a set."""
        look_up = Mock()
        lookup = DeferredLookup(look_up, "repository", "tag")
        cases = {
            "the same function and arguments": (DeferredLookup(look_up, "repository", "tag"), True),
            "another argument": (DeferredLookup(look_up, "repository", "other tag"), False),
            "another function": (DeferredLookup(Mock(), "repository", "tag"), False),
        }
        for case, (other, equal) in cases.items():
            with self.subTest(case=case):
                self.assertEqual(lookup == other, equal)
                self.assertEqual(len({lookup, other}), 1 if equal else 2)

    @kills.replace(DeferredLookup, "@cached_property", "@property")
    def test_the_lookup_is_made_once_however_often_its_outcome_is_read(self):
        """Test that reading what a deferred lookup found, and why it found nothing, looks it up once."""
        look_up = Mock(return_value=LookedUp(None, "HTTP 404"))
        lookup = DeferredLookup(look_up, "repository")
        self.assertEqual((lookup.value, lookup.reason), (None, "HTTP 404"))
        look_up.assert_called_once_with("repository")
