"""Which of a marker's directives hold nothing back, and why."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final
lazy from collections.abc import Callable, Iterator, Mapping

from .marker import Marker, Scope
from .source import NotLookedUp, Source
lazy from .bound import BoundRedundancy
lazy from .dependency import DependencyVersion, PinnedDependency
lazy from .reference import Reference


class Cause(StrEnum):
    """What makes a directive redundant, alone or with a consequence, valued with the words the warning reports it in.

    `RedundantBound` tells the two further ways a bound can be redundant, once there is a version to judge it against.
    """

    NO_VULNERABILITY_REPORTS = "OSV does not hold advisories for this kind of dependency"
    NO_COOLDOWN_DATES = "this dependency's source does not report a publication date to measure a cooldown against"
    NO_STALENESS_DATES = "this dependency's source does not report a publication date to measure staleness against"
    NO_YANK_CONCEPT = "this dependency's source does not record a yank"
    NO_VERSION_TO_UPDATE = "this requirement does not pin a version to update"
    BUILD_REQUIREMENT_NOT_LOCKED = "the package manager does not lock a build requirement"
    BUILD_REQUIREMENT_KEPT = "Update-time leaves a build requirement as it is"
    URL_RATHER_THAN_VERSION = "this requirement names a URL rather than a version"
    ENVIRONMENT_MARKER_PIN = "Update-time leaves a pin with an environment marker as it is"
    UNMANAGED_FILE = (
        "Update-time does not run a package manager for this file, so it leaves its dependencies as they are"
    )
    POETRY_TABLE = "Update-time leaves the version of a dependency in Poetry's own table to Poetry"
    NO_SINGLE_CONSTRAINT = "Poetry's own table does not give this dependency a single version constraint"
    UPDATE_HELD_BACK = "this reference's update is held back"
    FOLLOWS_A_BRANCH = "this reference follows a branch or a floating tag rather than a version"
    PINS_A_COMMIT = "this reference pins a commit rather than a version"
    NO_DRIFT_FOR_A_COMMIT = "this reference pins a commit rather than a tag or branch, so it cannot drift"
    NO_HASH_PIN = "this reference does not carry a hash pin that could drift"
    INTEGRITY_MISMATCH_NEVER_ADOPTED = "Update-time never adopts an integrity hash mismatch"
    MANAGER_RESOLVES_THE_VERSION = "the package manager resolves this dependency's version"
    NO_LOCKED_VERSION = "the lock file does not record a version for this dependency"
    SEVERAL_LOCKED_VERSIONS = "the lock file records more than one version of this dependency"
    COOLDOWN_PER_RUN = "the package manager applies the cooldown per run rather than per dependency"
    UV_PACKAGE_COOLDOWN_SETTING = (
        "uv takes the cooldown of a package from its exclude-newer-package setting rather than from a marker"
    )
    NO_PYPI_RELEASE = "PyPI does not serve a release for this dependency"
    NO_NPM_RELEASE = "the npm registry does not serve a release for this dependency"
    WORKSPACE_MEMBER = "the package manager links this dependency to a member of its workspace"
    UNDECLARED_DEPENDENCY = "this dependency is not declared in the section the update-time field names it under"
    NOT_ON_MAVEN_CENTRAL = "Maven Central does not serve this dependency"
    UNRESOLVED_COORDINATES = "this dependency's coordinates name a property Update-time cannot resolve"
    NO_GITHUB_REPOSITORY = "Update-time does not find a GitHub repository to check this dependency for archival"
    NO_VERSION_TO_CHECK_FOR_A_YANK = "this requirement does not pin a version to check for a yank"
    NO_VERSION_TO_CHECK_FOR_A_VULNERABILITY = "this requirement does not pin a version to check for a vulnerability"
    NO_RESOLVED_VERSION_TO_CHECK_FOR_A_VULNERABILITY = (
        "this dependency does not resolve to a version to check for a vulnerability"
    )
    NO_VERSION_TAG_TO_CHECK_FOR_A_VULNERABILITY = (
        "no version tag points at this reference's commit to check for a vulnerability"
    )
    VERSION_HELD_ELSEWHERE = "this declaration does not hold its version, so Maven does not update that version here"
    PLUGIN_UPDATES_SWITCHED_OFF = "the versions plugin's configuration keeps Maven from updating this plugin's version"
    RULES_OF_THE_POM = (
        "the versions plugin's configuration names rules of its own, which Maven follows instead of the marker"
    )
    CHECKED_AT_THE_MANAGING_DECLARATION = (
        "Update-time checks this dependency at the declaration that manages its version"
    )
    CHECKED_AT_THE_CATALOG = "Update-time checks this dependency at the catalog that names its version"
    CATALOG_ENTRY_NOT_FOUND = "Update-time does not find a catalog entry that names this dependency's version"
    PIN_NOT_FLOATING = "this reference's pin does not float"
    RANGE_NEVER_PINNED = "this reference names a range, which Update-time never pins"
    ASKS_FOR_THE_DEFAULT = "Update-time does this by default"


class Consequence(StrEnum):
    """What follows from a cause for a directive, in the words reported."""

    HASH_PIN_NEVER_CHECKED = "its hash pin is never checked for drift"
    STALENESS_NEVER_CHECKED = "its staleness is never checked"
    ARCHIVAL_NEVER_CHECKED = "its archival is never checked"
    VULNERABILITIES_NEVER_CHECKED = "its vulnerabilities are never checked"
    NEVER_UPDATED = "it is never updated"
    BOUND_DECIDES_NOTHING = "a bound decides nothing"
    COOLDOWN_HOLDS_NOTHING_BACK = "a cooldown holds nothing back"
    NEVER_PINNED = "it is never pinned"
    DRIFT_NEVER_ADOPTED = "its drift is never adopted"


@dataclass(frozen=True)
class CauseAndConsequence:
    """Why a directive is redundant, told as a cause and what follows from it for the directive."""

    cause: NotLookedUp | Cause
    consequence: Consequence

    def __str__(self) -> str:
        """Return the cause and its consequence in the words the warning reports them in."""
        return f"{self.cause}, so {self.consequence}"


# What an `ignore` that silences nothing finds in place of what it would silence, by its scope.
_FINDINGS: Final[frozendict[Scope, str]] = frozendict(
    {
        Scope.YANKED: "version {} was not yanked",
        Scope.VULNERABLE: "version {} has no such vulnerability",
        Scope.ARCHIVED: "the {} is not archived",
    }
)


# Why a directive is redundant.
type Reason = Cause | CauseAndConsequence | NothingToSilence | RedundantBound


@dataclass(frozen=True)
class NothingToSilence:
    """Why an `ignore` is redundant: its scope finds nothing to silence at what it judged."""

    scope: Scope
    judged: str  # A version, or the subject a source archives

    def __str__(self) -> str:
        """Return what the scope finds, in the words the warning reports it in."""
        return _FINDINGS[self.scope].format(self.judged)


@dataclass(frozen=True)
class RedundantBound:
    """Why a bound is redundant at a version: it never has an effect there, or blocks every update."""

    redundancy: BoundRedundancy
    version: str

    def __str__(self) -> str:
        """Return how the bound is redundant at the version, in the words the warning reports it in."""
        return f"this bound {self.redundancy} at version {self.version}"


def bound_decides_nothing(cause: Cause) -> CauseAndConsequence:
    """Return why a bound decides nothing, where the cause makes an `ignore[update]` beside it redundant."""
    return CauseAndConsequence(cause, Consequence.BOUND_DECIDES_NOTHING)


# Whether the source can apply a directive to the pinned dependency.
type _AppliesDirective = Callable[[Source, PinnedDependency], bool]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Directive:
    """One of the directives a marker can carry that the reference's source may be unable to apply.

    `scope` is what the directive steers (see `Marker.directive_for`).
    `is_applied_by` tells whether a source can apply the directive to the pinned dependency.
    `cause` is why it cannot, and `without_a_version` why the directive does not hold anything back for a reference
    that does not pin a version. It is None where such a reference still steers something with the directive.
    `consequence` is what Update-time never does for a reference whose source it does not ask. It is None where the
    source cannot apply the directive either way.
    """

    scope: Scope
    is_applied_by: _AppliesDirective
    cause: Cause
    without_a_version: Cause | None = None
    consequence: Consequence | None = None

    def reason_given(self, not_looked_up: NotLookedUp | None) -> Reason:
        """Return why the source cannot apply the directive, naming why the source was not asked where it was not."""
        if not_looked_up is None or self.consequence is None:
            return self.cause
        return CauseAndConsequence(not_looked_up, self.consequence)


# These are the directives a source may be unable to apply. A pass over them reports their warnings in this order.
# `update` is the one scope with no row: every source resolves a version, so there is no capability a source could lack
# for it.
DIRECTIVES: Final[tuple[_Directive, ...]] = (
    _Directive(
        scope=Scope.YANKED,
        is_applied_by=Source.reports_yanks,
        cause=Cause.NO_YANK_CONCEPT,
        without_a_version=Cause.NO_VERSION_TO_CHECK_FOR_A_YANK,
    ),
    _Directive(
        scope=Scope.VULNERABLE,
        is_applied_by=Source.reports_vulnerabilities,
        cause=Cause.NO_VULNERABILITY_REPORTS,
        without_a_version=Cause.NO_VERSION_TO_CHECK_FOR_A_VULNERABILITY,
        consequence=Consequence.VULNERABILITIES_NEVER_CHECKED,
    ),
    _Directive(
        scope=Scope.ARCHIVED,
        is_applied_by=Source.reports_archival,
        cause=Cause.NO_GITHUB_REPOSITORY,
        consequence=Consequence.ARCHIVAL_NEVER_CHECKED,
    ),
    _Directive(
        scope=Scope.COOLDOWN,
        is_applied_by=Source.reports_publication_dates,
        cause=Cause.NO_COOLDOWN_DATES,
        without_a_version=Cause.NO_VERSION_TO_UPDATE,
        consequence=Consequence.NEVER_UPDATED,
    ),
    _Directive(
        scope=Scope.STALE,
        is_applied_by=Source.reports_publication_dates,
        cause=Cause.NO_STALENESS_DATES,
        consequence=Consequence.STALENESS_NEVER_CHECKED,
    ),
)

# The directives whose scope steers a warning rather than the update, which is every one but the cooldown.
WARNING_DIRECTIVES: Final[tuple[_Directive, ...]] = tuple(
    directive for directive in DIRECTIVES if directive.scope is not Scope.COOLDOWN
)


def scopes_the_source_cannot_apply(source: Source, pinned: PinnedDependency) -> dict[Scope, Cause]:
    """Return each warning scope that the source cannot apply to the pinned dependency, with the reason."""
    return {
        directive.scope: directive.cause
        for directive in WARNING_DIRECTIVES
        if not directive.is_applied_by(source, pinned)
    }


# A held-back update makes each opt-in redundant, for the reason given beside the scope it opts into.
_HELD_BACK_OPT_INS: Final[frozendict[Scope, Reason]] = frozendict(
    {
        Scope.FLOATING_PIN: CauseAndConsequence(Cause.UPDATE_HELD_BACK, Consequence.NEVER_PINNED),
        Scope.HASH_DRIFT: CauseAndConsequence(Cause.UPDATE_HELD_BACK, Consequence.DRIFT_NEVER_ADOPTED),
    }
)


def opt_in_redundancy(marker: Marker, scope: Scope, reason: Reason | None) -> Reason | None:
    """Return why the marker's opt-in to the scope is redundant, or None where the opt-in decides something.

    The reference's own `reason` wins, so removing a hold-back never changes it. Without one, the opt-in is redundant
    only where the marker holds the update back.
    """
    if not marker.allows(scope):
        return None
    if reason is not None or not marker.ignores(Scope.UPDATE):
        return reason
    return _HELD_BACK_OPT_INS[scope]


def floating_redundancy(latest: DependencyVersion, not_looked_up: NotLookedUp | None) -> Reason | None:
    """Return why the reference's pin never floats, or None where it may float."""
    if not_looked_up is not None:
        return CauseAndConsequence(not_looked_up, Consequence.NEVER_PINNED)
    return None if latest.floating is not None else Cause.PIN_NOT_FLOATING


