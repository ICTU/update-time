"""Unit tests for the version module."""

import unittest

from mutation_time.mutation import kills

from update_time.domain.version import PEP_440, SEMVER, VersionScheme, _semver_order, is_another_build, is_valid


class SemverTest(unittest.TestCase):
    """Unit tests for the semver version scheme."""

    @kills.replace(_semver_order, "int(number) for number", "number for number", case="to a higher release")
    @kills.replace(
        _semver_order, "return release, (1,)", "return release, (0,)", case="from a release to its own pre-release"
    )
    @kills.replace(
        _semver_order,
        '(0, int(part), "") if part.isdigit()',
        "(1, 0, part) if part.isdigit()",
        case="to a pre-release with a lower number",
    )
    @kills.append(_semver_order, "else (", "-", case="to a numeric identifier from an alphanumeric one")
    @kills.replace(
        _semver_order,
        "is None:\n        return None",
        "is None:\n        return (999,), (1,)",
        case="from a version that is not semver",
    )
    @kills.replace(
        _semver_order,
        "is None:\n        return None",
        "is None:\n        return (), (1,)",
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


class IsAnotherBuildTest(unittest.TestCase):
    """Unit tests for telling another build of a package from the same build."""

    def test_a_label_spelled_another_way_names_the_same_build(self):
        """Test that two spellings PEP 440 reads as one label, such as `ubuntu-1` and `ubuntu.1`, name one build."""
        self.assertFalse(is_another_build("1.0+ubuntu-1", "1.1+ubuntu.1"))


class LowestTest(unittest.TestCase):
    """Unit tests for the lowest of several versions."""

    @kills.force_false(VersionScheme.lowest, "self.is_downgrade(lowest, version)", case="the lowest listed later")
    @kills.force_true(VersionScheme.lowest, "self.is_downgrade(lowest, version)", case="the lowest listed first")
    @kills.replace(
        VersionScheme.lowest,
        "self.is_downgrade(lowest, version)",
        "not self.is_downgrade(version, lowest)",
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
        """Test that a version is valid, with or without a `v` before it, and that a string naming none is not."""
        for version, valid in {"1.0": True, "v1.0": True, "nope-1.0": False}.items():
            with self.subTest(version):
                self.assertEqual(is_valid(version), valid)
