"""Unit tests for the image tag module."""

import unittest

from mutation_time.mutation import kills
from update_time.domain import image_tag
from update_time.domain.image_tag import ImageTag, ranked_aliases


class ImageTagTest(unittest.TestCase):
    """Unit tests for image tags."""

    @kills.replace(
        ImageTag.version,
        r'r"+\1"',
        r'r".\1"',
        "a build number is read as a version component, so 26.0.2_10 sorts above 26.0.2.1_1",
        case="26.0.2_10-jre below 26.0.2.1_1-jre",
    )
    @kills.append(
        ImageTag.version,
        'r"+',
        "b",
        "a build number is compared as text, so build 10 sorts below build 9",
        case="26.0.2_9-jre below 26.0.2_10-jre",
    )
    @kills.delete(
        ImageTag._sort_key,
        "len(self.sortable_suffix_version.release),",
        "a more precise spelling of a suffix's version does not sort above it, so alpine2.3 stays off alpine2.3.0",
        case="python1.3.0-alpine2.3 below python1.3.0-alpine2.3.0",
    )
    def test_sort_tag(self):
        """Test that a tag sorts below one with a more precise suffix version, or with a higher build number."""
        lower_and_higher = (
            ("python1.3.0-alpine2.3", "python1.3.0-alpine2.3.0"),
            ("26.0.2_10-jre", "26.0.2.1_1-jre"),
            ("26.0.2_9-jre", "26.0.2_10-jre"),
        )
        for lower, higher in lower_and_higher:
            with self.subTest(f"{lower} below {higher}"):
                self.assertLess(ImageTag(name=lower), ImageTag(name=higher))

    @kills.replace(
        ImageTag.suffix_label,
        "self._suffix_tag.suffix",
        '""',
        "a suffix's remainder is dropped from its label, so a slim reference drifts onto the fat image",
        case="a suffix that drops the remainder",
    )
    @kills.replace(
        ImageTag._date_spelling,
        '_DATE_SPELLING_PATTERN.sub("0", cast("re.Match[str]", self._match).group("version"))',
        '""',
        "every snapshot spells its date the same way, so a reference on a date moves onto a timestamp",
        case="a dashed date for an undashed one",
    )
    @kills.replace(
        ImageTag._date_spelling,
        'cast("re.Match[str]", self._match).group("version")',
        "str(self.version)",
        "a snapshot's date spelling is read from its parsed version, so an undashed date moves onto a dashed one",
        case="a dashed date for an undashed one",
    )
    @kills.replace(
        image_tag,
        r'r"(?:-|$)(?P<suffix>',
        r'r"-?(?P<suffix>',
        "a date is read from the first eight of a longer run of digits, so a tag naming an hour moves to another",
        case="digits running past a date",
    )
    @kills.replace(
        image_tag,
        r'r"_(\d+)$"',
        r'r"_(\w+)$"',
        "a prerelease label after an underscore is read as a build number, so a reference moves onto a prerelease",
        case="a prerelease after an underscore",
    )
    @kills.replace(
        ImageTag.is_candidate_for,
        "if self.version is None:\n            return False",
        "if False:\n            return False",
        "a listed tag without a version ends the run with a traceback",
        raises="AttributeError: 'NoneType' object has no attribute 'is_prerelease'",
        case="an unparsable version",
    )
    @kills.replace(
        ImageTag.suffix_label,
        "return (self._suffix_tag.prefix, self._suffix_tag.suffix)",
        'return ("", self._suffix_tag.suffix)',
        "a suffix's label is dropped from it, so an alpine reference moves onto a debian image",
        case="another suffix label",
    )
    @kills.force_none(
        ImageTag._is_dated_snapshot,
        "DASHED_SNAPSHOT",
        "a timestamp is read as a release, so a release pin moves onto it",
        case="a timestamp for a release",
    )
    def test_a_tag_that_would_move_the_reference_off_its_line_is_not_a_candidate(self):
        """Test which newer tags the current tag does not update to."""
        cases = {
            "an unparsable version": ("1.3", "1.2.invalid"),
            "a prerelease after an underscore": ("1.3", "1.4_rc1"),
            "another suffix label": ("3.14.6-alpine3.23", "3.15.0-debian12"),
            "a suffix that drops the remainder": ("3.14.6-alpine3.19-slim", "3.15.0-alpine3.19"),
            "a dashed date for an undashed one": ("bookworm-20240110", "bookworm-2024-01-11"),
            "digits running past a date": ("nightly-2026080312", "nightly-2026080412"),
            "a timestamp for a release": ("3.24.1", "2026-02-12-23-06-03"),
        }
        for case, (current, listed) in cases.items():
            with self.subTest(case=case):
                self.assertFalse(ImageTag(name=listed).is_candidate_for(ImageTag(name=current)))

    @kills.replace(
        image_tag,
        r'rf"(?P<prefix>.+-)(?P<version>\d{{8}})',
        r'rf"(?P<prefix>).+-(?P<version>\d{{8}})',
        "a snapshot's prefix leaves out its label, so the reference crosses to another line",
        case="a date",
    )
    @kills.replace(
        image_tag,
        r'(?P<version>\d{{8}}){_LABEL_AFTER_A_DATE}"',
        r'(?P<version>\d{{8}})(?P<suffix>)$"',
        "a date is read only where it ends the tag, so a slim snapshot is not read as one",
        case="a date with a label after it",
    )
    @kills.replace(
        image_tag,
        r'rf"(?P<prefix>(?:.+-)?)(?P<version>\d{{4}}-',
        r'rf"(?P<prefix>)(?:.+-)?(?P<version>\d{{4}}-',
        "a dashed date's prefix leaves out its label, so the reference crosses to another line",
        case="a labelled dashed date",
    )
    @kills.replace(
        image_tag,
        r'(?:-\d{{2}}-\d{{2}}-\d{{2}})?){_LABEL_AFTER_A_DATE}"',
        r'(?:-\d{{2}}-\d{{2}}-\d{{2}})?)(?P<suffix>)"',
        "a dashed date is read wherever it starts the tag, so a slim reference drifts onto the fat image",
        case="a dashed date with a label after it",
    )
    @kills.delete(
        image_tag,
        r"(?:-\d{{2}}-\d{{2}}-\d{{2}})?",
        "a timestamp is read as a date with a label after it, so the reference moves onto another day's build",
        case="a timestamp",
    )
    def test_a_snapshot_is_a_candidate_for_a_snapshot_under_its_own_labels_alone(self):
        """Test that a newer snapshot under the current one's labels is a candidate, and one under others is not."""
        cases = {
            "a date": ("bookworm-20240110", "bookworm-20250101", "trixie-20260803"),
            "a date with a label after it": ("trixie-20260803-slim", "trixie-20261005-slim", "trixie-20261020"),
            "a labelled dashed date": ("x86_64-2023-10-19", "x86_64-2023-10-20", "2023-10-21"),
            "a dashed date with a label after it": ("2023-10-19-slim", "2023-10-20-slim", "2023-10-21"),
            "a timestamp": ("2025-11-14-10-05-32", "2026-02-12-23-06-03", "x86_64-2026-03-01"),
        }
        for case, (current, sibling, other_labels) in cases.items():
            with self.subTest(case=case):
                current_tag = ImageTag(name=current)
                self.assertTrue(ImageTag(name=sibling).is_candidate_for(current_tag))
                self.assertFalse(ImageTag(name=other_labels).is_candidate_for(current_tag))

    @kills.delete(
        ranked_aliases,
        "label.name not in _CHANNEL_LABELS and ",
        "a floating tag keeps its channel label, so `node:lts-alpine` is pinned to a tag that floats on",
    )
    def test_the_alias_carrying_the_variant_ranks_above_the_one_carrying_the_channel(self):
        """Test that the aliases of a floating tag rank the one carrying its variant first, not its channel."""
        aliases = [ImageTag(name=name) for name in ("24-lts", "24-alpine")]
        self.assertEqual(ranked_aliases(ImageTag(name="lts-alpine"), aliases)[0].name, "24-alpine")
