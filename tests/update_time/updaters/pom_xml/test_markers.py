"""Unit tests for the markers on a pom.xml dependency or plugin."""

from typing import Final
from unittest.mock import Mock, patch

from mutation_time.mutation import kills

from update_time.domain.bound import BoundRedundancy, Verb
from update_time.domain.marker import Marker, Scope, Threshold
from update_time.domain.redundancy import Cause, Reason, RedundantBound, bound_decides_nothing
from update_time.io.log import Logger
from update_time.manifests.pom_xml import PomXml
from update_time.package_managers.maven.marker_policy import (
    _marker_policy,
    _scopes_the_answers_leave_unchecked,
    _unchecked_scopes,
    report_markers,
)
from update_time.primitives.location import Location
from update_time.sources import maven_central
from update_time.sources.maven_central import serves
from update_time.updaters.update_pom_xml import _update_pom_xml, _update_pom_xmls

from tests.http_mocks import patch_get_response, requested_urls
from tests.mock_calls import first_arguments
from tests.update_time.domain_objects import bound
from tests.update_time.fixtures import VULNERABILITY_LEVEL_NONE
from tests.update_time.manifests.manifest_contents import (
    EFFECTIVE_GUAVA,
    GUAVA,
    PARENT_POM_ID,
    SUREFIRE,
    build_element,
    dependency_element,
    dependency_management_element,
    effective_dependency_element,
    effective_pom_declaring,
    guava_element,
    marked_at_its_version,
    plugin_element,
    pom_declaring,
    properties_element,
)
from tests.update_time.sources.maven_central_answers import GITBOX_SCM, maven_central_pom, maven_central_pom_url
from tests.update_time.sources.osv_answers import osv
from tests.update_time.updaters.fixtures import ADVISORY, VULNERABILITY

from .pom_xml_test_cases import (
    POM_ON_GITHUB,
    PomXmlTestCase,
    guava_twice_by_property,
    marked_at_its_element,
    marked_property,
    pom_marking_guava,
    stale_maven_central_release,
)

# The pom Maven Central serves beside guava's version where a test has it name a repository outside GitHub.
_POM_OUTSIDE_GITHUB: Final[str] = maven_central_pom(GITBOX_SCM)


