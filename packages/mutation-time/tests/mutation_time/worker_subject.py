"""A test module for a worker process of the audit to import, whose tests kill each other's mutations by design."""

import unittest

from mutation_time.mutation import kills


class _Getter[Function]:
    """A decorator that holds the function it decorates, so the function's name leads to the getter."""

    def __init__(self, get: Function) -> None:
        self.get = get


@_Getter
def tripled(value: int) -> int:
    """Return the value tripled."""
    return value * 3


@_Getter
def _negated_triple(value: int) -> int:
    """Return the value tripled and negated, by a snippet the function above holds as well."""
    return -(value * 3)


class _OneTripledTestMixin:
    """A mixin holding a test that registers a mutation."""

    @kills.replace(tripled.get, "value * 3", "value")
    def test_one_tripled(self) -> None:
        """Test that one tripled is three."""
        unittest.TestCase().assertEqual(tripled.get(1), 3)


class TripledTest(_OneTripledTestMixin, unittest.TestCase):
    """Unit tests for tripling a value, by a function that its decorator holds."""

    @kills.replace(_negated_triple.get, "value * 3", "value")
    @kills.replace(tripled.get, "value * 3", "value + 2")
    @kills.replace(tripled.get, "value * 3", "value")
    def test_two_tripled(self):
        """Test that two tripled is six, and negated minus six, which alone kills the first two of its mutations."""
        self.assertEqual(tripled.get(2), 6)
        self.assertEqual(_negated_triple.get(2), -6)
