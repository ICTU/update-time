"""The policies that a file's markers are judged by."""

from dataclasses import dataclass, replace
lazy from collections.abc import Callable, Mapping

from .marker import Scope
from .redundancy import WARNING_DIRECTIVES, Cause, Reason, bound_decides_nothing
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

    @property
    def policy_for_more_than_one_manager(self) -> MarkerPolicy[ReferenceT]:
        """Return the policy for a file whose project's lock files or tables name more than one package manager."""
        return self.policy_for_files_left_as_they_are(Cause.MORE_THAN_ONE_MANAGER)

    def policy_for_files_left_as_they_are(self, cause: Cause) -> MarkerPolicy[ReferenceT]:
        """Return the policy for a file whose dependencies Update-time leaves as they are, for the cause given."""
        return replace(
            self,
            hold_back_redundancy=lambda _reference: cause,
            bound_redundancy=lambda _reference: bound_decides_nothing(cause),
            level_redundancy=None,
            cooldown_redundancy=lambda _reference: cause,
        )

    @property
    def policy_for_a_workspace_root_outside_the_scan(self) -> MarkerPolicy[ReferenceT]:
        """Return the policy for a file whose workspace root lies outside the scan root."""
        return self.policy_for_files_left_as_they_are(Cause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN)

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

    def keeps_the_version(self, reference: ReferenceT) -> bool:
        """Return whether the reference's marker carries an `ignore[update]` that keeps its version where it is."""
        return reference.marker.ignores(Scope.UPDATE) and self.steers_the_update(reference)

    def steers_the_update(self, reference: ReferenceT) -> bool:
        """Return whether the reference's marker steers the update, which it does where an `ignore[update]` keeps it."""
        return self.hold_back_redundancy(reference) is None

    def level_redundancy_of(self, reference: ReferenceT) -> Reason | None:
        """Return the reason a level decides nothing for the reference: the policy's own, or else the bound's."""
        return (self.level_redundancy or self.bound_redundancy)(reference)
