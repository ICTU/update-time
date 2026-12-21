"""The decision of which commit a GitHub Action `uses:` or a pre-commit hook `rev:` is pinned to and checked at."""

import re
from dataclasses import dataclass, replace
from enum import Enum, auto
lazy from collections.abc import Callable
lazy from datetime import datetime

from packaging.version import Version

from update_time.domain.dependency import DependencyVersion, PinnedDependency, Unserved
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.marker import Scope
from update_time.domain.redundancy import Cause, CauseAndConsequence, Consequence, bound_decides_nothing
from update_time.domain.reference import DriftKind, Reference, RefKind
from update_time.domain.source import NotLookedUp, Source, every_dependency, every_dependency_looked_up
from update_time.domain.version import VersionString, is_valid
from update_time.markers.parser import opens_with_a_marker
from update_time.markers.report import warn_if_the_bound_is_redundant, warn_if_the_opt_in_is_redundant
from update_time.primitives.digest import SHORT_COMMIT_SHA
from update_time.primitives.lookup import DeferredLookup, LookedUp, Lookup
from update_time.primitives.text import replace_match
from update_time.sources.github.commits import commit_date
from update_time.sources.github.project import project
from update_time.sources.github.refs import (
    full_sha,
    is_tag,
    moved_on,
    newest_commit_past_cooldown,
    pinned_ref,
)
from update_time.sources.github.tags import highest_version_at, list_tags, lists_every_tag
from update_time.sources.github.versions import get_latest_version, version_at_tag
lazy from update_time.domain.vulnerability import Ecosystem
lazy from update_time.io.log import Logger
lazy from update_time.primitives.line import Line

from .drift import adopts_drift
from .match import matched_references
from .resolve import latest_version, report_directives_the_source_cannot_apply, report_project_checks
from .vulnerability import warn_about_vulnerable_dependencies


