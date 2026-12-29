"""Unit tests for the version bound."""

import unittest

from mutation_time.mutation import kills
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from update_time.domain.bound import (
    NO_BOUND,
    BoundRedundancy,
    UpdateLevel,
    Verb,
    VersionBound,
    _alternative_bound,
    _comparators_bound,
    joint_bound,
    keeping_each,
    level_bound,
    npm_range_bound,
)

from tests.update_time.domain_objects import bound


class VersionBoundTest(unittest.TestCase):
    """Unit tests for the version bound."""

    def test_allow_keeps_only_matching(self):
        """Test that an allow bound keeps versions the specifier matches and drops the rest."""
        version_bound = VersionBound(Verb.ALLOW, SpecifierSet("<3.13"))
        self.assertTrue(version_bound.keeps(Version("3.12.9"), "3.12"))
        self.assertFalse(version_bound.keeps(Version("3.13"), "3.12"))

    def test_ignore_drops_matching(self):
        """Test that an ignore bound drops versions the specifier matches and keeps the rest."""
        version_bound = VersionBound(Verb.IGNORE, SpecifierSet(">=3.13"))
        self.assertFalse(version_bound.keeps(Version("3.13"), "3.12"))
        self.assertTrue(version_bound.keeps(Version("3.12.9"), "3.12"))

    @kills.replace(VersionBound.excludes, "is None or", "is not None and")
    def test_a_bound_excludes_the_versions_it_drops_and_those_it_cannot_read(self):
        """Test that a bound excludes a version it drops and one it cannot read, and not one it keeps."""
        version_bound = VersionBound(Verb.ALLOW, SpecifierSet("<3.13"))
        self.assertTrue(version_bound.excludes("3.13-slim", "3.12-slim"))
        self.assertTrue(version_bound.excludes("latest", "3.12"))
        self.assertFalse(version_bound.excludes("3.12.9", "3.12"))

    def test_an_alternative_bound_keeps_what_any_of_its_bounds_keeps(self):
        """Test that an alternative bound keeps a version one of its bounds keeps, and drops one none of them keeps."""
        version_bound = _alternative_bound(
            VersionBound(Verb.ALLOW, SpecifierSet(">=20,<21")), VersionBound(Verb.ALLOW, SpecifierSet(">=22,<23"))
        )
        self.assertTrue(version_bound.keeps(Version("20.5.0"), "20.1.0"))
        self.assertTrue(version_bound.keeps(Version("22.1.0"), "20.1.0"))
        self.assertFalse(version_bound.keeps(Version("21.0.0"), "20.1.0"))
        self.assertFalse(version_bound.keeps(Version("23.0.0"), "20.1.0"))

    @kills.delete(VersionBound._probe_versions, ", *alternatives")
    def test_an_alternative_bound_excluding_the_versions_between_its_bounds_is_live(self):
        """Test that an alternative bound that drops the versions between its bounds is live rather than redundant."""
        version_bound = _alternative_bound(
            VersionBound(Verb.ALLOW, SpecifierSet("<21")), VersionBound(Verb.ALLOW, SpecifierSet(">=22"))
        )
        self.assertIsNone(version_bound.redundancy("20.1.0"))

    @kills.replace(_alternative_bound, "BLOCK_ALL_UPDATES", "NO_BOUND")
    def test_an_alternative_bound_without_bounds_keeps_nothing(self):
        """Test that an alternative bound without bounds drops every version."""
        self.assertFalse(_alternative_bound().keeps(Version("1.0"), "0.9"))

    def test_is_hashable(self):
        """Test that a bound is hashable, so it can thread through the cached source lookups."""
        self.assertIsInstance(hash(VersionBound(Verb.ALLOW, SpecifierSet("<3.13"))), int)

    def test_redundancy_of_a_bound_at_the_current_version(self):
        """Test that a bound is classified by the versions it keeps from the current version on, without raising."""
        blocks, no_effect = BoundRedundancy.BLOCKS_ALL, BoundRedundancy.NO_EFFECT
        for case, (verb, specifier, current, expected) in {
            "an allow floor at the current version has no effect": (Verb.ALLOW, ">=3.12", "3.12", no_effect),
            "an ignore floor at the current version blocks every update": (Verb.IGNORE, ">=3.12", "3.12", blocks),
            "an allow ceiling below the current version blocks every update": (Verb.ALLOW, "<3.13", "3.14", blocks),
            "an allow ceiling above the current version is live": (Verb.ALLOW, "<3.13", "3.12", None),
            "an ignore range above the current version is live": (Verb.IGNORE, ">=3.13,<3.15", "3.14", None),
            "an allow range above the current version is live": (Verb.ALLOW, ">=3.13,<3.15", "3.12", None),
            "an allow range holding the current version is live": (Verb.ALLOW, ">=3.13,<3.15", "3.14", None),
            "an allow range below the current version blocks every update": (
                Verb.ALLOW,
                ">=3.13,<3.15",
                "3.16",
                blocks,
            ),
            "a wildcard above the current version is live": (Verb.ALLOW, "==3.12.*", "3.11", None),
            "an inclusive ceiling at the current version blocks every update": (Verb.ALLOW, "<=3.12", "3.12", blocks),
            "a post-release current version": (Verb.ALLOW, "<5", "4.15.0.post1", None),
            "a pre-release boundary": (Verb.ALLOW, ">=3.13rc1", "3.12", None),
            "a current version that is not a version": (Verb.ALLOW, "<3.13", "not-a-version", None),
            "a boundary that is not PEP 440": (Verb.ALLOW, "===foobar", "1.0", blocks),
        }.items():
            with self.subTest(case):
                self.assertEqual(VersionBound(verb, SpecifierSet(specifier)).redundancy(current), expected)

    @kills.delete_statement(
        VersionBound._probe_versions, 'probes.add(Version(f"{current.public}+{_SENTINEL_VERSION}"))'
    )
    def test_an_inclusive_ceiling_at_a_version_with_a_build_is_live(self):
        """Test that `allow[update<=26.0.2]` on `26.0.2_9-jre` is live, since it keeps a newer build of 26.0.2."""
        self.assertIsNone(VersionBound(Verb.ALLOW, SpecifierSet("<=26.0.2")).redundancy("26.0.2_9-jre"))

    def test_redundancy_of_image_tag_with_suffix(self):
        """Test that a bound on an image tag with a variant suffix is classified against the tag's main version."""
        version_bound = VersionBound(Verb.ALLOW, SpecifierSet("<3.13"))
        self.assertEqual(version_bound.redundancy("3.14.1-bookworm-slim"), BoundRedundancy.BLOCKS_ALL)
        self.assertIsNone(version_bound.redundancy("3.12.1-bookworm-slim"))

    def test_redundancy_of_image_tag_with_label_prefix(self):
        """Test that a bound on an image tag with a label prefix is classified against the embedded version."""
        version_bound = VersionBound(Verb.ALLOW, SpecifierSet(">=3.12"))
        self.assertEqual(version_bound.redundancy("python3.14"), BoundRedundancy.NO_EFFECT)

    def test_redundancy_of_image_tag_naming_a_dashed_date(self):
        """Test that a bound on a tag such as `2023-10-19-slim` is classified against the whole date, as `20231019`."""
        version_bound = VersionBound(Verb.ALLOW, SpecifierSet("<2024"))
        for tag in ("2023-10-19", "2023-10-19-slim"):
            with self.subTest(tag=tag):
                self.assertEqual(version_bound.redundancy(tag), BoundRedundancy.BLOCKS_ALL)

    def test_redundancy_of_no_bound(self):
        """Test that the keep-all NO_BOUND (an empty specifier) trivially never has an effect."""
        self.assertEqual(NO_BOUND.redundancy("3.12"), BoundRedundancy.NO_EFFECT)