class MarkerTest(PomXmlTestCase):
    """Unit tests for the markers that steer the update and the checks of a pom.xml dependency or plugin."""

    @kills.delete(report_markers, " and not marker.ignores(Scope.UPDATE)", case="a version")
    @kills.delete_statement(report_markers, "_LOG.ignored(declaration)", case="a bound naming a pre-release")
    def test_a_marker_holding_every_version_back_is_reported_as_holding_it_back(self):
        """Test that a marker holding every version back is reported once as holding the update, with its directive."""
        cases = {
            "a version": ("ignore[update]", "ignore[update]"),
            "a bound naming a pre-release": ("ignore[update<=34.1rc1]", "ignore[update<=34.1rc1]"),
        }
        for case, (directives, directive) in cases.items():
            with self.subTest(case=case):
                pom = self.updated_pom(pom_marking_guava(directives))
                self.assert_ignored_logged(GUAVA, Location(pom, 6), directive, among_others=True)
                self.assertEqual(len(self.records_of(Logger._held_back, versions="every version")), 1)
                self.assert_no_redundant_directive_logged()

    def test_a_cooldown_or_a_bound_is_not_reported_as_holding_the_update_back(self):
        """Test that a marker setting a cooldown or a bound is reported as recognised, and not as holding back."""
        for directives, marker in {
            "set[cooldown=30]": Marker(cooldown=Threshold(value=30)),
            "allow[update<34]": Marker(version_bound=bound(Verb.ALLOW, "update<34")),
        }.items():
            with self.subTest(directives=directives):
                pom = self.updated_pom(pom_marking_guava(directives))
                self.assert_recognised_marker_logged(GUAVA, Location(pom, 6), marker)
                self.assert_no_ignored_logged()

    def test_a_redundant_bound_on_a_version_maven_updates_is_warned_about(self):
        """Test that a bound that never has an effect or blocks every update is warned about."""
        for directives, redundancy in {
            "allow[update>=33]": BoundRedundancy.NO_EFFECT,
            "ignore[update>=33]": BoundRedundancy.BLOCKS_ALL,
        }.items():
            with self.subTest(directives=directives):
                pom = self.updated_pom(pom_marking_guava(directives))
                self.assert_logged(
                    Logger.redundant_directive,
                    dependency=GUAVA,
                    location=Location(pom, 6),
                    directive=directives,
                    reason=RedundantBound(redundancy, "33.0.0-jre"),
                )

    @kills.replace(_update_pom_xml, "report_markers(distinct,", "report_markers(resolved,")
    def test_a_marker_two_declarations_of_one_artefact_share_is_reported_once(self):
        """Test that a marker on a property both declarations of an artefact name, and its range, are reported once."""
        properties = marked_property("guava.version", "33.0.0-jre", "ignore[update>=34] set[stale-after=0]")
        pom = self.updated_pom(guava_twice_by_property(properties))
        marker = Marker(stale=Threshold(value=0), version_bound=bound(Verb.IGNORE, "update>=34"))
        self.assert_recognised_marker_logged(GUAVA, Location(pom, 3), marker)
        self.assertEqual(len(self.records_of(Logger.recognised_marker)), 1)
        self.assertEqual(len(self.records_of(Logger._held_back, versions="the versions [34,)")), 1)

    @kills.replace(_update_pom_xml, "with_resolved_coordinates(distinct)", "with_resolved_coordinates(resolved)")
    def test_two_declarations_of_one_artefact_sharing_a_line_are_checked_once(self):
        """Test that two declarations of an artefact naming one property are warned about once, at the property."""
        pom = self.find_pom(guava_twice_by_property(properties_element({"guava.version": "33.0.0-jre"})))
        with osv(ADVISORY), stale_maven_central_release():
            _update_pom_xmls()
        self.assert_stale_dependency_logged(GUAVA, "33.0.0-jre", Location(pom, 3), among_others=True)
        self.assertEqual(len(self.records_of(Logger.vulnerable_dependency)), 1)

    def test_a_marker_on_a_parents_property_is_redundant(self):
        """Test that a marker steering the update of a version a parent's property gives is redundant."""
        held_elsewhere = Cause.VERSION_HELD_ELSEWHERE
        markers = {
            "ignore[update]": (Marker(ignored_scopes=Scope.UPDATE), held_elsewhere),
            "allow[update>=33]": (
                Marker(version_bound=bound(Verb.ALLOW, "update>=33")),
                bound_decides_nothing(held_elsewhere),
            ),
            "set[cooldown=30]": (Marker(cooldown=Threshold(value=30)), held_elsewhere),
        }
        for directive, (marker, reason) in markers.items():
            with self.subTest(directive=directive):
                pom = self.find_pom_versioned_by_a_parent(directive)
                self.mock_serves.return_value = False
                _update_pom_xmls()
                self.assert_reported_as_redundant(Location(pom, 6), marker, directive, reason)

    def find_pom_versioned_by_a_parent(self, directives: str) -> Mock:
        """Discover a single mock pom.xml declaring guava at a property its parent declares, marked on line 6."""
        declared = pom_declaring(marked_at_its_version(guava_element("${guava.version}"), directives))
        return self.find_pom(declared, effective_pom_declaring(EFFECTIVE_GUAVA))

    def assert_reported_as_redundant(self, location: Location, marker: Marker, directive: str, reason: Reason) -> None:
        """Assert that guava's marker was recognised and reported as redundant, not as holding the update back."""
        self.assert_recognised_marker_logged(GUAVA, location, marker)
        self.assert_no_ignored_logged()
        self.assert_redundant_directive_logged(reason, GUAVA, location, directive)

    def test_an_ignored_update_beside_a_bound_on_a_parents_property_is_redundant(self):
        """Test that a marker ignoring the update and setting a bound is reported as a redundant `ignore[update]`."""
        pom = self.find_pom_versioned_by_a_parent("ignore[update] allow[update<34]")
        _update_pom_xmls()
        self.assert_redundant_directive_logged(Cause.VERSION_HELD_ELSEWHERE, GUAVA, Location(pom, 6), "ignore[update]")

    def test_a_marker_on_a_dependency_without_a_version_is_redundant(self):
        """Test that a marker steering the update of a version the parent pom manages is redundant here."""
        unversioned = _pom_marking_unversioned_guava("ignore[update]")
        managed_guava = effective_dependency_element(GUAVA, "33.0.0-jre", line=5, managed_at=(PARENT_POM_ID, 12))
        pom = self.updated_pom(unversioned, effective_pom_declaring(managed_guava))
        marker = Marker(ignored_scopes=Scope.UPDATE)
        self.assert_reported_as_redundant(Location(pom, 3), marker, "ignore[update]", Cause.VERSION_HELD_ELSEWHERE)

    @kills.delete(PomXml._declaration, "versioned_by_its_pom and ", case="a parent's property")
    @kills.replace(
        _marker_policy,
        "Cause.PLUGIN_NOT_UPDATED if declaration.literal_plugin_version else Cause.VERSION_HELD_ELSEWHERE",
        "Cause.VERSION_HELD_ELSEWHERE",
        case="a literal version",
    )
    def test_a_marker_on_a_plugin_maven_does_not_update_is_redundant(self):
        """Test that a marker steering a plugin's update is redundant where Maven does not update its version."""
        cases = {
            "a literal version": ("3.5.0", Cause.PLUGIN_NOT_UPDATED),
            "a parent's property": ("${parent.surefire.version}", Cause.VERSION_HELD_ELSEWHERE),
        }
        for case, (version, reason) in cases.items():
            with self.subTest(case=case):
                surefire = marked_at_its_version(plugin_element("maven-surefire-plugin", version), "ignore[update]")
                location = Location(self.updated_pom(pom_declaring(build=build_element(surefire))), 9)
                self.assert_recognised_marker_logged(SUREFIRE, location, Marker(ignored_scopes=Scope.UPDATE))
                self.assert_no_ignored_logged()
                self.assert_redundant_directive_logged(reason, SUREFIRE, location, "ignore[update]")

    def test_a_marker_silences_the_staleness_warning(self):
        """Test that a dependency whose marker sets `stale-after=0` is reported as silenced rather than as stale."""
        pom = self.find_marked_pom("set[stale-after=0]")
        with stale_maven_central_release():
            _update_pom_xmls()
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(Scope.STALE, GUAVA, Location(pom, 6), "set[stale-after=0]")

    def test_a_marker_silences_the_vulnerability_warning(self):
        """Test that a dependency whose marker ignores vulnerabilities is reported as silenced, not as vulnerable."""
        pom = self.find_marked_pom("set[vulnerability-level=none]")
        with osv(ADVISORY):
            _update_pom_xmls()
        self.assert_ignored_vulnerability_logged(
            GUAVA, Location(pom, 6), VULNERABILITY.advisory, "set[vulnerability-level=none]"
        )
        self.assert_no_warnings_logged()

    @kills.replace(_unchecked_scopes, "scopes_the_source_cannot_apply(maven_central.SOURCE, declaration.pinned)", "{}")
    def test_the_yanked_scope_is_reported_as_redundant(self):
        """Test that the `yanked` scope is reported as redundant, named alone beside another item."""
        pom = self.updated_pom(pom_marking_guava("ignore[update,yanked]"))
        self.assert_redundant_directive_logged(Cause.NO_YANK_CONCEPT, GUAVA, Location(pom, 6), "ignore[yanked]")

    def test_an_opt_in_is_reported_as_redundant(self):
        """Test that each opt-in is reported for the reason it decides nothing, with or without a version."""
        cases = {
            "floating": ("allow[floating-pin]", pom_marking_guava, 6, Cause.PIN_NOT_FLOATING),
            "hash drift": ("allow[hash-drift]", pom_marking_guava, 6, Cause.NO_HASH_PIN),
            "floating unversioned": ("allow[floating-pin]", _pom_marking_unversioned_guava, 3, Cause.PIN_NOT_FLOATING),
        }
        for case, (directive, pom_marking, line, reason) in cases.items():
            with self.subTest(case=case):
                pom = self.updated_pom(pom_marking(directive))
                self.assert_redundant_directive_logged(reason, GUAVA, Location(pom, line), directive)

    def test_a_scope_on_an_artefact_maven_central_does_not_serve_is_redundant(self):
        """Test that a scope on an artefact whose listing Maven Central does not serve is reported as redundant."""
        for directive in ("set[cooldown=30]", "set[stale-after=0]", "set[stale-after=90]", "ignore[archived]"):
            with self.subTest(directive=directive):
                pom = self.find_marked_pom(directive)
                with (
                    patch.object(maven_central, "serves", serves),
                    patch_get_response(ok=False, status_code=404, reason="Not Found", text=""),
                ):
                    _update_pom_xmls()
                self.assert_redundant_directive_logged(Cause.NOT_ON_MAVEN_CENTRAL, GUAVA, Location(pom, 6), directive)

    def test_a_vulnerable_scope_on_an_artefact_maven_central_does_not_serve_is_not_redundant(self):
        """Test that a `vulnerable` scope on an artefact Maven Central does not serve is not redundant."""
        pom = self.find_marked_pom("set[stale-after=0] set[vulnerability-level=none]")
        self.mock_serves.return_value = False
        with osv(ADVISORY):
            _update_pom_xmls()
        self.assert_redundant_directive_logged(
            Cause.NOT_ON_MAVEN_CENTRAL, GUAVA, Location(pom, 6), "set[stale-after=0]"
        )

    @kills.replace(
        _unchecked_scopes,
        "_CHECK_SCOPES, Cause.UNRESOLVED",
        "_CHECK_SCOPES[1:], Cause.UNRESOLVED",
        case="set[stale-after=0]",
    )
    @kills.replace(
        _unchecked_scopes,
        "_CHECK_SCOPES, Cause.UNRESOLVED",
        "_CHECK_SCOPES[::2], Cause.UNRESOLVED",
        case="ignore[archived]",
    )
    @kills.replace(
        _unchecked_scopes,
        "_CHECK_SCOPES, Cause.UNRESOLVED",
        "_CHECK_SCOPES[:2], Cause.UNRESOLVED",
        case="set[vulnerability-level=high]",
    )
    @kills.delete_statement(_marker_policy, "return Cause.UNRESOLVED_COORDINATES", case="set[cooldown=30]")
    def test_a_scope_on_coordinates_that_do_not_resolve_is_redundant(self):
        """Test that a scope on a dependency whose group names a property nothing resolves is redundant."""
        unresolved, reason = dependency_element("${spring.group}", "spring-core", "6.1.0"), Cause.UNRESOLVED_COORDINATES
        for directive in (
            "set[stale-after=0]",
            "ignore[archived]",
            "set[vulnerability-level=high]",
            "set[cooldown=30]",
        ):
            with self.subTest(directive=directive):
                pom = self.updated_pom(pom_declaring(marked_at_its_version(unresolved, directive)), effective_pom="")
                location = Location(pom, 6)
                self.assert_redundant_directive_logged(
                    reason, "${spring.group}:spring-core", location, directive, among_others=True
                )

    def test_an_archived_scope_on_an_artefact_without_a_github_repository_is_redundant(self):
        """Test that an `archived` scope is redundant where the artefact's pom names a repository outside GitHub."""
        pom = self.find_marked_pom("ignore[archived]")
        with self.maven_central_answering(_POM_OUTSIDE_GITHUB):
            _update_pom_xmls()
        self.assert_redundant_directive_logged(Cause.NO_GITHUB_REPOSITORY, GUAVA, Location(pom, 6), "ignore[archived]")

    def test_an_archived_scope_on_an_artefact_with_a_github_repository_is_not_redundant(self):
        """Test that an `archived` scope is not redundant where the artefact's pom names a repository on GitHub."""
        self.find_marked_pom("ignore[archived]")
        with self.maven_central_answering(POM_ON_GITHUB) as mock_get:
            _update_pom_xmls()
        self.assertIn(maven_central_pom_url(GUAVA, "33.0.0-jre"), requested_urls(mock_get))
        self.assert_none_logged(
            Logger.redundant_directive, "redundant archived scope", reason=Cause.NO_GITHUB_REPOSITORY
        )

    @kills.replace(_scopes_the_answers_leave_unchecked, "if marker.directive_for(Scope.ARCHIVED) and ", "if ")
    def test_an_artefact_without_a_cooldown_stale_or_archived_scope_is_not_asked_about(self):
        """Test that Maven Central is asked only about the artefact marked with a `cooldown`, `stale`, or `archived`."""
        commons_io = dependency_element("commons-io", "commons-io", "2.16.1")
        declared = pom_declaring(
            marked_at_its_version(guava_element("33.0.0-jre"), "set[vulnerability-level=none]"),
            marked_at_its_version(commons_io, "ignore[archived] set[stale-after=0]"),
        )
        self.find_pom(declared)
        _update_pom_xmls()
        self.assertEqual(first_arguments(self.mock_serves), ["commons-io:commons-io"])
        self.assertEqual(first_arguments(self.mock_lacks_a_github_repository), ["commons-io:commons-io"])

    @kills.delete_statement(
        _scopes_the_answers_leave_unchecked,
        "unchecked[Scope.VULNERABLE] = Cause.NO_RESOLVED_VERSION_TO_CHECK_FOR_A_VULNERABILITY",
    )
    def test_a_vulnerable_scope_on_an_unresolved_version_is_redundant(self):
        """Test that a `vulnerable` scope on a version Maven leaves unresolved is reported as redundant."""
        pom = self.find_unresolved_pom("set[vulnerability-level=high]")
        _update_pom_xmls()
        self.assert_redundant_directive_logged(
            Cause.NO_RESOLVED_VERSION_TO_CHECK_FOR_A_VULNERABILITY,
            GUAVA,
            Location(pom, 7),
            "set[vulnerability-level=high]",
        )

    def find_unresolved_pom(self, directives: str) -> Mock:
        """Discover a single mock pom.xml managing guava at an undeclared property, marked on line 7.

        The effective pom copies the managed version from the pom, without resolving it.
        """
        managed = dependency_management_element(marked_at_its_version(guava_element("${guava.version}"), directives))
        effective_guava = effective_dependency_element(GUAVA, "${guava.version}", line=6)
        effective_pom = effective_pom_declaring(managed=dependency_management_element(effective_guava))
        return self.find_pom(pom_declaring(managed=managed), effective_pom)

    @kills.delete(_scopes_the_answers_leave_unchecked, " and declaration.resolved_by_effective_pom")
    def test_a_vulnerable_scope_without_an_effective_pom_is_not_redundant(self):
        """Test that a `vulnerable` scope on a parent's version, without an effective pom, is not reported."""
        element = marked_at_its_version(guava_element("${guava.version}"), "set[vulnerability-level=none]")
        pom = self.updated_pom(pom_declaring(element), effective_pom="")
        self.assert_recognised_marker_logged(GUAVA, Location(pom, 6), VULNERABILITY_LEVEL_NONE)
        self.assert_no_redundant_directive_logged()


def _pom_marking_unversioned_guava(directives: str) -> str:
    """Return a pom declaring guava without a version, with a marker carrying the directives on line 3."""
    return pom_declaring(marked_at_its_element(guava_element(None), directives))
