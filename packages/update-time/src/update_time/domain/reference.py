"""References as a file records them, what a source resolved for them, and whether a hash pin drifted."""

import re
from dataclasses import dataclass, field, fields, replace
from enum import Enum, StrEnum
from typing import Self
lazy from collections.abc import Iterable, Sequence

from update_time.primitives.digest import COMMIT_SHA
from update_time.primitives.iterables import by_key
lazy from update_time.primitives.location import Location

from .bound import MAX_UPDATE_LEVEL, UpdateLevel, VersionBound, level_bound
from .cooldown import COOLDOWN
from .dependency import DependencyVersion, PinnedDependency
from .marker import NO_MARKER, Marker, Override, Scope
from .name import DependencyName, normalized_python_name
from .project import NO_PROJECT, Project
from .staleness import STALE_AFTER
from .vulnerability import VULNERABILITY_LEVEL
lazy from .version import VersionString


@dataclass(frozen=True)
class Reference:
    """A reference holds what a file records: a dependency, the version it is pinned to, its line, and its marker.

    The line is part of the reference because every report about one names where to edit it, so the two are never
    apart for long.

    `current_sha` is the hash pin the reference records: the commit SHA of a GitHub Action `uses:` or a pre-commit
    hook `rev:`, or the digest of an image. It is empty for a reference that does not record one.
    `can_hold_a_hash_pin` says whether the reference's syntax has a place for one. A subclass declares its own fields
    keyword-only, because these carry a default and Python refuses the class otherwise.

    The marker holds the `# update-time:` directives steering what happens to the reference. It defaults to a marker
    that holds nothing back. A reference carries that default where it does not have a line of its own to hold one.
    """

    dependency: DependencyName
    current_version: VersionString
    location: Location
    current_sha: str = ""
    can_hold_a_hash_pin: bool = False
    marker: Marker = field(default=NO_MARKER, kw_only=True)

    @classmethod
    def from_reference(cls, reference: Reference, **resolved: object) -> Self:
        """Return this kind of reference, carrying what it shares with the given one and what a source resolved."""
        shared = {attribute.name for attribute in fields(cls)} & {attribute.name for attribute in fields(reference)}
        values = {name: getattr(reference, name) for name in shared}
        values.update(resolved)
        return cls(**values)

    @property
    def pinned(self) -> PinnedDependency:
        """Return the dependency and the version this reference pins it to."""
        return PinnedDependency(self.dependency, self.current_version)

    @property
    def declaration(self) -> tuple[Location, DependencyName]:
        """Return what tells this reference's declaration apart: its location, and the dependency it declares there."""
        return self.location, self.dependency

    @property
    def cooldown_days(self) -> int:
        """Return the number of days the reference holds back what was published: its own cooldown, or the run's."""
        return self.marker.cooldown.value_or(COOLDOWN.get())

    @property
    def stale_after(self) -> int:
        """Return the number of days the reference is checked for staleness against: its own, or the run's."""
        return self.marker.stale.value_or(STALE_AFTER.get())

    @property
    def vulnerability_level(self) -> str:
        """Return the risk level the reference is warned about vulnerabilities from: its own, or the run's."""
        return self.marker.vulnerable.value_or(VULNERABILITY_LEVEL.get())

    @property
    def bound_in_force(self) -> VersionBound:
        """Return the bound the reference's update obeys, at the reference's level (see `Marker.bound_at`)."""
        return self.marker.bound_at(self.max_update_level)

    @property
    def max_update_level(self) -> UpdateLevel:
        """Return the highest level of update the reference takes: its own, or the run's."""
        return level_in_force(self.marker)

    @property
    def names_a_full_sha(self) -> bool:
        """Return whether the reference names a full commit SHA alone, without a comment naming a version or ref."""
        return re.fullmatch(COMMIT_SHA, self.current_version) is not None

    @property
    def lacks_a_hash_pin(self) -> bool:
        """Return whether the reference has a place for a hash pin, but records none."""
        return self.can_hold_a_hash_pin and not self.current_sha

    def at_versions(self, versions: Iterable[VersionString]) -> list[Self]:
        """Return this reference once at each of the versions."""
        return [replace(self, current_version=version) for version in versions]

    def hash_drifted(self, resolved: str) -> bool:
        """Return whether the reference records a hash pin that differs from the resolved hash."""
        return bool(resolved) and bool(self.current_sha) and resolved != self.current_sha

    def excludes_by_bound(self, version: VersionString) -> bool:
        """Return whether the bound the reference's marker sets excludes the version."""
        return self.marker.version_bound.excludes(version, self.current_version)

    def excludes_by_level(self, version: VersionString) -> bool:
        """Return whether the highest level of update the reference takes excludes the version."""
        return level_bound(self.max_update_level).excludes(version, self.current_version)

    def is_held_back_by(self, bound: VersionBound) -> bool:
        """Return whether the bound holds the reference back, where its marker does not hold the update back already."""
        return bound.redundancy(self.current_version) is None and not self.marker.ignores(Scope.UPDATE)


