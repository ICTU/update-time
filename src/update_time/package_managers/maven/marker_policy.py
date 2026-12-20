"""Which directives on a pom's dependencies and plugins decide nothing, and the report of their markers."""

from typing import Final

from update_time.domain.marker import Scope
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import Cause, Reason, bound_decides_nothing, scopes_the_source_cannot_apply
from update_time.io.log import Logger, get_logger
from update_time.manifests.pom_xml import Declaration, fully_resolved, is_resolved
from update_time.markers.report import report_marker, warn_about_redundant_directives, warn_if_the_bound_is_redundant
from update_time.sources import maven_central

from .versions_plugin import range_held_back

_LOG: Final[Logger] = get_logger("pom.xml")

# The scopes of the checks that Update-time runs on a dependency or plugin at its own line.
_CHECK_SCOPES: Final[tuple[Scope, ...]] = (Scope.STALE, Scope.ARCHIVED, Scope.VULNERABLE)


def report_markers(
    declared: list[Declaration], declarations_checked_at_their_own_line: list[Declaration], *, pom_names_rules: bool
) -> None:
    """Report the marker of each dependency and plugin, named as Maven resolves it, and the range a bound holds back.

    Where Maven does not update the version, or follows rules the pom names, a marker holds nothing back. A bound that
    the rule set cannot express holds every version back, as an `ignore[update]` does.
    """
    policy = _marker_policy(declarations_checked_at_their_own_line, pom_names_rules=pom_names_rules)
    for declaration in declared:
        steers_the_update = policy.steers_the_update(declaration)
        held_back = range_held_back(declaration) if steers_the_update else ""
        marker = declaration.marker
        report_marker(declaration, _LOG, steers_the_update=steers_the_update)
        if held_back is None and not marker.ignores(Scope.UPDATE):
            _LOG.ignored(declaration)
        elif held_back:
            _LOG.holding_back_range(declaration, held_back)
        if steers_the_update:
            warn_if_the_bound_is_redundant(declaration, _LOG)
    warn_about_redundant_directives(declared, _LOG, policy)


def _marker_policy(
    declarations_checked_at_their_own_line: list[Declaration], *, pom_names_rules: bool
) -> MarkerPolicy[Declaration]:
    """Return the policy for the markers of a pom's dependencies and plugins.

    A cooldown also holds nothing back on an artefact Maven Central does not serve.
    """

    def reason(declaration: Declaration) -> Cause | None:
        """Return why the declaration's marker steers nothing of what Maven adopts, or None where it does."""
        if not declaration.maven_updates_the_version:
            return Cause.PLUGIN_NOT_UPDATED if declaration.literal_plugin_version else Cause.VERSION_HELD_ELSEWHERE
        return Cause.RULES_OF_THE_POM if pom_names_rules else None

    def bound_redundancy(declaration: Declaration) -> Reason | None:
        cause = reason(declaration)
        return None if cause is None else bound_decides_nothing(cause)

    def cooldown_redundancy(declaration: Declaration) -> Cause | None:
        if steering_reason := reason(declaration):
            return steering_reason
        if not is_resolved(declaration.dependency):
            return Cause.UNRESOLVED_COORDINATES
        return Cause.NOT_ON_MAVEN_CENTRAL if _not_on_maven_central(declaration) else None

    return MarkerPolicy(
        hold_back_redundancy=reason,
        bound_redundancy=bound_redundancy,
        cooldown_redundancy=cooldown_redundancy,
        floating_pin_redundancy=lambda _declaration: Cause.PIN_NOT_FLOATING,
        unchecked_scopes=lambda declaration: _unchecked_scopes(
            declaration, left_to_a_managing_declaration=declaration not in declarations_checked_at_their_own_line
        ),
        versions_checked_elsewhere=lambda _declaration: True,
    )


def _not_on_maven_central(declaration: Declaration) -> bool:
    """Return whether Maven Central does not serve the artefact."""
    return not maven_central.serves(declaration.dependency)


def _unchecked_scopes(declaration: Declaration, *, left_to_a_managing_declaration: bool) -> dict[Scope, Cause]:
    """Return each warning scope that Update-time leaves unchecked for the declaration, with the reason.

    They include the scopes Maven Central cannot apply. A repository serves nothing under coordinates that do not
    resolve. A declaration leaving its version to a scanned pom is checked at the managing declaration.
    """
    unchecked = scopes_the_source_cannot_apply(maven_central.SOURCE, declaration.pinned)
    if not is_resolved(declaration.dependency):
        return unchecked | dict.fromkeys(_CHECK_SCOPES, Cause.UNRESOLVED_COORDINATES)
    if left_to_a_managing_declaration:
        return unchecked | dict.fromkeys(_CHECK_SCOPES, Cause.CHECKED_AT_THE_MANAGING_DECLARATION)
    return unchecked | _scopes_the_answers_leave_unchecked(declaration)


def _scopes_the_answers_leave_unchecked(declaration: Declaration) -> dict[Scope, Cause]:
    """Return each check scope that OSV, Maven Central, or GitHub cannot answer for the declaration, with the reason.

    Maven Central is asked about an artefact only where the marker writes a scope that its answer decides.
    """
    unchecked: dict[Scope, Cause] = {}
    if not has_a_version_osv_can_match(declaration) and declaration.resolved_by_effective_pom:
        unchecked[Scope.VULNERABLE] = Cause.NO_RESOLVED_VERSION_TO_CHECK_FOR_A_VULNERABILITY
    marker = declaration.marker
    if marker.directive_for(Scope.ARCHIVED) and maven_central.lacks_a_github_repository(declaration.dependency):
        unchecked[Scope.ARCHIVED] = Cause.NO_GITHUB_REPOSITORY
    if (marker.directive_for(Scope.STALE) or marker.directive_for(Scope.ARCHIVED)) and _not_on_maven_central(
        declaration
    ):
        unchecked |= dict.fromkeys((Scope.STALE, Scope.ARCHIVED), Cause.NOT_ON_MAVEN_CENTRAL)
    return unchecked


def has_a_version_osv_can_match(declaration: Declaration) -> bool:
    """Return whether the pom names the declaration's version whole, which OSV needs to match an advisory to."""
    return fully_resolved(declaration.pinned)
