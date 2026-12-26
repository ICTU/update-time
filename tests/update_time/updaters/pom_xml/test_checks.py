"""Unit tests for the checks the pom.xml updater runs over the dependencies and plugins of a pom."""

from pathlib import Path
from typing import Final
from unittest.mock import Mock, patch

from mutation_time.mutation import kills

from update_time.domain.dependency import PinnedDependency
from update_time.domain.redundancy import Cause
from update_time.io.log import (
    _effective_pom_without_input_locations,
    _unreadable_effective_pom,
    _unreadable_updated_pom_reason,
)
from update_time.manifests.pom_xml import _input_location, _managed_versions, has_input_locations
from update_time.package_managers.maven import marker_policy
from update_time.package_managers.maven.reactor import _ReactorModule
from update_time.primitives.location import Location
from update_time.sources import maven_central
from update_time.updaters.update_pom_xml import _update_pom_xml, _update_pom_xmls

from tests.mock_calls import first_arguments
from tests.update_time.io.log_messages import effective_pom_unused, pom_changes_unknown
from tests.update_time.manifests.manifest_contents import (
    EFFECTIVE_GUAVA,
    GUAVA,
    PARENT_POM_ID,
    SCANNED_POM_COORDINATES,
    SCANNED_POM_ID,
    SUREFIRE,
    build_element,
    dependency_element,
    dependency_management_element,
    effective_dependency_element,
    effective_plugin_element,
    effective_pom_declaring,
    guava_element,
    plugin_element,
    pom_coordinates,
    pom_declaring,
    profiles_element,
    properties_element,
)
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.osv_answers import osv
from tests.update_time.updaters.fixtures import ADVISORY, VULNERABILITY

from .pom_xml_test_cases import (
    POM_DECLARING_GUAVA,
    POM_ON_GITHUB,
    PROJECT_DIRECTORY,
    RULE_SET_FILE,
    PomXmlTestCase,
    assert_osv_asked_about_maven,
    marked_at_its_element,
    maven_command,
    maven_failed,
    stale_maven_central_release,
)

# A parent and a child scanned together. Both runs read the child's effective pom, which locates the child's guava on
# a line the parent declares nothing on, so the parent's run reads guava's version off the parent alone.
# The parent, named `PARENT_POM_ID`, manages guava's version on line 10.
_PARENT_MANAGING_GUAVA: Final[str] = pom_declaring(
    coordinates=pom_coordinates("parent", "org.example", "1.0"),
    managed=dependency_management_element(guava_element("33.0.0-jre")),
)
# The parent managing guava's version on line 13 by its own property, on line 6.
_PARENT_MANAGING_GUAVA_BY_PROPERTY: Final[str] = pom_declaring(
    coordinates=pom_coordinates("parent", "org.example", "1.0"),
    properties=properties_element({"guava.version": "33.0.0-jre"}),
    managed=dependency_management_element(guava_element("${guava.version}")),
)


# The child, which declares guava without a version on line 5, and its `<artifactId>` on line 7.
_CHILD_LEAVING_GUAVAS_VERSION: Final[str] = pom_declaring(guava_element(None), coordinates=SCANNED_POM_COORDINATES)
# The child's effective pom, which locates guava's version where the parent manages it, on line 10.
_CHILDS_EFFECTIVE_POM: Final[str] = effective_pom_declaring(
    effective_dependency_element(GUAVA, "33.0.0-jre", line=7, managed_at=(PARENT_POM_ID, 10))
)
# The effective pom of the child declaring guava in its profile. Maven lists that guava without a version, and lists
# the guava the parent manages, its `<artifactId>` on line 9 and its version on line 10.
_CHILDS_EFFECTIVE_POM_LISTING_A_PROFILE: Final[str] = effective_pom_declaring(
    managed=dependency_management_element(
        effective_dependency_element(GUAVA, "33.0.0-jre", line=9, declared_by=PARENT_POM_ID)
    ),
    profiles=profiles_element(effective_dependency_element(GUAVA, None, line=12)),
)


