"""Report a reference's marker: what it says, what it gets wrong, and the directives that decide nothing."""

lazy from collections.abc import Iterable, Iterator, Mapping

from update_time.domain.bound import MAX_UPDATE_LEVEL
from update_time.domain.marker import Scope
from update_time.domain.redundancy import WARNING_DIRECTIVES, Cause, Reason, hash_drift_redundancy, opt_in_redundancy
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


def warn_if_the_bound_or_level_is_redundant(reference: Reference, log: Logger) -> None:
    """Warn where the marker's bound never has an effect, or blocks every update, at the reference's version.

    Warn as well where the marker's level is the run's level.
    """
    if (redundancy := reference.marker.bound_redundancy_at(reference.current_version)) is not None:
        log.redundant_bound(reference, redundancy)
    if reference.marker.max_update_level.value == (run_level := MAX_UPDATE_LEVEL.get()):
        log.redundant_update_level(reference, run_level)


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
    for written, reason in _redundant_update_directives(reference, policy):
        log.redundant_directive(reference, written, reason)


def _redundant_update_directives[ReferenceT: Reference](
    reference: ReferenceT, policy: MarkerPolicy[ReferenceT]
) -> Iterator[tuple[str, Reason]]:
    """Yield each redundant directive of the reference's marker about its update, with the reason it is redundant."""
    yield from _redundant_hold_back_directives(reference, policy)
    yield from _redundant_cooldown_directive(reference, policy)
    yield from _redundant_opt_ins(reference, policy)


def _redundant_hold_back_directives[ReferenceT: Reference](
    reference: ReferenceT, policy: MarkerPolicy[ReferenceT]
) -> Iterator[tuple[str, Reason]]:
    """Yield each redundant directive steering the update, with the reason it is redundant.

    The policy says why an `ignore[update]`, a bound, or a level decides nothing for the reference. A redundant
    `ignore[update]` is reported alone, since a bound or a level beside it adds nothing to that report.
    """
    marker = reference.marker
    if marker.ignores(Scope.UPDATE) and (hold_back_reason := policy.hold_back_redundancy(reference)):
        yield marker.scope_directive(Scope.UPDATE), hold_back_reason
        return
    if (bound := marker.version_bound_directive) and (bound_reason := policy.bound_redundancy(reference)):
        yield bound, bound_reason
    if (level := marker.max_update_level.directive) and (level_reason := policy.level_redundancy_of(reference)):
        yield level, level_reason


def _redundant_cooldown_directive[ReferenceT: Reference](
    reference: ReferenceT, policy: MarkerPolicy[ReferenceT]
) -> Iterator[tuple[str, Reason]]:
    """Yield the cooldown the marker sets, with the reason it holds nothing back, where the policy gives one."""
    if (cooldown := reference.marker.cooldown_directive) and (reason := policy.cooldown_redundancy(reference)):
        yield cooldown, reason


def _redundant_opt_ins[ReferenceT: Reference](
    reference: ReferenceT, policy: MarkerPolicy[ReferenceT]
) -> Iterator[tuple[str, Reason]]:
    """Yield each opt-in the reference's marker writes that decides nothing, with the reason it is redundant."""
    marker = reference.marker
    reasons = {
        Scope.FLOATING_PIN: policy.floating_pin_redundancy(reference),
        Scope.HASH_DRIFT: hash_drift_redundancy(reference),
    }
    for scope, reason in reasons.items():
        if (redundancy := opt_in_redundancy(marker, scope, reason)) is not None:
            yield marker.allow_directive(scope), redundancy


def warn_about_redundant_warning_directives(
    reference: Reference, log: Logger, unchecked: Mapping[Scope, Cause], *, versions_checked_elsewhere: bool = False
) -> None:
    """Warn about each warning scope of the reference's marker that holds nothing back, saying why."""
    for written, reason in _redundant_warning_directives(
        reference, unchecked, versions_checked_elsewhere=versions_checked_elsewhere
    ):
        log.redundant_directive(reference, written, reason)


def _redundant_warning_directives(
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