def level_in_force(marker: Marker) -> UpdateLevel:
    """Return the highest level of update the marker lets a reference take: its own, or the run's."""
    return marker.max_update_level.value_or(MAX_UPDATE_LEVEL.get())


@dataclass(frozen=True, kw_only=True)
class DriftedPin(Reference):
    """A hash pin that no longer matches what it points at: its kind, and the hash it now resolves to."""

    kind: DriftKind
    new_sha: str


@dataclass(frozen=True, kw_only=True)
class ResolvedReference(Reference):
    """A resolved reference carries the version and the project a source resolved for it.

    The version is the one the run leaves the reference on. That is the new version when the run updated the
    reference, and the current version otherwise.
    """

    version: DependencyVersion
    project: Project = NO_PROJECT

    @property
    def version_moved(self) -> bool:
        """Return whether the version resolved for the reference differs from the one the reference records."""
        return self.version.version != self.current_version


def combined_marker(references: Sequence[Reference], current_version: VersionString) -> Marker:
    """Return the references' markers combined into one, for a reference at the current version (see `Marker.combined`).

    The strictest level applies. Where a marker sets a cooldown, the longest cooldown applies. The run's level and
    cooldown count for a reference that sets none.
    """
    marker = Marker.combined([reference.marker for reference in references], current_version)
    if references:
        strictest = max(references, key=lambda reference: reference.max_update_level)
        level = Override(strictest.max_update_level, strictest.marker.max_update_level.directive)
        marker = replace(marker, max_update_level=level)
    if marker.cooldown.value is None:
        return marker
    longest = max(references, key=lambda reference: reference.cooldown_days)
    return replace(marker, cooldown=Override(longest.cooldown_days, longest.marker.cooldown.directive))


def by_python_package[ReferenceT: Reference](
    declarations: Iterable[ReferenceT],
) -> dict[DependencyName, list[ReferenceT]]:
    """Return the declarations grouped by the normalized name of their Python package, however each one spells it."""
    return by_key(declarations, lambda declaration: normalized_python_name(declaration.dependency))


class RefKind(StrEnum):
    """A kind of git ref: a tag, a branch, an abbreviated commit SHA, or a ref of unknown kind."""

    TAG = "tag"
    BRANCH = "branch"
    SHORT_COMMIT_SHA = "short commit SHA"
    REF = "ref"


class DriftKind(Enum):
    """A kind of hash pin that can drift: a digest, or the commit that a tag, a branch, or a ref of unknown kind names.

    A commit drifts as the ref naming it moves, so its kind is the kind of that ref, and `DriftKind(ref)` looks it up.
    """

    DIGEST = None
    TAG = RefKind.TAG
    BRANCH = RefKind.BRANCH
    REF = RefKind.REF

    @property
    def separator(self) -> str:
        """Return the separator before the version that the drifted reference names."""
        return ":" if self is DriftKind.DIGEST else "@"

    @property
    def noun(self) -> str:
        """Return the word naming the kind of drift: the kind of ref that moved, or the digest."""
        return self.ref or "digest"

    @property
    def ref(self) -> RefKind | None:
        """Return the kind of the ref whose move drifts the pin, or None for a digest."""
        return self.value