class CheckTest(PomXmlTestCase):
    """Unit tests for the vulnerability, staleness, and archival checks, and for the versions they check."""

    def test_osv_is_asked_about_the_version_the_run_lands_on(self):
        """Test that OSV is asked in the Maven ecosystem about the version after the run, not the effective pom's."""
        before, after = POM_DECLARING_GUAVA, pom_declaring(guava_element("33.7.1-jre"))
        self.find_rewritten_pom(before, after, effective_pom_declaring(EFFECTIVE_GUAVA))
        with osv() as mock_post:
            _update_pom_xmls()
        assert_osv_asked_about_maven(mock_post, (GUAVA, "33.7.1-jre"))

    def test_a_version_maven_rejects_is_asked_about_for_staleness_alone(self):
        """Test that a version Maven rejects reaches Maven Central but not OSV, and that Maven's error is reported."""
        # Maven stops before any goal runs, so it prints its error but does not write an effective pom.
        spring = "'dependencies.dependency.version' for org.springframework:spring-core:jar"
        cases = {
            "property": (
                "${spring.version}",
                f"[ERROR] {spring} must be a valid version but is '${{spring.version}}'.",
            ),
            "empty": ("", f"[ERROR] {spring} is missing."),
            "missing": (None, f"[ERROR] {spring} is missing."),
        }
        for case, (version, output) in cases.items():
            with self.subTest(case=case):
                unversioned = dependency_element("org.springframework", "spring-core", version)
                self.find_pom(pom_declaring(guava_element("33.0.0-jre"), unversioned), "")
                self.mock_run.side_effect = maven_failed(output)
                with osv() as mock_post:
                    _update_pom_xmls()
                self.assert_command_failed_logged(maven_command(rules=RULE_SET_FILE), output)
                # Guava is asked about, so the dependency beside it going unasked says something about its version.
                assert_osv_asked_about_maven(mock_post, (GUAVA, "33.0.0-jre"))
                # Staleness judges the coordinates alone, so the dependency OSV skips still reaches Maven Central.
                self.assertEqual(
                    first_arguments(self.mock_project),
                    [
                        PinnedDependency(GUAVA, "33.0.0-jre"),
                        PinnedDependency("org.springframework:spring-core", version or ""),
                    ],
                )

    def test_a_vulnerable_artefact_is_warned_about_as_maven_resolves_it(self):
        """Test that a dependency or plugin an advisory names is warned about as Maven resolves it."""
        # Maven lists the properties the parent declares in the effective pom.
        effective_guava_pom = effective_pom_declaring(
            effective_dependency_element(GUAVA, "33.0.0-jre", line=5),
            properties=properties_element({"guava.artifact": "guava"}),
        )
        # The parent manages surefire's version. Surefire is in Maven's default plugin group, so the effective pom
        # leaves out its `<groupId>`.
        surefire = effective_plugin_element(SUREFIRE, "3.5.0", line=8, managed_at=(PARENT_POM_ID, 12))
        # The warning names the line of the `<version>` element, or of the `<plugin>` lacking one.
        cases = {
            "a dependency's version from the parent": (
                pom_declaring(guava_element("${guava.version}")),
                effective_guava_pom,
                GUAVA,
                "33.0.0-jre",
                6,
            ),
            "a dependency's artifact from the parent": (
                pom_declaring(dependency_element("com.google.guava", "${guava.artifact}", "33.0.0-jre")),
                effective_guava_pom,
                GUAVA,
                "33.0.0-jre",
                6,
            ),
            "a plugin without a version": (
                pom_declaring(build=build_element(plugin_element("maven-surefire-plugin", None))),
                effective_pom_declaring(build=build_element(surefire)),
                SUREFIRE,
                "3.5.0",
                6,
            ),
        }
        for case, (declared, effective_pom, name, version, line) in cases.items():
            with self.subTest(case=case):
                pom = self.find_pom(declared, effective_pom)
                with osv(ADVISORY):
                    _update_pom_xmls()
                self.assert_vulnerable_dependency_logged(name, version, VULNERABILITY, Location(pom, line))

    def test_a_plugin_its_own_pom_manages_is_warned_about_once(self):
        """Test that a plugin the pom declares without a version, and manages, is warned about once."""
        managed = plugin_element("maven-surefire-plugin", "3.5.0")
        build = build_element(plugin_element("maven-surefire-plugin", None), managed=managed)
        declared = pom_declaring(coordinates=SCANNED_POM_COORDINATES, build=build)
        # The pom manages surefire's version on line 12, and declares surefire without a version on line 17.
        effective_managed = effective_plugin_element(SUREFIRE, "3.5.0", line=11)
        unversioned = effective_plugin_element(SUREFIRE, "3.5.0", line=19, managed_at=(SCANNED_POM_ID, 12))
        effective_pom = effective_pom_declaring(build=build_element(unversioned, managed=effective_managed))
        pom = self.find_pom(declared, effective_pom)
        with stale_maven_central_release("3.5.0"):
            _update_pom_xmls()
        self.assert_stale_dependency_logged(SUREFIRE, "3.5.0", Location(pom, 12))

    def test_a_declaration_in_an_inactive_profile_is_warned_about_at_its_managing_declaration(self):
        """Test that a versionless declaration in a profile Maven does not activate is skipped for its managing one."""
        child = _child_declaring_in_a_profile(guava_element(None))
        # The pom manages surefire's version on line 12, and declares surefire without a version on line 27, in the
        # `<pluginManagement>` of its profile, with its `<artifactId>` on line 29.
        own = pom_declaring(
            coordinates=SCANNED_POM_COORDINATES,
            build=build_element(managed=plugin_element("maven-surefire-plugin", "3.5.0")),
            profiles=profiles_element(build=build_element(managed=plugin_element("maven-surefire-plugin", None))),
        )
        owns_effective_pom = effective_pom_declaring(
            build=build_element(managed=effective_plugin_element(SUREFIRE, "3.5.0", line=11)),
            profiles=profiles_element(build=build_element(managed=effective_plugin_element(SUREFIRE, None, line=29))),
        )
        # The child's profile manages guava's version on line 14, where the parent, outside the scan, manages another.
        # The profile's versionless guava has its `<artifactId>` on line 21.
        managing_in_its_profile = _child_declaring_in_a_profile(
            guava_element(None), managed=dependency_management_element(guava_element("33.0.0-jre"))
        )
        effective_pom_managing_in_its_profile = effective_pom_declaring(
            managed=dependency_management_element(
                effective_dependency_element(GUAVA, "32.0.0-jre", line=9, declared_by=PARENT_POM_ID)
            ),
            profiles=profiles_element(
                effective_dependency_element(GUAVA, None, line=21),
                managed=dependency_management_element(effective_dependency_element(GUAVA, "33.0.0-jre", line=13)),
            ),
        )
        # The managing pom comes first.
        cases = {
            "a dependency a scanned parent manages": (
                (_PARENT_MANAGING_GUAVA, child),
                _CHILDS_EFFECTIVE_POM_LISTING_A_PROFILE,
                GUAVA,
                "33.0.0-jre",
                10,
            ),
            "a plugin its own pom manages": ((own,), owns_effective_pom, SUREFIRE, "3.5.0", 12),
            "a dependency its own profile manages": (
                (managing_in_its_profile,),
                effective_pom_managing_in_its_profile,
                GUAVA,
                "33.0.0-jre",
                14,
            ),
        }
        for case, (contents, effective_pom, artefact, version, line) in cases.items():
            with self.subTest(case=case):
                managing, *_ = self.find_poms(*contents, effective_pom=effective_pom)
                with stale_maven_central_release(version):
                    _update_pom_xmls()
                self.assert_stale_dependency_logged(artefact, version, Location(managing, line))

    def test_an_unmanaged_declaration_in_an_inactive_profile_is_checked_for_staleness_alone(self):
        """Test that a versionless declaration in a profile no management section covers is checked by coordinates."""
        declared = _child_declaring_in_a_profile(guava_element(None))
        effective_pom = effective_pom_declaring(
            profiles=profiles_element(effective_dependency_element(GUAVA, None, line=12))
        )
        pom = self.find_pom(declared, effective_pom)
        with stale_maven_central_release(), osv(ADVISORY) as mock_post:
            _update_pom_xmls()
        self.assert_stale_dependency_logged(GUAVA, "33.0.0-jre", Location(pom, 10))
        mock_post.assert_not_called()  # OSV needs a version to match an advisory to.

    def test_a_version_a_scanned_pom_manages_is_warned_about_where_it_resolves(self):
        """Test that a version a scanned parent manages is warned about in the parent, or in both poms.

        The child is warned about as well where the parent manages the version by a property the parent inherits. The
        scan finds the child first, so the child's run needs the parent's name before the parent's own run.
        """
        # This parent manages guava's version on line 10, by a property a pom above it declares.
        inheriting = pom_declaring(
            coordinates=pom_coordinates("parent", "org.example", "1.0"),
            managed=dependency_management_element(guava_element("${guava.version}")),
        )
        cases = {"a version of its own": (_PARENT_MANAGING_GUAVA, False), "an inherited property": (inheriting, True)}
        for case, (parent, child_warned_about) in cases.items():
            with self.subTest(case=case):
                child, parent_pom = self.find_poms(
                    _CHILD_LEAVING_GUAVAS_VERSION, parent, effective_pom=_CHILDS_EFFECTIVE_POM
                )
                with stale_maven_central_release():
                    _update_pom_xmls()
                children = [Location(child, 5)] if child_warned_about else []
                self.assert_stale_dependency_logged(GUAVA, "33.0.0-jre", *children, Location(parent_pom, 10))

    @kills.replace(
        _update_pom_xml,
        "report_markers(distinct, declared,",
        "report_markers(distinct, distinct,",
        case="set[stale-after=90]",
    )
    @kills.replace(marker_policy, "(Scope.STALE, Scope.ARCHIVED, ", "(Scope.ARCHIVED, ", case="set[stale-after=90]")
    @kills.replace(marker_policy, "(Scope.STALE, Scope.ARCHIVED, ", "(Scope.STALE, ", case="ignore[archived]")
    @kills.replace(
        marker_policy, "Scope.ARCHIVED, Scope.VULNERABLE)", "Scope.ARCHIVED)", case="set[vulnerability-level=high]"
    )
    def test_a_check_scope_on_a_version_a_scanned_pom_manages_is_redundant(self):
        """Test that a scope steering a check of a child leaving its version to a scanned parent is redundant."""
        for directive in ("set[stale-after=90]", "ignore[archived]", "set[vulnerability-level=high]"):
            with self.subTest(directive=directive):
                child_pom = self.find_child_leaving_its_version(directive)
                self.mock_serves.return_value = False
                _update_pom_xmls()
                self.assert_redundant_directive_logged(
                    Cause.CHECKED_AT_THE_MANAGING_DECLARATION, GUAVA, Location(child_pom, 5), directive
                )

    def find_child_leaving_its_version(self, directives: str) -> Mock:
        """Discover a child leaving guava's version to the scanned parent, marked on line 5, and return the child."""
        marked = marked_at_its_element(guava_element(None), directives)
        child = pom_declaring(marked, coordinates=SCANNED_POM_COORDINATES)
        child_pom, _ = self.find_poms(child, _PARENT_MANAGING_GUAVA, effective_pom=_CHILDS_EFFECTIVE_POM)
        return child_pom

    def test_a_child_overriding_its_managed_version_keeps_its_checks_and_marker(self):
        """Test that a child overriding its managed version is checked at its own, and its marker is not redundant."""
        child = pom_declaring(
            marked_at_its_element(guava_element(None), "set[stale-after=0]"),
            coordinates=SCANNED_POM_COORDINATES,
            properties=properties_element({"guava.version": "33.7.1-jre"}),
        )
        # The child declares guava without a version on line 8, and its `<artifactId>` on line 10.
        unversioned = effective_dependency_element(GUAVA, "33.7.1-jre", line=10, managed_at=(PARENT_POM_ID, 13))
        child_pom, parent_pom = self.find_poms(
            child,
            _PARENT_MANAGING_GUAVA_BY_PROPERTY,
            effective_pom=effective_pom_declaring(unversioned),
        )
        with osv(ADVISORY):
            _update_pom_xmls()
        self.assert_vulnerable_dependency_logged(
            GUAVA, "33.7.1-jre", VULNERABILITY, Location(child_pom, 8), among_others=True
        )
        self.assert_vulnerable_dependency_logged(
            GUAVA, "33.0.0-jre", VULNERABILITY, Location(parent_pom, 6), among_others=True
        )
        self.assert_no_redundant_directive_logged()

    @kills.replace(_managed_versions, "_interpolated(version.text, property_elements) for", "version.text for")
    def test_a_version_managed_by_a_parents_own_property_is_warned_about_there(self):
        """Test that a child is skipped where the parent manages its version by a property the parent declares."""
        unversioned = effective_dependency_element(GUAVA, "33.0.0-jre", line=7, managed_at=(PARENT_POM_ID, 13))
        _, parent_pom = self.find_poms(
            _CHILD_LEAVING_GUAVAS_VERSION,
            _PARENT_MANAGING_GUAVA_BY_PROPERTY,
            effective_pom=effective_pom_declaring(unversioned),
        )
        with osv(ADVISORY):
            _update_pom_xmls()
        self.assert_vulnerable_dependency_logged(GUAVA, "33.0.0-jre", VULNERABILITY, Location(parent_pom, 6))

    def test_a_dependency_whose_managing_pom_no_longer_parses_is_warned_about(self):
        """Test that a child's dependency is checked when Maven left the parent managing its version unparsable."""
        parent_pom, child_pom = self.find_poms(
            _PARENT_MANAGING_GUAVA,
            _CHILD_LEAVING_GUAVAS_VERSION,
            effective_pom=_CHILDS_EFFECTIVE_POM,
        )
        self.let_the_versions_goals_rewrite(parent_pom, _PARENT_MANAGING_GUAVA, "<project><broken>")
        with stale_maven_central_release():
            _update_pom_xmls()
        self.assert_errors_logged(
            pom_changes_unknown(parent_pom, _unreadable_updated_pom_reason(ValueError("it is not valid XML")))
        )
        self.assert_stale_dependency_logged(GUAVA, "33.0.0-jre", Location(child_pom, 5))

    @kills.delete_statement(
        _ReactorModule._run_goals_writing_effective_pom, "_LOG.effective_pom_unreadable(self.pom_xml)"
    )
    def test_an_effective_pom_a_successful_run_left_unreadable_is_warned_about(self):
        """Test that a Maven run that succeeded without writing an effective pom is warned about."""
        pom = self.updated_pom(pom_declaring(guava_element("${guava.version}")), effective_pom="")
        log_method, fields = effective_pom_unused(_unreadable_effective_pom(pom))
        self.assert_logged(log_method, **fields)

    @kills.delete_statement(
        _ReactorModule._run_goals_writing_effective_pom, "_LOG.effective_pom_without_input_locations(self.pom_xml)"
    )
    @kills.force_true(has_input_locations, "bool(_effective_pom_name(effective_pom))")
    @kills.replace(_input_location, "return _InputLocation()", "return _InputLocation(line=5)")
    def test_effective_pom_without_input_locations_resolves_nothing_and_warns(self):
        """Test that an effective pom lacking input locations leaves each version to the pom, and is warned about."""
        # A project configuring the help plugin's `<verbose>` as false gets an effective pom without input locations.
        effective_pom = POM_DECLARING_GUAVA
        declared = pom_declaring(guava_element("${guava.version}"), dependency_element("junit", "junit", "4.13.2"))
        pom = self.find_pom(declared, effective_pom)
        with osv() as mock_post:
            _update_pom_xmls()
        log_method, fields = effective_pom_unused(_effective_pom_without_input_locations(pom))
        self.assert_logged(log_method, **fields)
        assert_osv_asked_about_maven(mock_post, ("junit:junit", "4.13.2"))

    @kills.append(
        _ReactorModule._run_goals_writing_effective_pom,
        "effective_pom = read_xml(output)",
        " if result.succeeded else None",
    )
    def test_a_run_failing_after_the_effective_pom_resolves_a_parents_version(self):
        """Test that the effective pom a failed run wrote before its failure gives a parent's version all the same."""
        self.find_pom(pom_declaring(guava_element("${guava.version}")), effective_pom_declaring(EFFECTIVE_GUAVA))
        output = "[ERROR] Failed to execute goal org.codehaus.mojo:versions-maven-plugin:2.22.0:use-latest-releases"
        self.mock_run.side_effect = maven_failed(output)
        with osv() as mock_post:
            _update_pom_xmls()
        self.assert_command_failed_logged(maven_command(), output)
        assert_osv_asked_about_maven(mock_post, (GUAVA, "33.0.0-jre"))

    @kills.force_none(_ReactorModule._run_goals_writing_effective_pom, 'read_xml(Path(written["path"]))')
    @kills.append(
        _ReactorModule._run_goals_writing_effective_pom,
        'read_xml(Path(written["path"]))',
        " if result.succeeded else None",
    )
    def test_an_effective_pom_written_elsewhere_is_read_where_maven_says(self):
        """Test that the effective pom is read at the path Maven prints, also where a later goal of the run failed."""
        # The project configures the help plugin's `<output>`, which wins over Update-time's, so its file stays empty.
        printed = "[INFO] Effective-POM written to: /project/target/effective-pom.xml\n"
        self.find_pom(pom_declaring(guava_element("${guava.version}")), effective_pom="")
        failed = "[ERROR] Failed to execute goal org.codehaus.mojo:versions-maven-plugin:2.22.0:use-latest-releases\n"
        self.mock_run.side_effect = [maven_failed(printed + failed)]
        written = effective_pom_declaring(EFFECTIVE_GUAVA).encode()
        read_bytes = patch.object(Path, "read_bytes", autospec=True, return_value=written)
        with read_bytes as mock_read_bytes, osv() as mock_post:
            _update_pom_xmls()
        self.assert_command_failed_logged(maven_command(), printed + failed)
        mock_read_bytes.assert_called_once_with(PROJECT_DIRECTORY / "target/effective-pom.xml")
        assert_osv_asked_about_maven(mock_post, (GUAVA, "33.0.0-jre"))
        self.assert_no_warnings_logged()

    @kills.replace(maven_central, "may_report_archival=every_project", "may_report_archival=lambda _artefact: False")
    @staleness_disabled()
    def test_staleness_disabled_still_warns_about_an_archived_dependency(self):
        """Test that an archived dependency is warned about when the staleness check is switched off.

        Maven Central answers here, so the archival comes from the source itself rather than from a stub.
        """
        pom = self.find_pom(POM_DECLARING_GUAVA)
        with self.maven_central_answering(POM_ON_GITHUB, archived=True):
            _update_pom_xmls()
        self.assert_archived_repository_logged(GUAVA, Location(pom, 6))


def _child_declaring_in_a_profile(dependency: str, managed: str = "") -> str:
    """Return the child declaring the dependency, and the managed ones, in a profile Maven does not activate.

    Without managed dependencies, guava starts on line 10, its `<artifactId>` on line 12.
    """
    return pom_declaring(coordinates=SCANNED_POM_COORDINATES, profiles=profiles_element(dependency, managed=managed))
