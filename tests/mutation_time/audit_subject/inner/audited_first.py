"""A test module whose class inherits the mixin's test and registers a mutation of its own."""

import unittest

from mutation_time.mutation import kills

from tests.mutation_time.audit_subject.mixin import SharedTestMixin
from tests.mutation_time.mutation_subject import is_even


class FirstTest(SharedTestMixin, unittest.TestCase):
    """A test class inheriting the mixin's test."""

    @kills.replace(is_even, "number % 2 == 0", "number % 2 == 1")
    def test_own(self):
        """A test that registers a mutation of its own."""