def drift_adoption_redundancy(reference: Reference, source: Source) -> Reason | None:
    """Return why the reference cannot adopt drift, whatever its marker says, or None where it can."""
    if not source.adopts_hash_drift:
        return Cause.INTEGRITY_MISMATCH_NEVER_ADOPTED
    if (no_hash_pin := hash_drift_redundancy(reference)) is not None:
        return no_hash_pin
    if (not_looked_up := source.why_not_looked_up(reference.pinned)) is not None:
        return CauseAndConsequence(not_looked_up, Consequence.HASH_PIN_NEVER_CHECKED)
    return None


def hash_drift_redundancy(reference: Reference) -> Cause | None:
    """Return why the reference has nothing to drift, or None where it has a place for a hash pin."""
    return None if reference.can_hold_a_hash_pin else Cause.NO_HASH_PIN


def redundant_warning_directives(
    reference: Reference, unchecked: Mapping[Scope, Cause], *, versions_checked_elsewhere: bool
) -> Iterator[tuple[str, Reason]]:
    """Yield each warning scope the reference's marker writes that holds nothing back, with the reason it is redundant.

    A scope that Update-time leaves unchecked takes the reason `unchecked` gives for it. A check about the version a
    reference is left on has none to run on where the reference pins none, so its scope holds nothing back there. The
    exception is a reference whose version another file pins.
    """
    for directive in WARNING_DIRECTIVES:
        if not (written := reference.marker.directive_for(directive.scope)):
            continue
        reason = unchecked.get(directive.scope)
        if reason is None and not reference.current_version and not versions_checked_elsewhere:
            reason = directive.without_a_version
        if reason is not None:
            yield written, reason