@dataclass(frozen=True)
class PinUpdater:
    """Decide what one kind of GitHub reference is pinned to, as its marker steers, spell the pin, and check it."""

    spell: Callable[[Reference, str, str], str]  # The reference, the commit SHA, and the comment naming it, if any
    logger: Logger
    ecosystem: Ecosystem | None = None
    why_not_looked_up: Callable[[PinnedDependency], NotLookedUp | None] = every_dependency_looked_up

    def steers_the_update(self, reference: Reference) -> bool:
        """Return whether a marker steers the reference's update, as it does unless the reference is never updated."""
        return self.why_not_looked_up(reference.pinned) is None

    def warn_about_vulnerable_references(self, lines: list[Line], regexp: re.Pattern[str]) -> None:
        """Warn about each reference on the lines an advisory names at the version it is checked at."""
        warn_about_vulnerable_dependencies(self._versioned_references(lines, regexp), self.source, self.logger)

    def _versioned_references(self, lines: list[Line], regexp: re.Pattern[str]) -> list[Reference]:
        """Return each reference to check for vulnerabilities, read at the version to check it at.

        So `uses: tj-actions/changed-files@v45`, `uses: tj-actions/changed-files@<sha> # v45`, and
        `uses: tj-actions/changed-files@main` are read at `45.0.1` where `v45.0.1` tags the commit they use.
        """
        return [
            replace(reference, current_version=str(Version(version)))
            for reference in matched_references(lines, regexp)
            if self.source.reports_vulnerabilities(reference.pinned)
            and (version := _checked_version(reference).value) is not None
        ]

    @property
    def source(self) -> Source:
        """Return the source this kind of reference resolves through."""
        return Source(
            project=project,
            ecosystem=self.ecosystem,
            new_version=get_latest_version,
            dates_versions_of=every_dependency,
            why_not_looked_up=self.why_not_looked_up,
        )

    def update_line(self, match: re.Match[str], reference: Reference) -> str:
        """Return the line with the reference (re)pinned, or the line as it is when the reference stays put."""
        if (not_looked_up := self.why_not_looked_up(reference.pinned)) is not None:
            self._report_reference_not_looked_up(reference, not_looked_up)
            return match.string
        commented_by_hand = reference.names_a_full_sha and _has_a_comment_of_its_own(match)
        if (named := self._reference_named_by_its_version_tag(reference, commented_by_hand=commented_by_hand)) is None:
            return match.string
        latest = self._latest_pin(named, commented_by_hand=commented_by_hand)
        if latest is None:
            return match.string
        return replace_match(match, self.spell(named, latest.sha, latest.tag_name or latest.version))

    def _report_reference_not_looked_up(self, reference: Reference, not_looked_up: NotLookedUp) -> None:
        """Report why the reference is left as it is, and each directive of its marker as redundant."""
        latest_version(reference, self.source, self.logger)
        self.logger.reference_left_as_is(replace(reference, current_version=""), not_looked_up)

    def _reference_named_by_its_version_tag(self, reference: Reference, *, commented_by_hand: bool) -> Reference | None:
        """Return a full commit SHA without a comment as the highest version tag at its commit, or else as it is.

        The reference uses the commit that version tag points at, so it updates as if it named that tag. Where no
        version tag points at the commit, it logs why the reference stays put. Where the tags cannot be listed, it
        returns None, since what the marker's directives decide depends on the tags.
        """
        if commented_by_hand or not reference.names_a_full_sha or reference.marker.ignores(Scope.UPDATE):
            return reference
        repository = GitHubRepository.of(reference.dependency)
        tags = list_tags(repository)
        if tags is None:  # The failed request says why
            self._report_what_the_marker_decides(reference, names_a_commit=True)
            return None
        tagged = highest_version_at(repository, reference.current_version)
        if tagged is None:
            reason = Unserved.VERSION_TAG if lists_every_tag(tags) else Unserved.VERSION_TAG_ON_THE_FIRST_PAGE
            self.logger.reference_left_as_is(replace(reference, current_version=""), reason)
            return reference
        return replace(reference, current_version=tagged.version_string)

    def _report_what_the_marker_decides(self, reference: Reference, *, names_a_commit: bool) -> None:
        """Report the directives that set nothing, the project checks, and a floating-pin opt-in that keeps nothing."""
        log = self.logger
        report_directives_the_source_cannot_apply(reference, self.source, log)
        report_project_checks(reference, log, project)
        pin_does_not_float = Cause.PIN_NOT_FLOATING if names_a_commit else None
        warn_if_the_opt_in_is_redundant(reference, Scope.FLOATING_PIN, pin_does_not_float, log)

    def _latest_pin(self, reference: Reference, *, commented_by_hand: bool) -> DependencyVersion | None:
        """Return the version or ref to pin the GitHub reference to, or None to leave the reference as it is."""
        current_sha = reference.current_sha
        if not _names_a_version(reference):
            return self._unversioned_pin(reference, _CommitSha.of(reference), commented_by_hand=commented_by_hand)
        # The reference uses the commit its tag points at, named by the highest version tag at it.
        if not current_sha:
            version = version_at_tag(reference.dependency, reference.current_version)
            reference = replace(reference, current_version=version)
        latest = latest_version(reference, self.source, self.logger)
        if latest is not None and latest.unserved is Unserved.RELEASES:
            self.logger.reference_left_as_is(replace(reference, current_version=""), Unserved.RELEASES)
            return None
        if latest is None or not latest.sha:
            return None
        if Version(latest.version) != Version(reference.current_version):
            self.logger.new_version(reference, latest)
        elif not current_sha:
            self.logger.pinned(reference, latest)
        elif not reference.hash_drifted(latest.sha):
            return None  # Already pinned and up to date
        else:
            # The drift names the normalised version, so a rev frozen as v4.5.0 is reported as 4.5.0.
            moved = replace(reference, current_version=latest.version)
            committed = DeferredLookup(commit_date, GitHubRepository.of(reference.dependency), latest.sha)
            return self._drifted_pin(DriftKind.TAG, moved, latest, publication=committed)
        return latest

    def _unversioned_pin(
        self, reference: Reference, commit_sha: _CommitSha, *, commented_by_hand: bool
    ) -> DependencyVersion | None:
        """Return the pin for a reference naming a branch, a tag, or a commit SHA, or None to leave it as it is."""
        comment_names_no_ref = commented_by_hand or self._comment_names_no_ref(reference)
        names_a_commit = commit_sha.names_a_commit or comment_names_no_ref
        self._report_what_the_marker_decides(reference, names_a_commit=names_a_commit)
        pin = None if commit_sha is _CommitSha.FULL else self._ref_pin(reference, commit_sha)
        never_versioned_cause = _why_never_pinned_to_a_version(
            reference, commit_sha, comment_names_no_ref=comment_names_no_ref
        )
        self._report_redundant_directives(reference, pin, never_versioned_cause)
        if pin is not None and commit_sha is _CommitSha.SHORT and not pin.tag_name:
            return replace(pin, version="")  # The full SHA names the commit, so the pin does not need a comment
        return pin

    def _comment_names_no_ref(self, reference: Reference) -> bool:
        """Return whether the comment beside a commit SHA does not name a tag or branch, which leaves the SHA bare."""
        # A held-back reference asks GitHub nothing.
        if not reference.current_sha or reference.marker.ignores(Scope.UPDATE):
            return False
        return self._ref_commit(reference).absent

    def _ref_commit(self, reference: Reference) -> LookedUp[DependencyVersion]:
        """Look up the commit to pin: a pinned branch's newest commit older than the cooldown, or the ref's commit."""
        dependency, ref = reference.dependency, reference.current_version
        if reference.current_sha and _ref_kind(reference) is RefKind.BRANCH:
            return newest_commit_past_cooldown(dependency, ref, reference.cooldown_days)
        return pinned_ref(dependency, ref)

    def _ref_pin(self, reference: Reference, commit_sha: _CommitSha) -> DependencyVersion | None:
        """Return the ref's commit, named by a version tag or by the ref, or None to leave the reference as it is."""
        ref = reference.current_version
        if reference.marker.ignores(Scope.UPDATE):
            return None
        found = self._ref_commit(reference)
        if (pinned := found.value) is None:
            if found.reason:  # A branch without a commit older than the cooldown is held back without a report
                self._report_unfetched_commit(reference, found, commit_sha)
            return None
        kept_floating_by = "" if commit_sha.names_a_commit else reference.marker.allow_directive(Scope.FLOATING_PIN)
        if reference.hash_drifted(pinned.sha):
            return self._moved_ref_pin(reference, pinned, kept_floating_by)
        if kept_floating_by:
            self.logger.keeping_floating_pin(reference, pinned, kept_floating_by, _ref_kind(reference))
            return None
        if reference.current_sha and pinned.version == ref:
            return None  # Still pinned to the ref's commit
        self.logger.pinned(reference, pinned)
        return pinned

    def _report_unfetched_commit(
        self, reference: Reference, found: LookedUp[DependencyVersion], commit_sha: _CommitSha
    ) -> None:
        """Report why the ref's commit could not be fetched, or that a commit SHA's comment names a missing ref."""
        if reference.current_sha and found.absent:
            self.logger.comment_naming_no_ref(reference)
        else:
            kind = RefKind.SHORT_COMMIT_SHA if commit_sha is _CommitSha.SHORT else _ref_kind(reference)
            self.logger.unpinned_ref(reference, found.reason, kind)

    def _moved_ref_pin(
        self, reference: Reference, moved: DependencyVersion, kept_floating_by: str
    ) -> DependencyVersion | None:
        """Return the commit the ref moved to, if the reference adopts it, or None to leave the reference as it is.

        A branch never moves back, a tag moves to whichever commit it now points at.
        """
        kind = _ref_kind(reference)
        if kind is RefKind.BRANCH and not self._branch_moved_on(reference, moved):
            return None
        # A ref kept floating keeps following the ref.
        kept = DependencyVersion(reference.current_version, sha=moved.sha)
        pin = kept if kept_floating_by else moved
        adopted = self._drifted_pin(DriftKind(kind), reference, pin, publication=moved.publication)
        if adopted is not None and adopted.tag_name:  # The reference comes to name a version rather than the ref
            self.logger.pinned(reference, adopted)
        return adopted

    def _branch_moved_on(self, reference: Reference, moved: DependencyVersion) -> bool:
        """Return whether the branch moved on from its pin to the commit, reporting why when GitHub can't tell."""
        compared = moved_on(reference.dependency, reference.current_sha, moved.sha)
        if compared.reason:
            self.logger.unchecked_branch_drift(reference, moved.sha, compared.reason)
        return bool(compared.value)

    def _report_redundant_directives(
        self, reference: Reference, pin: DependencyVersion | None, never_versioned_cause: Cause | None
    ) -> None:
        """Report as redundant the directives that decide nothing for a ref that does not name a version.

        A pin to a version tag has its bound judged at that version. A ref that a later run may pin to a version keeps
        its directives for that run. Where no run pins the ref to a version, its bound is redundant. On a commit SHA,
        its cooldown and its hash-drift opt-in are redundant as well. Where no run pins the ref, or a marker holds it
        back, its `vulnerable` scope is redundant where no version tag points at the commit the run leaves it on either.
        """
        marker, log = reference.marker, self.logger
        if pin is not None and pin.tag_name:
            warn_if_the_bound_is_redundant(replace(reference, current_version=pin.version), log)
            return
        pins_a_commit = never_versioned_cause is Cause.PINS_A_COMMIT
        if pins_a_commit and (cooldown := marker.cooldown_directive):
            log.redundant_directive(
                reference, cooldown, CauseAndConsequence(Cause.PINS_A_COMMIT, Consequence.COOLDOWN_HOLDS_NOTHING_BACK)
            )
        no_drift = Cause.NO_DRIFT_FOR_A_COMMIT if pins_a_commit else None
        warn_if_the_opt_in_is_redundant(reference, Scope.HASH_DRIFT, no_drift, log)
        if never_versioned_cause is not None:
            for narrowing in marker.narrowing_directives:
                log.redundant_directive(reference, narrowing, bound_decides_nothing(never_versioned_cause))
        is_never_checked = never_versioned_cause is not None or marker.ignores(Scope.UPDATE)
        landed = reference if pin is None else replace(reference, current_sha=pin.sha)
        if (
            is_never_checked
            and self.source.reports_vulnerabilities(reference.pinned)
            and (vulnerable := marker.directive_for(Scope.VULNERABLE))
            and _checked_version(landed).absent
        ):
            log.redundant_directive(reference, vulnerable, Cause.NO_VERSION_TAG_TO_CHECK_FOR_A_VULNERABILITY)

    def _drifted_pin(
        self, kind: DriftKind, reference: Reference, pin: DependencyVersion, *, publication: Lookup[datetime]
    ) -> DependencyVersion | None:
        """Return the pin to re-pin the reference to now that its tag or branch moved to another commit, or None.

        The new commit is adopted only once it is older than the cooldown.
        """
        return pin if adopts_drift(kind, reference, pin.sha, self.logger, publication=publication) else None


