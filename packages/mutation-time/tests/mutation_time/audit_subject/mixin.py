"""A mixin whose test registers a mutation, for the test classes of the suite to inherit."""

from mutation_time.mutation import kills

from tests.mutation_time.mutation_subject import is_even


class SharedTestMixin:
    """A mixin holding a test that registers a mutation."""

    @kills.replace(is_even, "number % 2 == 0", "number % 2 != 0")
    def test_shared(self):
        """A test that each class inheriting the mixin holds a copy of."""
