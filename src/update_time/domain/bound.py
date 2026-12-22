"""A reference's bound on its updates, the getter resolving a new version within one, and a directive's spelling."""

import enum
import itertools
import re
from dataclasses import dataclass, field
from typing import Final
lazy from collections.abc import Callable, Iterable

from nodesemver import Comparator, make_range
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from update_time.primitives.environment import EnvVar

from .dependency import DependencyVersion, PinnedDependency
from .image_tag import DASHED_SNAPSHOT, ImageTag
from .version import VERSION_NUMBERS, VersionString, parsed_version

# A getter of the version to update a pinned dependency to. The bound limits the candidates by version, and the
# cooldown in days limits them by age.
type NewVersionGetter = Callable[[PinnedDependency, VersionBound, int], DependencyVersion]


# A version higher than any real one, used to probe whether a bound caps anything above the current version.
_SENTINEL_VERSION: Final[Version] = Version("9" * 18)

# A version's first numbers end at a qualifier PEP 440 cannot read, such as the `.Final` of `4.1.100.Final`.
_NUMBERS: Final[re.Pattern[str]] = re.compile(VERSION_NUMBERS)


def _parse_version(version: VersionString) -> Version | None:
    """Parse the version, the version of the image tag it spells, or the first numbers it holds, if any.

    An image tag reads as its candidates read, so a date with dashes reads without them, and a build number reads as a
    local version.
    """
    if DASHED_SNAPSHOT.match(version) is None and (parsed := parsed_version(version)) is not None:
        return parsed
    if (tagged := ImageTag(name=version).version) is not None:
        return tagged
    numbers = _NUMBERS.search(version)
    return None if numbers is None else Version(numbers.group())


class BoundRedundancy(enum.StrEnum):
    """The two ways a version bound can be redundant for the current version (see `VersionBound.redundancy`)."""

    NO_EFFECT = "never has an effect"  # The bound admits the current version and everything above it.
    BLOCKS_ALL = "blocks every update"  # The bound admits neither the current version nor anything above it.


class Verb(enum.StrEnum):
    """The verbs of the marker language: `allow` keeps what it names, `ignore` drops it, and `set` sets a value."""

    ALLOW = "allow"
    IGNORE = "ignore"
    SET = "set"

    def directive(self, item: str) -> str:
        """Return the directive of this verb and the item, as the language spells it: `ignore[yanked]`."""
        return f"{self}[{item}]"


class UpdateLevel(enum.IntEnum):
    """The levels of update, each valued with the position of the version component it changes."""

    MAJOR = 0
    MINOR = 1
    PATCH = 2

    def __str__(self) -> str:
        """Return the level as the language spells it, such as `minor`."""
        return self.name.lower()


# The update levels, keyed by their spelling.
UPDATE_LEVELS: Final[frozendict[str, UpdateLevel]] = frozendict({str(level): level for level in UpdateLevel})

# Private channel that passes --max-update-level from the CLI to the updater subprocesses.
MAX_UPDATE_LEVEL: Final[EnvVar[UpdateLevel]] = EnvVar(
    "_UPDATE_TIME_MAX_UPDATE_LEVEL", default=UpdateLevel.MAJOR, parse=UPDATE_LEVELS.__getitem__
)


# The operator keeping exactly the versions a clause with the other operator drops, so the bound an `ignore` item
# draws on one side can be written as the specifier of the versions it keeps.
_COMPLEMENTS: Final[frozendict[str, str]] = frozendict(
    {">=": "<", ">": "<=", "<": ">=", "<=": ">", "==": "!=", "!=": "=="}
)


