"""Resolve which version a pinned reference should update to, the decision shared by every reference kind."""

from dataclasses import replace

from update_time.domain.dependency import NO_VERSION, DependencyVersion, Unserved
from update_time.domain.marker import Scope
from update_time.domain.project import NO_PROJECT, Project, ProjectGetter
from update_time.domain.redundancy import (
    DIRECTIVES,
    CauseAndConsequence,
    Consequence,
    drift_adoption_redundancy,
    floating_redundancy,
)
from update_time.domain.reference import Reference, ResolvedReference
from update_time.domain.staleness import STALE_AFTER, staleness_is_checked
lazy from update_time.domain.source import NotLookedUp, Source
lazy from update_time.io.log import Logger

from .marker_report import warn_if_the_bound_is_redundant, warn_if_the_opt_in_is_redundant


def latest_version(reference: Reference, source: Source, log: Logger) -> DependencyVersion | None:
    """Return the latest version to update the reference to, or None when its marker holds the update back."""
    marker = reference.marker
    new_version = source.new_version
    never_updated = source.why_never_updated(reference.pinned)
    _warn_about_redundant_update_directives(reference, never_updated, log)
    report_directives_the_source_cannot_apply(reference, source, log)
    not_looked_up = source.why_not_looked_up(reference.pinned)
    if new_version is None or not_looked_up is not None:
        latest, project = DependencyVersion(version=reference.current_version), NO_PROJECT
    else:
        latest = new_version(reference.pinned, reference.bound_in_force, reference.cooldown_days)
        project = _reported_project(latest, reference, source)
    _report_versions_held_back(reference, latest, log)
    resolved = ResolvedReference.from_reference(reference, version=latest, project=project)
    _report_project(resolved, log)
    report_yank(resolved, log)
    warn_if_the_opt_in_is_redundant(reference, Scope.FLOATING_PIN, floating_redundancy(latest, not_looked_up), log)
    warn_if_the_opt_in_is_redundant(reference, Scope.HASH_DRIFT, drift_adoption_redundancy(reference, source), log)
    return None if marker.ignores(Scope.UPDATE) and never_updated is None else latest


def _warn_about_redundant_update_directives(
    reference: Reference, never_updated: NotLookedUp | None, log: Logger
) -> None:
    """Warn about the marker's bound and `ignore[update]` where they decide nothing, as on a reference never updated."""
    marker = reference.marker
    if never_updated is not None:
        reason = CauseAndConsequence(never_updated, Consequence.NEVER_UPDATED)
        for directive in filter(None, (marker.scope_directive(Scope.UPDATE), *marker.narrowing_directives)):
            log.redundant_directive(reference, directive, reason)
    else:
        warn_if_the_bound_is_redundant(reference, log)


def report_directives_the_source_cannot_apply(reference: Reference, source: Source, log: Logger) -> None:
    """Report each directive the source cannot apply, since it sets nothing."""
    not_looked_up = source.why_not_looked_up(reference.pinned)
    for directive in DIRECTIVES:
        written = reference.marker.directive_for(directive.scope)
        if written and not directive.is_applied_by(source, reference.pinned):
            log.redundant_directive(reference, written, directive.reason_given(not_looked_up))


def _reported_project(latest: DependencyVersion, reference: Reference, source: Source) -> Project:
    """Return what the source reports about the reference's project, where the source has a say and a check needs it.

    Where the source does not serve the reference's repository, the reference does not get a project.
    """
    if source.project is None or latest.unserved is Unserved.REPOSITORY:
        return NO_PROJECT
    if latest.unserved is Unserved.VERSION:
        return replace(source.project(reference.pinned), newest=None)  # The newest release does not date it
    if not _project_is_checked(source.project, reference):
        return NO_PROJECT
    return source.project(reference.pinned)


def _project_is_checked(get_project: ProjectGetter, reference: Reference) -> bool:
    """Return whether a project check runs: the reference's staleness check, the run's, or the archival check.

    The quarantine check runs wherever one of these does.

    The run's staleness check needs the project where the marker switches the reference's check off, to log the
    warning the marker silences.
    """
    if staleness_is_checked(reference.stale_after) or staleness_is_checked(STALE_AFTER.get()):
        return True
    return get_project.may_report_archival(reference.pinned)


def _report_versions_held_back(reference: Reference, latest: DependencyVersion, log: Logger) -> None:
    """Log the newest version held back by the cooldown, and the newest one held back by a bound or a level.

    An `ignore[update]` holds back every version, whatever the bound beside it excludes.
    """
    marker = reference.marker
    if (fresh := latest.fresh_release) is not None:
        log.held_back_by_cooldown(reference, fresh, reference.cooldown_days, marker.cooldown_directive)
    if latest.excluded_version and not marker.ignores(Scope.UPDATE):
        log.held_back_by_bound(reference, latest.excluded_version)


def _report_project(resolved: ResolvedReference, log: Logger) -> None:
    """Report what a source answered about a project: its staleness, its archival, and its quarantine."""
    _warn_if_stale(resolved, log)
    _log_if_the_staleness_threshold_silences_a_warning(resolved, log)
    _report_archival(resolved, log)
    if (quarantine := resolved.project.quarantine) is not None:
        log.quarantined_dependency(resolved, quarantine)


def _warn_if_stale(resolved: ResolvedReference, log: Logger) -> None:
    """Warn when the project's newest release is older than the reference's staleness threshold."""
    if (newest := resolved.project.stale_release(resolved.stale_after)) is not None:
        log.stale_dependency(resolved, newest, resolved.stale_after)


def _log_if_the_staleness_threshold_silences_a_warning(resolved: ResolvedReference, log: Logger) -> None:
    """Log that the marker's staleness threshold keeps quiet about a newest release the run's threshold warns about."""
    threshold = resolved.marker.stale
    if threshold.value is None or resolved.project.stale_release(threshold.value) is not None:
        return
    if resolved.project.stale_release(STALE_AFTER.get()) is not None:
        log.ignored_warning(resolved, Scope.STALE, threshold.directive)


def _report_archival(resolved: ResolvedReference, log: Logger) -> None:
    """Warn about the project's archival, or report the marker that silences it or has nothing to silence.

    A project whose archival is unknown leaves nothing to report.
    """
    if (archival := resolved.project.archival) is None:
        return
    directive = resolved.marker.directive_for(Scope.ARCHIVED)
    if archival.archived and directive:
        log.ignored_warning(resolved, Scope.ARCHIVED, directive)
    elif archival.archived:
        log.archived_dependency(resolved, archival)
    elif directive:
        log.redundant_ignore(resolved, Scope.ARCHIVED, directive, archival.subject)


def report_yank(resolved: ResolvedReference, log: Logger) -> None:
    """Warn about the version's yank, or report the marker that silences it or has nothing to silence.

    A source that did not say whether it yanked the version leaves nothing to report.
    """
    if (yank := resolved.version.yank) is None:
        return
    directive = resolved.marker.directive_for(Scope.YANKED)
    if yank.yanked and directive:
        log.ignored_warning(resolved, Scope.YANKED, directive)
    elif yank.yanked:
        log.yanked_dependency(resolved)
    elif directive:
        log.redundant_ignore(resolved, Scope.YANKED, directive, resolved.version.version)


def report_project_checks(reference: Reference, log: Logger, get_project: ProjectGetter) -> None:
    """Ask the source about the reference's project, where a check needs it, and report what it answers."""
    if not _project_is_checked(get_project, reference):
        return
    resolved = ResolvedReference.from_reference(reference, version=NO_VERSION, project=get_project(reference.pinned))
    _report_project(resolved, log)
