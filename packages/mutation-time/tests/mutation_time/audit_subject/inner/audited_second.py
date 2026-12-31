"""A test module whose class inherits the mixin's test."""

import unittest

from tests.mutation_time.audit_subject.mixin import SharedTestMixin


class SecondTest(SharedTestMixin, unittest.TestCase):
    """A second test class inheriting the mixin's test."""
