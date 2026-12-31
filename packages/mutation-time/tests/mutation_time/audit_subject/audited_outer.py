"""A test module outside the suite's inner package, whose test registers a mutation."""

import unittest

from mutation_time.mutation import kills

from tests.mutation_time.mutation_subject import is_even


class OuterTest(unittest.TestCase):
    """A test class outside the inner package."""

    @kills.replace(is_even, "number % 2 == 0", "number % 3 == 0")
    def test_outer(self):
        """A test that registers a mutation."""
