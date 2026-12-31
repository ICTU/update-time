"""An image tag: its version axes, its labels, its snapshot date, and how its aliases rank to pin a floating tag."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property, total_ordering
from typing import Final, cast
lazy from collections.abc import Mapping

from packaging.version import Version

lazy from update_time.primitives.lookup import Lookup

from .dependency import UNDATED
from .release import Release
from .version import LOWEST_VERSION, MAIN_VERSION, parsed_version

# The tag Docker resolves a reference naming no tag to, which floats like any other channel.
DEFAULT_TAG: Final[str] = "latest"

# The labels naming a channel the registry re-points rather than a variant of the image. A version tag can
# carry one — `24-lts` names whichever 24 release is the LTS one — so a pin keeping it would float on.
_CHANNEL_LABELS: Final[frozenset[str]] = frozenset({DEFAULT_TAG, "lts", "stable", "edge"})

# What orders the aliases of one digest: the version, how precisely it is spelled, the version of each variant
# label the floating tag asked for, and the shorter name last.
type _AliasKey = tuple[Version, int, tuple[Version, ...], int]

# A label after a snapshot's date, such as the `slim` of `trixie-20260803-slim`. A dash separates it from the date.
_LABEL_AFTER_A_DATE: Final[str] = r"(?:-|$)(?P<suffix>.*)$"

# A snapshot named by the date it was built, such as `2023-10-20`, or by the date and time, such as
# `2026-02-12-23-06-03`, after an optional label, such as the `x86_64-` of `x86_64-2023-10-20`. Its version is the
# date with the dashes dropped. The tag pattern would read its year as the version and the rest as a suffix, so this
# is tried first.
DASHED_SNAPSHOT: Final[re.Pattern[str]] = re.compile(
    rf"(?P<prefix>(?:.+-)?)(?P<version>\d{{4}}-\d{{2}}-\d{{2}}(?:-\d{{2}}-\d{{2}}-\d{{2}})?){_LABEL_AFTER_A_DATE}"
)

# The structure of an image tag: an optional non-numeric label prefix, a version, and an optional suffix, e.g.
# `python3.12-bookworm-slim` -> prefix `python`, version `3.12`, suffix `bookworm-slim`. Prefix and version both
# exclude `-`, so the version ends where the suffix begins; numeric-leading tags (`3.12-slim`) get an empty prefix.
# Tags without a version (e.g. `bookworm-slim`) don't match at all; `version` still validates the match with packaging.
# The prefix class is possessive (`*+`) for the same reason `MAIN_VERSION` is: the engine never backtracks across
# it to salvage a failing match, which keeps matching linear.
_TAG: Final[re.Pattern[str]] = re.compile(rf"(?P<prefix>[^\d-]*+)(?P<version>{MAIN_VERSION})-?(?P<suffix>.*)$")

# A snapshot named by the date it was built, such as `bookworm-20260803`, after the label of its line. `_TAG` reads no
# version in one, its prefix admitting no dash, so the label is read as the prefix here and the date as the version,
# which puts such a snapshot on the line its label names.
_DATED_SNAPSHOT: Final[re.Pattern[str]] = re.compile(rf"(?P<prefix>.+-)(?P<version>\d{{8}}){_LABEL_AFTER_A_DATE}")

# A build number after the version, such as the `_10` of `26.0.2_10`. PEP 440 spells it as a local version, `+10`,
# which orders the builds of one version and leaves the version itself at `26.0.2`.
_BUILD_NUMBER: Final[re.Pattern[str]] = re.compile(r"_(\d+)$")

# What orders two tags: each version axis, and the number of components it is spelled with.
type _SortKey = tuple[Version, Version, int, int]

# A digit of a snapshot's date. The date's spelling writes each one as `0`, so two dates spelled alike compare equal.
_DATE_SPELLING_PATTERN: Final[re.Pattern[str]] = re.compile(r"\d")


def newest_image_release(pushes: Mapping[str, datetime]) -> Release | None:
    """Return the release that the newest of the tags' pushes made, or None where no tag was pushed.

    A tag is pushed together with the tags serving the same image, so one push date is shared by a tag naming a
    version and its aliases. The release is named by the most precise of them, `3.14.7` rather than the `latest` or
    `3` beside it. Where no tag pushed at that moment names a version, the release is named by the tag itself, such as
    the `dev` of an image tagged `dev` and `prod`.
    """
    if not pushes:
        return None
    published = max(pushes.values())
    pushed_together = [ImageTag(name=name) for name, pushed in pushes.items() if pushed == published]
    most_precise = max(pushed_together, key=lambda tag: tag._alias_key(labels=[]))  # noqa: SLF001 — another tag of the same class
    return Release(version=most_precise.name, published=published)


@total_ordering
@dataclass(frozen=True, kw_only=True)
class ImageTag:
    """An image tag: name-only when listed, with a digest and (Docker Hub only) push date once resolved."""

    name: str
    digest: str = ""
    pushed: Lookup[datetime] = UNDATED  # When Docker Hub says the tag was pushed, or why it could not say

    def __str__(self) -> str:
        """Return the tag as the registry spells it."""
        return self.name

    def __lt__(self, other: ImageTag) -> bool:
        """Order tags by version axes (main version, then embedded suffix version), so candidates sort newest-first.

        This flat ordering picks the highest candidate; `is_newer_or_equal` is the separate axis-wise check that
        decides candidacy.
        """
        return self._sort_key < other._sort_key

    @property
    def _sort_key(self) -> _SortKey:
        """Return what orders tags newest-first: both version axes, and how precisely each of them is spelled.

        Tags whose versions are equal are ordered by precision, so 1.3 sorts below 1.3.0. Tags differing in a label
        alone share a key, which is a tie the aliases of one digest are ordered on separately.
        """
        return (
            self.sortable_version,
            self.sortable_suffix_version,
            len(self.sortable_version.release),
            len(self.sortable_suffix_version.release),
        )

    @property
    def sortable_version(self) -> Version:
        """Return the tag's version, or the lowest sentinel when it has none, for ordering and comparison."""
        return self.version or LOWEST_VERSION

    @cached_property
    def version(self) -> Version | None:
        """Return the parsed version, or None if the tag does not contain a valid version.

        A leading label prefix (e.g. the `python` in `python3.12`) is stripped before parsing the version. A date drops
        its dashes, so `2023-10-20` reads as `20231020`, and `2026-02-12-23-06-03` as `20260212230603`. A build number
        reads as a local version, so `26.0.2_10` reads as `26.0.2+10`.
        """
        if not (match := self._match):
            return None
        return parsed_version(_BUILD_NUMBER.sub(r"+\1", match.group("version").replace("-", "")))

    @cached_property
    def _match(self) -> re.Match[str] | None:
        """Parse the tag name into its prefix, version, and suffix once, or None when the tag has no version."""
        return DASHED_SNAPSHOT.match(self.name) or _TAG.match(self.name) or _DATED_SNAPSHOT.match(self.name)

    @property
    def sortable_suffix_version(self) -> Version:
        """Return the embedded suffix version, or the lowest sentinel when the suffix has none, for ordering."""
        return self._suffix_tag.sortable_version

    @cached_property
    def _suffix_tag(self) -> ImageTag:
        """Parse the suffix as a tag in its own right: it has the same shape (a label, a version, a remainder).

        This gives the suffix a second, independent version axis, e.g. the `3.23` in `alpine3.23`.
        """
        return ImageTag(name=self.suffix)

    @property
    def suffix(self) -> str:
        """Return the non-version suffix of the tag (e.g., 'slim' in '3.12-slim'), or empty string if none."""
        return self._match.group("suffix") if self._match else ""

    @property
    def is_floating(self) -> bool:
        """Return whether the tag names a channel rather than a version, such as `latest` or `lts-alpine`."""
        return self.version is None and not any(character.isdigit() for character in self.name)

    def is_candidate_for(self, current: ImageTag) -> bool:
        """Return whether this tag (known by name only) is a possible update of the current tag."""
        if self.version is None:
            return False  # Ignore tags if the version is not valid
        if self.version.is_prerelease:
            return False  # Ignore tags if the version is a prerelease
        if self._date_spelling != current._date_spelling:
            return False  # Ignore a snapshot for a release and vice versa, and a timestamp for a date and vice versa
        if self.prefix != current.prefix:
            return False  # Ignore tags with a different prefix so e.g. python3.x isn't replaced by pypy3.x
        if self.suffix_label != current.suffix_label:
            return False  # Ignore tags whose suffix label differs so we don't change e.g. fat to slim, or alpine to fat
        return self.is_newer_or_equal(current)

    @property
    def _date_spelling(self) -> str | None:
        """Return how the snapshot spells its date, as `0000-00-00` for `2023-10-20`, or None for a release."""
        if not self._is_dated_snapshot:
            return None
        return _DATE_SPELLING_PATTERN.sub("0", cast("re.Match[str]", self._match).group("version"))

    @property
    def _is_dated_snapshot(self) -> bool:
        """Return whether the tag's version is a date rather than a release.

        A repository can publish dated snapshots of a development branch beside its releases, in one tag namespace.
        Examples are `20260805`, `bookworm-20260803`, and `2026-02-12-23-06-03`.
        """
        if cast("re.Match[str]", self._match).re is DASHED_SNAPSHOT:
            return True
        release = cast("Version", self.version).release
        if len(release) != 1:
            return False
        try:
            date.fromisoformat(str(release[0]))
        except ValueError:
            return False
        return True

    @property
    def prefix(self) -> str:
        """Return the label before the version, as `python` in `python3.12` or `x86_64-` in `x86_64-2023-10-20`."""
        return self._match.group("prefix") if self._match else ""

    @property
    def suffix_label(self) -> tuple[str, str]:
        """Return the non-version part of the suffix, which must match exactly to prevent variant drift.

        The two strings are the parts of the suffix around its embedded version: the label before it and the
        remainder after it (`alpine3.19-slim` -> `('alpine', 'slim')`, `alpine3.23` -> `('alpine', '')`). Returning
        them as a pair keeps them comparable without a separator that could collide. A suffix without an embedded
        version has no version to strip, so its whole string is the label (and the second string is empty), and the
        check reduces to an exact-suffix match (`slim` still only matches `slim`).
        """
        if self._suffix_tag.version is None:
            return (self.suffix, "")
        return (self._suffix_tag.prefix, self._suffix_tag.suffix)

    def is_newer_or_equal(self, tag: ImageTag) -> bool:
        """Return whether this tag is at least as new as `tag` on every version axis.

        A tag's version axes are its main version and, recursively, the version embedded in its suffix (`alpine3.23`).
        """
        if tag.sortable_version > self.sortable_version:
            return False  # This version axis would go down.
        if not (self.suffix or tag.suffix):
            return True  # Neither side has a suffix, so there is no deeper version axis to compare.
        return self._suffix_tag.is_newer_or_equal(tag._suffix_tag)

    def is_another_spelling_of(self, current: ImageTag) -> bool:
        """Return whether this candidate names the current version under another spelling, `3.12.0` for `3.12`.

        `is_newer_or_equal` tells equality here, since a candidate is never older than the current tag (see
        `is_candidate_for`).
        """
        return self.name != current.name and current.is_newer_or_equal(self)

    def ranked_aliases(self, aliases: list[ImageTag]) -> list[ImageTag]:
        """Return the aliases naming a version of the image, the one to pin the reference to first.

        An alias whose label prefix differs names a version of something the image bundles rather than of the image —
        `php8.3` and `jdk25` are the PHP and JDK the build carries — so it is passed over, as `is_candidate_for` passes
        over such a tag when updating a version pin.

        `_alias_rank` ranks the rest by the labels of the floating tag that name a variant of the image, rather than a
        channel it follows. A label no alias carries names a channel, and requiring it would leave no alias to pick
        from, so it is left out. A label in `_CHANNEL_LABELS` is left out even where an alias carries it: keeping it
        would pin the reference to a tag that floats on, `node:lts-alpine` landing on the `24-lts` that follows
        whichever 24 release is the LTS one instead of on `24-alpine`. Aliases that rank alike keep their order.
        """
        concrete = [alias for alias in aliases if alias.version is not None and alias.prefix == self.prefix]
        labels = [
            label.name
            for label in self._labels
            if label.name not in _CHANNEL_LABELS and any(alias._carries(label.name) for alias in concrete)  # noqa: SLF001 — another tag of the same class
        ]
        return sorted(concrete, key=lambda alias: alias._alias_rank(labels), reverse=True)  # noqa: SLF001 — another tag of the same class

    @property
    def _labels(self) -> tuple[ImageTag, ...]:
        """Return the tag's dash-separated labels, each parsed as a tag in its own right."""
        return tuple(ImageTag(name=part) for part in self.name.split("-"))

    def _alias_rank(self, labels: list[str]) -> tuple[int, _AliasKey]:
        """Return what ranks the aliases of one digest: the variant labels the alias carries, then `_alias_key`.

        A floating tag's labels are kept where an alias carries them, so an alias carrying more of them outranks one
        carrying fewer, and a tag whose labels no single alias carries together still lands on one carrying some.
        """
        return sum(self._carries(label) for label in labels), self._alias_key(labels)

    def _carries(self, label: str) -> bool:
        """Return whether the tag's name holds the label as a label of its own, with or without a version attached.

        A label carries a version of its own where the variant it names is versioned — `alpine3.24` is the `alpine`
        variant on Alpine 3.24 — and such a label names `alpine` as much as the bare label does.
        """
        return any(part.name == label or (part.version is not None and part.prefix == label) for part in self._labels)

    def _alias_key(self, labels: list[str]) -> _AliasKey:
        """Return what orders the aliases of one digest, so the highest is the one to pin the reference to.

        The key is the version, then how precisely it is spelled, then the version of each label the floating tag
        asked for, and last the shorter name.
        """
        variants = tuple(self._variant_version(label) for label in labels)
        return (self.sortable_version, len(self.sortable_version.release), variants, -len(self.name))

    def _variant_version(self, label: str) -> Version:
        """Return the version the tag attaches to the label, or the lowest sentinel when it attaches none."""
        versions = [part.version for part in self._labels if part.prefix == label and part.version is not None]
        return max(versions, default=LOWEST_VERSION)
