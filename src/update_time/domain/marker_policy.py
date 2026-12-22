"""The policies that a file's markers are judged by."""

from dataclasses import dataclass, replace
lazy from collections.abc import Callable, Container, Iterator, Mapping

from .marker import Scope
from .redundancy import WARNING_DIRECTIVES, Cause, Reason, hash_drift_redundancy, opt_in_redundancy
from .reference import Reference


@dataclass(frozen=True)
class MarkerPolicy[ReferenceT: Reference]:
    """Which directives steer the dependencies of a file, and why the others decide nothing.

    `hold_back_redundancy` gives the reason an `ignore[update]` keeps nothing for a reference, or None where it keeps
    the reference's version where it is. `bound_redundancy` gives the reason a bound decides nothing for a reference,
    or None where it narrows the versions the reference is updated to. `level_redundancy` does the same for a level,
    where the policy judges a level otherwise than a bound (see `level_redundancy_of`).

    `unchecked_scopes` names the warning scopes that Update-time leaves unchecked for a reference, each with the reason.
    `cooldown_redundancy` gives the reason a marker's cooldown holds nothing back for a reference, or None where it
    holds versions back. `floating_pin_redundancy` gives the reason an `allow[floating-pin]` keeps nothing floating for
    a reference. `versions_checked_elsewhere` says whether Update-time checks a reference without an exact pin at the
    version another file pins for it. Where it does, a yank or vulnerability directive on the reference is not
    redundant.
    """

    hold_back_redundancy: Callable[[ReferenceT], Cause | None]
    bound_redundancy: Callable[[ReferenceT], Reason | None]
    unchecked_scopes: Callable[[ReferenceT], Mapping[Scope, Cause]] = lambda _reference: {}
    cooldown_redundancy: Callable[[ReferenceT], Cause | None] = lambda _reference: Cause.COOLDOWN_PER_RUN
    floating_pin_redundancy: Callable[[ReferenceT], Cause] = lambda reference: (
        Cause.PIN_NOT_FLOATING if reference.current_version else Cause.RANGE_NEVER_PINNED
    )
    versions_checked_elsewhere: Callable[[ReferenceT], bool] = lambda _reference: False
    level_redundancy: Callable[[ReferenceT], Reason | None] | None = None

    def policy_leaving_unchecked(
        self, unchecked: Callable[[ReferenceT], bool], cause: Cause
    ) -> MarkerPolicy[ReferenceT]:
        """Return the policy with one more reason to leave the warnings about a reference unchecked.

        Where `unchecked` returns True for a reference, the policy leaves every warning scope of that reference
        unchecked, giving the cause as the reason.
        """
        unchecked_scopes = self.unchecked_scopes

        def scopes(reference: ReferenceT) -> Mapping[Scope, Cause]:
            """Return the scopes the policy leaves unchecked for the reference, or all of them for the cause."""
            return MarkerPolicy.every_warning_scope(cause) if unchecked(reference) else unchecked_scopes(reference)

        return replace(self, unchecked_scopes=scopes)

    @staticmethod
    def every_warning_scope(cause: Cause) -> dict[Scope, Cause]:
        """Return every warning scope, each left unchecked for the cause."""
        return {directive.scope: cause for directive in WARNING_DIRECTIVES}

    def policy_checking_versions(self, references: Container[ReferenceT]) -> MarkerPolicy[ReferenceT]:
        """Return the policy, checking the references at a version another file pins as well."""
        checks_elsewhere = self.versions_checked_elsewhere
        return replace(
            self, versions_checked_elsewhere=lambda reference: reference in references or checks_elsewhere(reference)
        )

    def keeps_the_version(self, reference: ReferenceT) -> bool:
        """Return whether the reference's marker carries an `ignore[update]` that keeps its version where it is."""
        return reference.marker.ignores(Scope.UPDATE) and self.steers_the_update(reference)

    def steers_the_update(self, reference: ReferenceT) -> bool:
        """Return whether the reference's marker steers the update, which it does where an `ignore[update]` keeps it."""
        return self.hold_back_redundancy(reference) is None

    def redundant_update_directives(self, reference: ReferenceT) -> Iterator[tuple[str, Reason]]:
        """Yield each redundant directive of the reference's marker about its update, with why it is redundant."""
        yield from self._redundant_hold_back_directives(reference)
        yield from self._redundant_cooldown_directive(reference)
        yield from self._redundant_opt_ins(reference)

    def _redundant_hold_back_directives(self, reference: ReferenceT) -> Iterator[tuple[str, Reason]]:
        """Yield each redundant directive steering the update, with the reason it is redundant.

        The policy says why an `ignore[update]`, a bound, or a level decides nothing for the reference. A redundant
        `ignore[update]` is reported alone, since a bound or a level beside it adds nothing to that report.
        """
        marker = reference.marker
        if marker.ignores(Scope.UPDATE) and (hold_back_reason := self.hold_back_redundancy(reference)):
            yield marker.scope_directive(Scope.UPDATE), hold_back_reason
            return
        if (bound := marker.version_bound_directive) and (bound_reason := self.bound_redundancy(reference)):
            yield bound, bound_reason
        if (level := marker.max_update_level.directive) and (level_reason := self.level_redundancy_of(reference)):
            yield level, level_reason

    def level_redundancy_of(self, reference: ReferenceT) -> Reason | None:
        """Return the reason a level decides nothing for the reference: the policy's own, or else the bound's."""
        return (self.level_redundancy or self.bound_redundancy)(reference)

    def _redundant_cooldown_directive(self, reference: ReferenceT) -> Iterator[tuple[str, Reason]]:
        """Yield the cooldown the marker sets, with the reason it holds nothing back, where the policy gives one."""
        if (cooldown := reference.marker.cooldown_directive) and (reason := self.cooldown_redundancy(reference)):
            yield cooldown, reason

    def _redundant_opt_ins(self, reference: ReferenceT) -> Iterator[tuple[str, Reason]]:
        """Yield each opt-in the reference's marker writes that decides nothing, with the reason it is redundant."""
        marker = reference.marker
        reasons = {
            Scope.FLOATING_PIN: self.floating_pin_redundancy(reference),
            Scope.HASH_DRIFT: hash_drift_redundancy(reference),
        }
        for scope, reason in reasons.items():
            if (redundancy := opt_in_redundancy(marker, scope, reason)) is not None:
                yield marker.allow_directive(scope), redundancy
