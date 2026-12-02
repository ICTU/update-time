"""Unit tests for the version module."""

import unittest

from mutation_time.mutation import kills
from update_time.domain.version import PEP_440, SEMVER, _semver_order, _VersionScheme, is_valid


class SemverTest(unittest.TestCase):
    """Unit tests for the semver version scheme."""

    @kills.replace(
        _semver_order,
        "int(number) for number",
        "number for number",
        "semver compares release numbers as text, so 1.10 orders below 1.2",
        case="to a higher release",
    )
    @kills.replace(
        _semver_order,
        "return release, (1,)",
        "return release, (0,)",
        "semver orders a release below its own pre-releases",
        case="from a release to its own pre-release",
    )
    @kills.replace(
        _semver_order,
        '(0, int(part), "") if part.isdigit()',
        "(1, 0, part) if part.isdigit()",
        "semver compares numeric pre-release identifiers as text, so beta.11 orders below beta.2",
        case="to a pre-release with a lower number",
    )
    @kills.append(
        _semver_order,
        "else (",
        "-",
        "semver orders an alphanumeric pre-release identifier below a numeric one",
        case="to a numeric identifier from an alphanumeric one",
    )
    @kills.replace(
        _semver_order,
        "is None:\n        return None",
        "is None:\n        return (999,), (1,)",
        "semver orders a version it cannot read above every other version",
        case="from a version that is not semver",
    )
    @kills.replace(
        _semver_order,
        "is None:\n        return None",
        "is None:\n        return (), (1,)",
        "semver orders a version it cannot read below every other version",
        case="to a version that is not semver",
    )
    def test_a_downgrade_is_a_move_to_a_version_semver_orders_lower(self):
        """Test that a move is a downgrade where semver orders the new version below the version."""
        cases = {
            "to a higher release": ("1.2", "1.10", False),
            "from a release to its own pre-release": ("1.0.0", "1.0.0-alpha.beta", True),
            "to a pre-release with a lower number": ("1.0.0-beta.11", "1.0.0-beta.2", True),
            "to a numeric identifier from an alphanumeric one": ("1.0.0-alpha.beta", "1.0.0-alpha.1", True),
            "from a version that is not semver": ("next", "1.0.0", False),
            "to a version that is not semver": ("1.0.0", "latest", False),
        }
        for case, (version, new_version, downgrade) in cases.items():
            with self.subTest(case):
                self.assertEqual(SEMVER.is_downgrade(version, new_version), downgrade)


class LowestTest(unittest.TestCase):
    """Unit tests for the lowest of several versions."""

    @kills.force_false(
        _VersionScheme.lowest,
        "self.is_downgrade(lowest, version)",
        "the lowest of several versions is the one listed first",
        case="the lowest listed later",
    )
    @kills.force_true(
        _VersionScheme.lowest,
        "self.is_downgrade(lowest, version)",
        "the lowest of several versions is the one listed last",
        case="the lowest listed first",
    )
    @kills.replace(
        _VersionScheme.lowest,
        "self.is_downgrade(lowest, version)",
        "not self.is_downgrade(version, lowest)",
        "the scheme skips a version it cannot read when it picks the lowest",
        case="versions the scheme does not order",
    )
    def test_the_lowest_is_the_version_the_scheme_orders_below_the_others(self):
        """Test that the lowest is the version the scheme orders below the others, the first where it orders none."""
        cases = {
            "the lowest listed first": (["1.1", "1.4", "1.2"], "1.1"),
            "the lowest listed later": (["1.4", "1.2", "1.1"], "1.1"),
            "versions the scheme does not order": (["main", "1.1"], "main"),
        }
        for case, (versions, lowest) in cases.items():
            with self.subTest(case):
                self.assertEqual(PEP_440.lowest(versions), lowest)


class IsValidTest(unittest.TestCase):
    """Unit tests for the is_valid version checker."""

    def test_is_valid(self):
        """Test that a valid version is reported as valid."""
        self.assertTrue(is_valid("1.0"))

    def test_is_invalid(self):
        """Test that an invalid version is reported as invalid."""
        self.assertFalse(is_valid("nope-1.0"))

    def test_v_prefix_is_allowed(self):
        """Test that a version with a v-prefix is valid."""
        self.assertTrue(is_valid("v1.0"))