def _checked_version(reference: Reference) -> LookedUp[VersionString]:
    """Return the version to check the reference at, absent where no version tag names it, or why GitHub can't tell.

    Where GitHub does not list the tags, a commit SHA is checked at the version its comment names.
    """
    repository = GitHubRepository.of(reference.dependency)
    if list_tags(repository) is None:  # The failed request says why
        return _commented_version(reference, LookedUp(None, "GitHub does not list the repository's tags"))
    if not reference.current_sha and _names_a_version(reference):
        return LookedUp(version_at_tag(reference.dependency, reference.current_version))
    commit = _commit_sha(reference)
    if (sha := commit.value) is None:
        return commit.failure()
    if (tagged := highest_version_at(repository, sha)) is not None:
        return LookedUp(tagged.version_string)
    return _commented_version(reference, LookedUp(None, absent=True))


def _commented_version(reference: Reference, uncommented: LookedUp[VersionString]) -> LookedUp[VersionString]:
    """Return the version the comment beside the reference's commit SHA names, or else the uncommented outcome."""
    return LookedUp(reference.current_version) if reference.current_sha and _names_a_version(reference) else uncommented


def _commit_sha(reference: Reference) -> LookedUp[str]:
    """Return the SHA of the commit the reference pins, or of the commit the ref it names points at."""
    if reference.current_sha:
        return LookedUp(reference.current_sha)
    if reference.names_a_full_sha:
        return LookedUp(reference.current_version)
    return full_sha(reference.dependency, reference.current_version)