@dataclass(frozen=True)
class VersionBound:
    """A constraint on the versions a reference may update to: keep the candidates it matches, or drop them.

    The bound holds one of four forms. A `specifier` is absolute (`update<3.13`). A `level` keeps the updates up to
    it, relative to whatever version is currently pinned (see `anchored`). A `joint_bound` holds `clauses`, and keeps
    what each of them keeps. An `_alternative_bound` holds `alternatives`, and keeps what any of them keeps.
    `redundancy` reads the specifiers of the alternatives, but not of the clauses. The `item` is the text its creator
    spelled, compared as no part of the bound, so two spellings of one bound are equal and cache alike.
    """

    verb: Verb
    specifier: SpecifierSet | None = None
    level: UpdateLevel | None = None
    item: str = field(compare=False, default="")
    clauses: tuple[VersionBound, ...] = ()
    alternatives: tuple[VersionBound, ...] = ()

    @property
    def directive(self) -> str:
        """Return the bound as the directive that expresses it, e.g. `allow[update<3.13]`."""
        return self.verb.directive(self.item)

    def specifier_in_allow_form(self, current_version: VersionString) -> str | None:
        """Return the specifier an `allow[update…]` item would carry to keep the same versions, or None if none can.

        The bound is anchored to the current version first (see `anchored`).
        """
        bound = self.anchored(current_version) or NO_BOUND
        if bound.verb is Verb.ALLOW:
            return str(bound.specifier)
        clauses = list(bound.specifier or ())
        if len(clauses) != 1 or clauses[0].operator not in _COMPLEMENTS:
            return None
        return f"{_COMPLEMENTS[clauses[0].operator]}{clauses[0].version}"

    def anchored(self, current_version: VersionString) -> VersionBound | None:
        """Return the bound as an absolute one, anchoring a level-based or joint bound to the current version.

        A level-based bound may not change the components before its level, which a `==<prefix>.*` specifier pins.
        So the level `patch` on `3.12.1` resolves to `==3.12.*`, and on `3.13.0` to `==3.13.*`. A missing component
        counts as zero, so the level `patch` on `22` resolves to `==22.0.*`. A level-based bound resolves to None where
        the current version will not parse.

        A joint bound resolves to the bound keeping what each of its clauses keeps, which blocks every update where no
        specifier can say which versions those are (see `keeping_each`).
        """
        if self.clauses:
            return keeping_each(self.clauses, current_version)
        if (level := self.level) is None:
            return self
        if (current := _parse_version(current_version)) is None:
            return None
        release = current.release + (0,) * (level - len(current.release))
        epoch = f"{current.epoch}!" if current.epoch else ""
        specifier = f"=={epoch}{'.'.join(str(component) for component in release[:level])}.*"
        return VersionBound(Verb.ALLOW, SpecifierSet(specifier))

    def redundancy(self, current_version: VersionString) -> BoundRedundancy | None:
        """Classify the bound for the current version, or None when it is live (bounds some updates but not all).

        "Every version above" is sampled per region rather than enumerated (see `_probe_versions`), so
        `allow[update>=3.13,<3.15]` on a `3.12` pin comes out live rather than blocking.
        """
        if (current := _parse_version(current_version)) is None:
            return None
        keeps_above = [self.keeps(version, current_version) for version in self._probe_versions(current)]
        if self.keeps(current, current_version) and all(keeps_above):
            return BoundRedundancy.NO_EFFECT
        if not any(keeps_above):
            return BoundRedundancy.BLOCKS_ALL
        return None

    def keeps(self, version: Version, current_version: VersionString) -> bool:
        """Return whether a candidate version survives the bound for a reference currently at `current_version`.

        An absolute bound is unaffected by the current version; a level-based bound is anchored to it first, and keeps
        every version where it cannot be.
        """
        if self.clauses:
            return all(clause.keeps(version, current_version) for clause in self.clauses)
        if self.alternatives:
            return any(alternative.keeps(version, current_version) for alternative in self.alternatives)
        if (specifier := self.specifier) is None:
            return (self.anchored(current_version) or NO_BOUND).keeps(version, current_version)
        return specifier.contains(version, prereleases=True) == (self.verb is Verb.ALLOW)

    def _probe_versions(self, current: Version) -> set[Version]:
        """Return versions that sample every region strictly above `current`, so `keeps` can be evaluated across it.

        `keeps` only changes value at the boundary versions of the specifier and of each alternative's specifier, so
        each boundary is a probe. A region opened by a `>` bound or a `.*`/`~=` interval needs two more, taken from
        the boundary's base release because appending to a pre/post/dev segment (`4.15.0.post1`) would not parse.
        The cost is that sub-release regions are sampled at release granularity. A current version with a build, such
        as `26.0.2+9`, gets a later build of the same version as a probe, since a specifier keeps it unless the
        specifier names a build.
        """
        boundaries = {current, _SENTINEL_VERSION}
        alternatives = (alternative.specifier or () for alternative in self.alternatives)
        for specifier in itertools.chain(self.specifier or (), *alternatives):
            # A non-PEP 440 boundary (e.g. an arbitrary-equality `===` clause) has no version to probe.
            if (boundary := parsed_version(specifier.version.removesuffix(".*"))) is not None:
                boundaries.add(boundary)
        probes = set(boundaries)
        for boundary in boundaries:
            base = f"{boundary.epoch}!{'.'.join(str(part) for part in boundary.release)}"
            probes.update((Version(base), Version(f"{base}.0.0.0.1")))
        if current.local is not None:
            probes.add(Version(f"{current.public}+{_SENTINEL_VERSION}"))
        return {version for version in probes if version > current}

    def admits(self, version: VersionString) -> bool:
        """Return whether the bound keeps the version a reference is on, so leaving the reference there obeys it."""
        return self.keeps(Version(version), version)

    def candidates(self, versions: Iterable[Version], current_version: VersionString) -> list[Version]:
        """Return the releases among the versions that are newer than the current version and that the bound keeps."""
        current = Version(current_version)
        return [
            version
            for version in versions
            if version > current and not version.is_prerelease and self.keeps(version, current_version)
        ]


