"""Unit tests for the marker a reference carries, and for spelling a directive as the `# update-time:` language does."""

import unittest

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from mutation_time.mutation import kills
from update_time.domain.bound import NO_BOUND, BoundRedundancy, UpdateLevel, Verb, VersionBound
from update_time.domain.marker import Marker, Scope, spell
from update_time.markers.parser import parse_directives

from tests.update_time.domain_objects import bound


class MergeTest(unittest.TestCase):
    """Unit tests for folding two markers into one."""

    def test_raw_texts_concatenate_in_order(self):
        """Test that merging keeps both verbatim directive runs, this marker's first, so the echo reads in order."""
        merged = Marker(raw="allow[update<3.13]").merge(Marker(raw="ignore[yanked]"))
        self.assertEqual(merged.raw, "allow[update<3.13] ignore[yanked]")

    def test_raw_is_excluded_from_equality(self):
        """Test that two markers meaning the same thing compare equal however their directives were spelled."""
        self.assertEqual(Marker(ignored_scopes=Scope.UPDATE, raw="ignore[update]"), Marker(ignored_scopes=Scope.UPDATE))


class DirectiveTest(unittest.TestCase):
    """Unit tests for the directive a marker names when one of its scopes is reported."""

    def test_a_scope_is_named_alone(self):
        """Test that a scope names its own directive alone, and none where the marker does not hold the scope back."""
        for case, (directives, named) in {
            # An `ignore` beside the scope's own directive may hold plenty back, so it is left out.
            "a scope held back beside another": ("ignore[update] ignore[yanked]", "ignore[yanked]"),
            "a live scope": ("set[stale-after=0]", ""),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.marker(directives).scope_directive(Scope.YANKED), named)

    def marker(self, directives: str) -> Marker:
        """Return the marker the directives express."""
        return parse_directives(directives)

    def test_a_threshold_is_named_alone(self):
        """Test that a staleness threshold is named as its own directive, leaving out a directive beside it."""
        marker = self.marker("set[stale-after=90] allow[hash-drift]")
        self.assertEqual(marker.directive_for(Scope.STALE), "set[stale-after=90]")

    def test_a_cooldown_is_named_alone(self):
        """Test that a cooldown is named as its own directive, leaving out a directive beside it."""
        self.assertEqual(self.marker("set[cooldown=30] allow[hash-drift]").cooldown_directive, "set[cooldown=30]")

    def test_every_vulnerable_form_the_marker_carries_is_named(self):
        """Test that each `vulnerable` form is named, the advisories sharing a bracket and sorted within it."""
        marker = self.marker("ignore[vulnerable=CVE-2, vulnerable=CVE-1] set[vulnerability-level=high]")
        self.assertEqual(
            marker.directive_for(Scope.VULNERABLE),
            "ignore[vulnerable=CVE-1, vulnerable=CVE-2] set[vulnerability-level=high]",
        )


class RawTextTest(unittest.TestCase):
    """Unit tests for reading a marker's verbatim directive text back out of its `raw` text."""

    def test_str_is_the_whole_marker(self):
        """Test that a marker renders as the whole of its verbatim directive text, every verb's directives kept."""
        self.assertEqual(str(Marker(raw="ignore[update] allow[hash-drift]")), "ignore[update] allow[hash-drift]")


class BoundRedundancyTest(unittest.TestCase):
    """Unit tests for how the marker's bound is redundant at the current version."""

    @kills.force_none(
        Marker.bound_redundancy_at,
        "self.version_bound.redundancy(current_version)",
        "a bound that decides nothing is never reported as redundant",
    )
    def test_a_bound_deciding_nothing_is_redundant(self):
        """Test that a bound that blocks every update at version 3.12 is redundant there."""
        marker = Marker(version_bound=bound(Verb.IGNORE, "update>=0"))
        self.assertEqual(marker.bound_redundancy_at("3.12"), BoundRedundancy.BLOCKS_ALL)

    @kills.delete(
        Marker.bound_redundancy_at,
        "None if self.version_bound == NO_BOUND else ",
        "every reference without a bound is warned about a bound it does not carry",
    )
    def test_a_marker_without_a_bound_is_not_redundant(self):
        """Test that the unmarked default is not redundant at version 3.12."""
        self.assertIsNone(Marker().bound_redundancy_at("3.12"))


class BoundInForceTest(unittest.TestCase):
    """Unit tests for the bound an update obeys."""

    @kills.replace(
        Marker.bound_at,
        "if self.version_bound == NO_BOUND:\n            return by_level",
        "if self.version_bound == NO_BOUND:\n            return NO_BOUND",
        "a level without a version bound beside it holds nothing back",
    )
    def test_the_level_holds_back_the_updates_above_it(self):
        """Test that the level `minor` keeps a minor update and drops a major one."""
        bound_in_force = Marker().bound_at(UpdateLevel.MINOR)
        self.assertTrue(bound_in_force.keeps(Version("3.9"), "3.2"))
        self.assertFalse(bound_in_force.keeps(Version("4.0"), "3.2"))

    @kills.replace(
        Marker.bound_at,
        "return self.version_bound if by_level == NO_BOUND else joint_bound(by_level, self.version_bound)",
        "return self.version_bound",
        "a version bound beside an update level lets the updates above the level through",
    )
    @kills.replace(
        Marker.bound_at,
        "joint_bound(by_level, self.version_bound)",
        "by_level",
        "an update level lets the versions a version bound beside it drops through",
    )
    def test_the_level_and_a_version_bound_each_hold_back_what_they_drop(self):
        """Test that the level `minor` drops `4.0`, and `ignore[update==3.6]` beside it drops `3.6`."""
        bound_in_force = parse_directives("ignore[update==3.6]").bound_at(UpdateLevel.MINOR)
        self.assertTrue(bound_in_force.keeps(Version("3.5"), "3.2"))
        self.assertFalse(bound_in_force.keeps(Version("3.6"), "3.2"))
        self.assertFalse(bound_in_force.keeps(Version("4.0"), "3.2"))


class SpellBoundTest(unittest.TestCase):
    """Unit tests for spelling a version bound back as the marker directive that expresses it."""

    def test_a_bound_is_spelled_as_its_item_was_written(self):
        """Test that a bound parsed from a marker spells its item as the user wrote it, not normalised.

        The specifier here is a compound one, which PEP 440 normalisation would reorder to `<3.13,>=3.10`.
        """
        self.assertEqual(spell(bound(Verb.ALLOW, "update>=3.10,<3.13")), "allow[update>=3.10,<3.13]")

    def test_a_bound_is_spelled_as_the_directive_expressing_it(self):
        """Test that a bound is spelled as the marker directive that expresses it, whichever verb it carries."""
        cases = (
            (VersionBound(Verb.ALLOW, SpecifierSet("<3.13"), item="update<3.13"), "allow[update<3.13]"),
            (VersionBound(Verb.IGNORE, SpecifierSet(">=3.13"), item="update>=3.13"), "ignore[update>=3.13]"),
        )
        for version_bound, expected in cases:
            with self.subTest(verb=version_bound.verb):
                self.assertEqual(spell(version_bound), expected)

    def test_the_keep_all_bound_is_spelled_as_the_no_op_directive(self):
        """Test that the keep-all NO_BOUND is spelled as the no-op allow[update] directive."""
        self.assertEqual(spell(NO_BOUND), "allow[update]")