class LevelBoundTest(unittest.TestCase):
    """Unit tests for the level-based version bounds."""

    def test_a_level_keeps_the_updates_up_to_the_level(self):
        """Test that a level keeps the updates of the current line up to that level and drops the rest.

        The two patch-level cases anchor at different versions, pinning that the bound ratchets along as the
        reference advances.
        """
        for level, current_version, kept, dropped in (
            (UpdateLevel.MINOR, "3.12.1", "3.99.0", "4.0.0"),
            (UpdateLevel.PATCH, "3.12.1", "3.12.9", "3.13.0"),
            (UpdateLevel.PATCH, "3.13.0", "3.13.1", "3.14.0"),
        ):
            with self.subTest(level=level, current_version=current_version):
                version_bound = level_bound(level)
                self.assertTrue(version_bound.keeps(Version(kept), current_version))
                self.assertFalse(version_bound.keeps(Version(dropped), current_version))

    def test_missing_components_count_as_zero(self):
        """Test that a component the current version is missing counts as zero, as version comparison pads it."""
        version_bound = level_bound(UpdateLevel.PATCH)
        self.assertTrue(version_bound.keeps(Version("22.0.9"), "22"))
        self.assertFalse(version_bound.keeps(Version("22.1"), "22"))

    def test_anchors_to_the_main_version_of_an_image_tag(self):
        """Test that an image tag with a label prefix or variant suffix is anchored by its main version component."""
        version_bound = level_bound(UpdateLevel.PATCH)
        self.assertTrue(version_bound.keeps(Version("3.14.9"), "3.14.6-alpine3.23"))
        self.assertFalse(version_bound.keeps(Version("3.15.0"), "3.14.6-alpine3.23"))
        self.assertTrue(version_bound.keeps(Version("3.12.9"), "python3.12-slim"))
        self.assertFalse(version_bound.keeps(Version("3.13.0"), "python3.12-slim"))
        self.assertTrue(version_bound.keeps(Version("21.0.9"), "21.0.4_7-jdk"))
        self.assertFalse(version_bound.keeps(Version("21.1.0"), "21.0.4_7-jdk"))

    def test_anchors_to_the_first_numbers_a_version_holds(self):
        """Test that a version PEP 440 cannot read, nor as an image tag, anchors at the first numbers it holds."""
        version_bound = level_bound(UpdateLevel.PATCH)
        self.assertTrue(version_bound.keeps(Version("4.1.999"), "4.1.100.Final"))
        self.assertFalse(version_bound.keeps(Version("4.2.0"), "4.1.100.Final"))

    def test_epoch_is_kept_in_the_anchor(self):
        """Test that a current version with an epoch anchors the bound within that epoch."""
        version_bound = level_bound(UpdateLevel.MINOR)
        self.assertTrue(version_bound.keeps(Version("1!2.9"), "1!2.3"))
        self.assertFalse(version_bound.keeps(Version("1!3.0"), "1!2.3"))

    def test_unparsable_current_version_keeps_every_update(self):
        """Test that a current version without a parsable version can't anchor the bound, leaving updates unbounded."""
        self.assertTrue(level_bound(UpdateLevel.PATCH).keeps(Version("99.0"), "not-a-version"))

    @kills.replace(VersionBound.anchored, "if self.clauses:", "if False:", case="beside a bound with an allow form")
    @kills.replace(
        VersionBound.anchored,
        "keeping_each(self.clauses, current_version)",
        "keeping_each(self.clauses[1:], current_version)",
        case="beside a bound with an allow form",
    )
    @kills.replace(keeping_each, "return BLOCK_ALL_UPDATES", "return NO_BOUND", case="beside a bound without one")
    def test_a_level_beside_a_bound_reads_as_one_specifier(self):
        """Test that a level beside a bound reads as the specifier keeping what both keep, or as none."""
        for case, (version_bound, specifier) in {
            "beside a bound with an allow form": (bound(Verb.ALLOW, "update<1.5"), "<1.5,==1.*"),
            "beside a bound without one": (bound(Verb.IGNORE, "update>=1.2,<1.4"), None),
        }.items():
            with self.subTest(case):
                level_and_bound = joint_bound(level_bound(UpdateLevel.MINOR), version_bound)
                self.assertEqual(level_and_bound.specifier_in_allow_form("1.0"), specifier)


