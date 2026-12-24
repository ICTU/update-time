"""Report a reference's marker: what it says, what it gets wrong, and the directives that decide nothing."""

lazy from collections.abc import Iterable, Mapping

from update_time.domain.marker import Scope
from update_time.domain.redundancy import Cause, Reason, opt_in_redundancy, redundant_warning_directives
from update_time.domain.reference import Reference
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.io.log import Logger


def report_markers[ReferenceT: Reference](
    references: Iterable[ReferenceT], log: Logger, policy: MarkerPolicy[ReferenceT]
) -> None:
    """Report the marker of each reference, as the policy judges it."""
    for reference in references:
        report_marker(reference, log, steers_the_update=policy.steers_the_update(reference))


def report_marker(reference: Reference, log: Logger, *, steers_the_update: bool) -> None:
    """Report the reference's marker, logging an `ignore[update]` as holding the update back where it steers it."""
    marker = reference.marker
    for directive in marker.default_directives:
        log.redundant_directive(reference, directive, Cause.ASKS_FOR_THE_DEFAULT)
    for item in marker.invalid_items:
        log.invalid_bracket_item(reference, item)
    if str(marker):
        log.recognised_marker(reference)
    if steers_the_update and marker.ignores(Scope.UPDATE):
        log.ignored(reference)


def warn_if_the_bound_is_redundant(reference: Reference, log: Logger) -> None:
    """Warn where the marker's bound never has an effect, or blocks every update, at the reference's version."""
    if (redundancy := reference.marker.bound_redundancy_at(reference.current_version)) is not None:
        log.redundant_bound(reference, redundancy)


def warn_if_the_opt_in_is_redundant(reference: Reference, scope: Scope, reason: Reason | None, log: Logger) -> None:
    """Warn where the marker's opt-in to the scope is redundant, saying why (see `opt_in_redundancy`)."""
    marker = reference.marker
    if (redundancy := opt_in_redundancy(marker, scope, reason)) is not None:
        log.redundant_directive(reference, marker.allow_directive(scope), redundancy)


def warn_about_redundant_directives[ReferenceT: Reference](
    declared: Iterable[ReferenceT], log: Logger, policy: MarkerPolicy[ReferenceT]
) -> None:
    """Warn about each redundant directive of a reference's marker, saying why it is redundant."""
    for reference in declared:
        warn_about_redundant_update_directives(reference, log, policy)
        warn_about_redundant_warning_directives(
            reference,
            log,
            policy.unchecked_scopes(reference),
            versions_checked_elsewhere=policy.versions_checked_elsewhere(reference),
        )


def warn_about_redundant_update_directives[ReferenceT: Reference](
    reference: ReferenceT, log: Logger, policy: MarkerPolicy[ReferenceT]
) -> None:
    """Warn about each redundant directive of the reference's marker about its update, saying why it is redundant."""
    for written, reason in policy.redundant_update_directives(reference):
        log.redundant_directive(reference, written, reason)


def warn_about_redundant_warning_directives(
    reference: Reference, log: Logger, unchecked: Mapping[Scope, Cause], *, versions_checked_elsewhere: bool = False
) -> None:
    """Warn about each warning scope of the reference's marker that holds nothing back, saying why."""
    for written, reason in redundant_warning_directives(
        reference, unchecked, versions_checked_elsewhere=versions_checked_elsewhere
    ):
        log.redundant_directive(reference, written, reason)
