"""Which directives on a pom's dependencies and plugins decide nothing, and the report of their markers."""

from typing import TYPE_CHECKING, Final

from update_time.domain.marker import Scope
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import Cause
from update_time.io.log import get_logger
from update_time.manifests.pom_xml import is_resolved
from update_time.markers.report import (
    report_marker,
    warn_about_redundant_update_directives,
    warn_if_the_bound_is_redundant,
)
from update_time.sources import maven_central

from .versions_plugin import range_held_back

if TYPE_CHECKING:
    from update_time.io.log import Logger
    from update_time.manifests.pom_xml import Declaration

_LOG: Final[Logger] = get_logger("pom.xml")


def report_markers(declared: list[Declaration], *, pom_names_rules: bool) -> None:
    """Report the marker of each dependency and plugin, named as Maven resolves it, and the range a bound holds back.

    Where Maven does not update the version, or follows rules the pom names, a marker holds nothing back. A bound that
    the rule set cannot express holds every version back, as an `ignore[update]` does.
    """
    policy = _marker_policy(pom_names_rules=pom_names_rules)
    for declaration in declared:
        steers_the_update = policy.steers_the_update(declaration)
        held_back = range_held_back(declaration) if steers_the_update else ""
        marker = declaration.marker
        report_marker(declaration, _LOG, steers_the_update=steers_the_update)
        if held_back is None and not marker.ignores(Scope.UPDATE):
            _LOG.ignored(declaration)
        elif held_back:
            _LOG.holding_back_range(declaration, held_back, marker.version_bound_directive)
        warn_about_redundant_update_directives(declaration, _LOG, policy)
        _report_redundant_directives(declaration, steers_the_update=steers_the_update)


def _marker_policy(*, pom_names_rules: bool) -> MarkerPolicy[Declaration]:
    """Return the policy for the markers of a pom's dependencies and plugins.

    A cooldown also holds nothing back on an artefact Maven Central does not serve.
    """

    def reason(declaration: Declaration) -> Cause | None:
        """Return why the declaration's marker steers nothing of what Maven adopts, or None where it does."""
        if not declaration.maven_updates_the_version:
            return Cause.PLUGIN_NOT_UPDATED if declaration.literal_plugin_version else Cause.VERSION_HELD_ELSEWHERE
        return Cause.RULES_OF_THE_POM if pom_names_rules else None

    def cooldown_redundancy(declaration: Declaration) -> Cause | None:
        if steering_reason := reason(declaration):
            return steering_reason
        return Cause.NOT_ON_MAVEN_CENTRAL if _not_on_maven_central(declaration) else None

    return MarkerPolicy(
        hold_back_redundancy=reason,
        bound_redundancy=reason,
        cooldown_redundancy=cooldown_redundancy,
        floating_pin_redundancy=lambda _declaration: Cause.PIN_NOT_FLOATING,
    )


def _not_on_maven_central(declaration: Declaration) -> bool:
    """Return whether Maven Central does not serve the artefact, asking only about one whose coordinates resolve."""
    return is_resolved(declaration.dependency) and not maven_central.serves(declaration.dependency)


def _report_redundant_directives(declaration: Declaration, *, steers_the_update: bool) -> None:
    """Report a bound that decides nothing at the declaration's version, and the `yanked` scope, as redundant."""
    if steers_the_update:
        warn_if_the_bound_is_redundant(declaration, _LOG)
    if yanked := declaration.marker.directive_for(Scope.YANKED):
        _LOG.redundant_directive(declaration, yanked, Cause.NO_YANK_CONCEPT)


def report_redundant_scopes(declared: list[Declaration], left_to_a_managing_declaration: list[Declaration]) -> None:
    """Report the scopes that decide nothing: on a declaration a managing declaration checks, and on an artefact."""
    _report_scopes_checked_at_the_managing_declaration(left_to_a_managing_declaration)
    _report_scopes_off_maven_central(declared)
    _report_archived_scopes_without_a_github_repository(declared)


def _report_scopes_checked_at_the_managing_declaration(left_to_a_managing_declaration: list[Declaration]) -> None:
    """Report the `stale`, `archived`, and `vulnerable` scopes of each declaration as redundant."""
    for declaration in left_to_a_managing_declaration:
        for scope in (Scope.STALE, Scope.ARCHIVED, Scope.VULNERABLE):
            if directive := declaration.marker.directive_for(scope):
                _LOG.redundant_directive(declaration, directive, Cause.CHECKED_AT_THE_MANAGING_DECLARATION)


def _report_scopes_off_maven_central(  # simplint: ignore[single-caller-helper] # one of report_redundant_scopes' three
    declared: list[Declaration],
) -> None:
    """Report as redundant each `stale` and `archived` scope on an artefact Maven Central does not serve."""
    for declaration in declared:
        marker = declaration.marker
        directives = list(filter(None, (marker.directive_for(Scope.STALE), marker.directive_for(Scope.ARCHIVED))))
        if directives and _not_on_maven_central(declaration):
            for directive in directives:
                _LOG.redundant_directive(declaration, directive, Cause.NOT_ON_MAVEN_CENTRAL)


def _report_archived_scopes_without_a_github_repository(declared: list[Declaration]) -> None:
    """Report as redundant each `archived` scope on an artefact whose poms do not name a GitHub repository."""
    for declaration in declared:
        archived = declaration.marker.directive_for(Scope.ARCHIVED)
        if archived and maven_central.lacks_a_github_repository(declaration.dependency):
            _LOG.redundant_directive(declaration, archived, Cause.NO_GITHUB_REPOSITORY)