class SpellBoundTest(unittest.TestCase):
    """Unit tests for spelling a version bound back as the marker directive that expresses it."""

    def test_a_bound_is_spelled_as_its_item_was_written(self):
        """Test that a bound parsed from a marker spells its item as the user wrote it, not normalised.

        The specifier here is a compound one, which PEP 440 normalisation would reorder to `<3.13,>=3.10`.
        """
        self.assertEqual(bound(Verb.ALLOW, "update>=3.10,<3.13").directive, "allow[update>=3.10,<3.13]")

    def test_a_bound_is_spelled_as_the_directive_expressing_it(self):
        """Test that a bound is spelled as the marker directive that expresses it, whichever verb it carries."""
        for version_bound, expected in (
            (VersionBound(Verb.ALLOW, SpecifierSet("<3.13"), item="update<3.13"), "allow[update<3.13]"),
            (VersionBound(Verb.IGNORE, SpecifierSet(">=3.13"), item="update>=3.13"), "ignore[update>=3.13]"),
        ):
            with self.subTest(verb=version_bound.verb):
                self.assertEqual(version_bound.directive, expected)

    def test_the_keep_all_bound_is_spelled_as_the_no_op_directive(self):
        """Test that the keep-all NO_BOUND is spelled as the no-op allow[update] directive."""
        self.assertEqual(NO_BOUND.directive, "allow[update]")


class NpmRangeBoundTest(unittest.TestCase):
    """Unit tests for the bound an npm range puts on a version."""

    @kills.append(_comparators_bound, "in comparators", "[:1]", case=">=20 <25")
    @kills.append(npm_range_bound, ".set", "[:1]", case="<21 || >=22")
    @kills.replace(
        _comparators_bound,
        '("", "=")',
        '("=",)',
        raises="packaging.specifiers.InvalidSpecifier: Invalid specifier: '24.22.1'",
        case="24.22.1",
    )
    @kills.delete(
        _comparators_bound,
        ', "="',
        raises="packaging.specifiers.InvalidSpecifier: Invalid specifier: '=24.22.1'",
        case="=24.22.1",
    )
    def test_the_bound_keeps_the_versions_the_range_admits(self):
        """Test that the bound keeps the versions the npm range admits, and drops the others."""
        for spec, kept, dropped in (
            (">=20 <25", ("20.0.0", "24.22.3"), ("19.9.0", "25.0.0")),
            ("<21 || >=22", ("20.1.0", "22.1.0"), ("21.0.0",)),
            ("24.22.1", ("24.22.1",), ("24.22.2",)),
            ("=24.22.1", ("24.22.1",), ("24.22.2",)),
        ):
            with self.subTest(spec=spec):
                bound = npm_range_bound(spec)
                verdicts = {version: bound.keeps(Version(version), "20.0.0") for version in kept + dropped}
                self.assertEqual(verdicts, dict.fromkeys(kept, True) | dict.fromkeys(dropped, False))
