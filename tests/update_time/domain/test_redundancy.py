"""Unit tests for the directives that hold nothing back, and why."""

import unittest

from mutation_time.mutation import kills

from update_time.domain.marker import Scope
from update_time.domain.marker_parser import _IGNORABLE_SCOPES
from update_time.domain.redundancy import DIRECTIVES, Cause, CauseAndConsequence, bound_decides_nothing


class DirectivesTest(unittest.TestCase):
    """Unit tests for the table naming those directives."""

    def test_every_scope_a_marker_holds_back_is_judged_against_the_source(self):
        """Test that every scope a marker can hold back has a row, so a scope added later is judged as the rest are.

        `update` is the one scope without a row: every source resolves a version, so there is no capability it
        could lack. The scopes a comparison item sets, such as `cooldown`, have a row without being ignorable.
        """
        judged = Scope(0)
        for directive in DIRECTIVES:
            judged |= directive.scope
        self.assertEqual(_IGNORABLE_SCOPES & ~judged, Scope.UPDATE)


class CauseAndConsequenceTest(unittest.TestCase):
    """Unit tests for a reason that names a cause and its consequence."""

    @kills.delete(CauseAndConsequence.__str__, ", so {self.consequence}")
    def test_the_reason_reads_as_the_cause_and_its_consequence(self):
        """Test that the reason names the cause first, and then what follows from it for the directive."""
        reason = str(bound_decides_nothing(Cause.PINS_A_COMMIT))
        self.assertEqual(reason, "this reference pins a commit rather than a version, so a bound decides nothing")