# The absence of a bound, as a keep-all bound (an empty specifier matches every version), so `version_bound` is
# never None. It is the default for an unmarked reference.
NO_BOUND: Final[VersionBound] = VersionBound(Verb.ALLOW, SpecifierSet(""), item="update")

# The bound an `ignore[update]` expresses: the complement of `NO_BOUND`, dropping every version. A source given it
# does not find a candidate and keeps the current version, so a yanked pin whose update is held back is still
# detected.
BLOCK_ALL_UPDATES: Final[VersionBound] = VersionBound(Verb.IGNORE, SpecifierSet(""), item="update")


def level_bound(level: UpdateLevel) -> VersionBound:
    """Return the bound keeping the updates up to the level, such as the minor and patch updates for `minor`."""
    return NO_BOUND if level is UpdateLevel.MAJOR else VersionBound(Verb.ALLOW, level=level)


def keeping_each(bounds: Iterable[VersionBound], current_version: VersionString) -> VersionBound:
    """Return the bound keeping the versions each of the bounds keeps, for a reference at the current version.

    Where a bound does not have an allow form, the bound returned blocks every update.
    """
    specifiers = []
    for bound in bounds:
        if (specifier := bound.specifier_in_allow_form(current_version)) is None:
            return BLOCK_ALL_UPDATES
        specifiers.append(specifier)
    if not (kept := SpecifierSet(",".join(specifiers))):
        return NO_BOUND
    return VersionBound(Verb.ALLOW, kept, item=f"update{kept}")


def joint_bound(*bounds: VersionBound) -> VersionBound:
    """Return the bound keeping the versions each of the bounds keeps, whether or not one specifier can say which."""
    return VersionBound(Verb.ALLOW, clauses=bounds) if bounds else NO_BOUND


def npm_range_bound(spec: str) -> VersionBound:
    """Return the bound keeping the versions the npm range admits, one alternative per `||` in the range."""
    return _alternative_bound(*(_comparators_bound(comparators) for comparators in make_range(spec, loose=False).set))


def _alternative_bound(*bounds: VersionBound) -> VersionBound:
    """Return the bound keeping the versions any of the bounds keeps."""
    return VersionBound(Verb.ALLOW, alternatives=bounds) if bounds else BLOCK_ALL_UPDATES


def _comparators_bound(comparators: list[Comparator]) -> VersionBound:
    """Return the bound keeping the versions every comparator admits."""
    specifiers = [f"=={each.semver}" if each.operator in ("", "=") else each.value for each in comparators]
    return VersionBound(Verb.ALLOW, SpecifierSet(",".join(specifiers)))


def pep_440_bound(specifier: str) -> VersionBound:
    """Return the bound keeping the versions the PEP 440 specifier admits."""
    return VersionBound(Verb.ALLOW, SpecifierSet(specifier))