def _has_a_comment_of_its_own(match: re.Match[str]) -> bool:
    """Return whether the line holds a comment after the reference, other than a marker."""
    rest = match.string[match.end() :].strip()
    return bool(rest) and not opens_with_a_marker(rest)


def _names_a_version(reference: Reference) -> bool:
    """Return whether the reference names a version, rather than a branch, a tag such as `stable-2024`, or a commit."""
    return is_valid(reference.current_version) and _CommitSha.of(reference) is not _CommitSha.SHORT


class _CommitSha(Enum):
    """How a ref names a commit: by its full SHA, by an abbreviated one, or not at all, as a branch or tag does."""

    FULL = auto()
    SHORT = auto()
    NONE = auto()

    @classmethod
    def of(cls, reference: Reference) -> _CommitSha:
        """Return how the reference names a commit."""
        if reference.names_a_full_sha:
            return cls.FULL
        if _names_a_short_sha(reference):
            return cls.SHORT
        return cls.NONE

    @property
    def names_a_commit(self) -> bool:
        """Return whether the ref names a commit by its SHA."""
        return self is not _CommitSha.NONE


def _names_a_short_sha(reference: Reference) -> bool:
    """Return whether the reference names an abbreviated commit SHA, which can parse as a version, rather than a tag."""
    ref = reference.current_version
    # A reference pinned to a full SHA names a version, a tag, or a branch in its comment, never a short SHA.
    if reference.current_sha or not re.fullmatch(SHORT_COMMIT_SHA, ref):
        return False
    sha = full_sha(reference.dependency, ref).value
    # A ref whose commit can't be fetched can't be pinned either, so its hex digits alone decide.
    return sha is None or sha.startswith(ref)


def _why_never_pinned_to_a_version(
    reference: Reference, commit_sha: _CommitSha, *, comment_names_no_ref: bool
) -> Cause | None:
    """Return why no run pins the ref to a version, or None where a later run may, once a version tag points at it.

    A commit SHA stays as it is where its comment does not name a ref. A branch or tag kept floating keeps following
    the ref.
    """
    if comment_names_no_ref:
        return Cause.PINS_A_COMMIT
    if not commit_sha.names_a_commit and reference.marker.allows(Scope.FLOATING_PIN):
        return Cause.FOLLOWS_A_BRANCH
    return None


def _ref_kind(reference: Reference) -> RefKind:
    """Return the kind of ref the reference names: a listed tag, a branch, or a ref when the tags can't be listed."""
    match is_tag(reference.dependency, reference.current_version):
        case None:
            return RefKind.REF
        case True:
            return RefKind.TAG
        case _:
            return RefKind.BRANCH
