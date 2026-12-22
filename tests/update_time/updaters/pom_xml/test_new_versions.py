"""Unit tests for the new versions the pom.xml updater reports."""

from unittest.mock import Mock, patch

from mutation_time.mutation import kills

from update_time.domain.changelog import NO_CHANGES, Changes
from update_time.domain.dependency import PinnedDependency
from update_time.io.log import Logger
from update_time.package_managers.maven.versions_plugin import _unreportable_updates, report_new_versions
from update_time.primitives.location import Location
from update_time.sources import maven_central
from update_time.sources.maven_central import publication
from update_time.updaters.update_pom_xml import _update_pom_xml, _update_pom_xmls

from tests.update_time.domain_objects import days_ago
from tests.update_time.io.log_fields import published_version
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
    plugin_element,
    pom_declaring,
    properties_element,
)
from tests.update_time.sources.maven_central_answers import (
    maven_central_listing,
    maven_central_version_row,
    patch_maven_central,
)

from .pom_xml_test_cases import (
    POM_DECLARING_GUAVA,
    POM_ON_GITHUB,
    RULE_SET_FILE,
    PomXmlTestCase,
    guava_twice_by_property,
    maven_central_source,
    maven_command,
    maven_failed,
)


class NewVersionTest(PomXmlTestCase):
    """Unit tests for reporting each dependency and plugin that Maven moved to a new version."""

    def test_a_failed_maven_run_is_reported_with_its_output(self):
        """Test that a Maven run exiting non-zero is reported with what it wrote, and with nothing else."""
        # Maven stops before any goal runs, so the file for the effective pom stays empty.
        self.find_pom(POM_DECLARING_GUAVA, effective_pom="")
        # Maven writes its errors to stdout and leaves stderr empty, so the failure travels in the output.
        output = "[ERROR] Non-readable POM /project/pom.xml"
        self.mock_run.side_effect = maven_failed(output)
        _update_pom_xmls()
        self.assert_command_failed_logged(maven_command(rules=RULE_SET_FILE), output)
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    @kills.replace(
        _update_pom_xml, "report_new_versions(before, after, resolved)", "report_new_versions(before, after, after)"
    )
    def test_each_moved_dependency_is_reported_as_maven_names_it_with_changes(self):
        """Test that each dependency Maven rewrote is reported at its line, as Maven names it, with its changes."""
        # The parent declares spring's group, so the report takes spring's name from the effective pom.
        before = pom_declaring(
            guava_element("33.0.0-jre"), dependency_element("${spring.group}", "spring-core", "6.1.0")
        )
        after = before.replace("33.0.0-jre", "33.7.1-jre").replace("6.1.0", "7.1.0")
        effective_pom = effective_pom_declaring(
            EFFECTIVE_GUAVA, effective_dependency_element("org.springframework:spring-core", "6.1.0", line=10)
        )
        pom = self.find_rewritten_pom(before, after, effective_pom)

        def changes(pinned: PinnedDependency) -> Changes:
            return Changes(f"Changes in {pinned.name} {pinned.version}", markdown=False, url="")

        with maven_central_source(changes=changes):
            _update_pom_xmls()
        self.assert_new_version_logged_among_others(
            GUAVA, "33.7.1-jre", Location(pom, 6), changes="Changes in com.google.guava:guava 33.7.1-jre"
        )
        self.assert_new_version_logged_among_others(
            "org.springframework:spring-core",
            "7.1.0",
            Location(pom, 11),
            changes="Changes in org.springframework:spring-core 7.1.0",
        )
        self.assertEqual(len(self.new_version_records()), 2)

    def test_a_moved_dependency_is_dated_from_its_maven_central_listing(self):
        """Test that a moved dependency is dated from the listing Maven Central serves for it."""
        published = days_ago(30).replace(second=0, microsecond=0)
        listing = maven_central_listing(maven_central_version_row("33.7.1-jre", published))
        pom = self.find_rewritten_pom(POM_DECLARING_GUAVA, pom_declaring(guava_element("33.7.1-jre")))
        with maven_central_source(publication_date=publication), patch_maven_central(listing, POM_ON_GITHUB):
            _update_pom_xmls()
        self.assert_new_version_logged(GUAVA, published_version("33.7.1-jre", published), Location(pom, 6))

    def test_a_dependency_and_plugin_sharing_a_property_are_each_reported(self):
        """Test that a dependency and a plugin naming the same property are both reported, at that property's line."""
        provider = dependency_element("org.apache.maven.surefire", "surefire-junit-platform", "${surefire.version}")
        plugin = build_element(plugin_element("maven-surefire-plugin", "${surefire.version}", group=None))
        before = pom_declaring(provider, properties=properties_element({"surefire.version": "3.5.0"}), build=plugin)
        after = pom_declaring(provider, properties=properties_element({"surefire.version": "3.5.2"}), build=plugin)
        pom = self.find_rewritten_pom(before, after)
        _update_pom_xmls()
        self.assert_new_versions_logged(
            "3.5.2", Location(pom, 3), "org.apache.maven.surefire:surefire-junit-platform", SUREFIRE
        )

    def test_unserved_artefacts_naming_a_served_artefacts_property_are_not_reported(self):
        """Test that no new version is reported for an unserved artefact whose property a served artefact names."""
        client = dependency_element("org.glassfish.jersey.core", "jersey-client", "${jersey.version}")
        mistaken = [
            dependency_element("org.glassfish.jersey", artifact, "${jersey.version}")
            for artifact in ("jersey-client", "jersey-common")
        ]
        before = pom_declaring(client, *mistaken, properties=properties_element({"jersey.version": "3.1.11"}))
        after = pom_declaring(client, *mistaken, properties=properties_element({"jersey.version": "3.1.12"}))
        pom = self.find_rewritten_pom(before, after)
        mock_changes = Mock(return_value=NO_CHANGES)
        with (
            patch.object(maven_central, "serves", Mock(side_effect=_on_jersey_core)),
            maven_central_source(changes=mock_changes),
        ):
            _update_pom_xmls()
        self.assert_new_versions_logged("3.1.12", Location(pom, 3), "org.glassfish.jersey.core:jersey-client")
        mock_changes.assert_called_once_with(PinnedDependency("org.glassfish.jersey.core:jersey-client", "3.1.12"))
        unreported = [
            self._expected_call(
                Logger.new_version_not_reported,
                {
                    "dependency": artefact,
                    "location": Location(pom, 3),
                    "property": "jersey.version",
                    "version": "3.1.12",
                },
            )
            for artefact in ("org.glassfish.jersey:jersey-client", "org.glassfish.jersey:jersey-common")
        ]
        self.assertEqual(self.records_of(Logger.new_version_not_reported), unreported)

    def test_unserved_artefacts_whose_property_no_served_artefact_names_are_reported(self):
        """Test that unserved artefacts get a new version where every artefact naming their property is unserved."""
        lib = dependency_element("nl.example", "lib", "${internal.version}")
        tools = dependency_element("nl.example", "tools", "${internal.version}")
        before = pom_declaring(lib, tools, properties=properties_element({"internal.version": "1.0"}))
        after = pom_declaring(lib, tools, properties=properties_element({"internal.version": "1.1"}))
        pom = self.find_rewritten_pom(before, after)
        self.mock_serves.return_value = False
        _update_pom_xmls()
        self.assert_new_versions_logged("1.1", Location(pom, 3), "nl.example:lib", "nl.example:tools")
        self.assert_none_logged(Logger.new_version_not_reported, "unreported new version")

    @kills.delete(_unreportable_updates, "update.new.version_property in ")
    def test_unserved_artefacts_with_a_version_or_a_property_of_their_own_are_reported(self):
        """Test that unserved artefacts with a version or a property of their own are reported beside a served one."""
        client = dependency_element("org.glassfish.jersey.core", "jersey-client", "${jersey.version}")
        tools = dependency_element("nl.example", "tools", "${internal.version}")
        before = pom_declaring(
            client,
            dependency_element("nl.example", "lib", "1.0"),
            tools,
            properties=properties_element({"jersey.version": "3.1.11", "internal.version": "1.0"}),
        )
        pom = self.find_rewritten_pom(before, before.replace(">1.0<", ">1.1<").replace("3.1.11", "3.1.12"))
        with patch.object(maven_central, "serves", Mock(side_effect=_on_jersey_core)):
            _update_pom_xmls()
        self.assert_new_version_logged_among_others(
            "org.glassfish.jersey.core:jersey-client", "3.1.12", Location(pom, 3)
        )
        self.assert_new_version_logged_among_others("nl.example:lib", "1.1", Location(pom, 15))
        self.assert_new_version_logged_among_others("nl.example:tools", "1.1", Location(pom, 4))
        self.assert_none_logged(Logger.new_version_not_reported, "unreported new version")

    @kills.replace(
        report_new_versions,
        "in unique(zip(before, after, resolved, strict=True))",
        "in zip(before, after, resolved, strict=True)",
    )
    def test_a_new_version_two_declarations_share_is_reported_once(self):
        """Test that the new version of a property two declarations of one artefact name is reported once, at it."""
        before = guava_twice_by_property(properties_element({"guava.version": "33.0.0-jre"}))
        after = guava_twice_by_property(properties_element({"guava.version": "33.7.1-jre"}))
        pom = self.find_rewritten_pom(before, after)
        _update_pom_xmls()
        self.assert_new_version_logged(GUAVA, "33.7.1-jre", Location(pom, 3))

    def test_a_name_two_sections_declare_is_reported_per_declaration(self):
        """Test that a managed dependency Maven moved is reported, though another section declares the same name."""
        before = pom_declaring(
            guava_element("33.7.1-jre"), managed=dependency_management_element(guava_element("33.0.0-jre"))
        )
        pom = self.find_rewritten_pom(before, before.replace("33.0.0-jre", "33.7.1-jre"))
        _update_pom_xmls()
        self.assert_new_version_logged(GUAVA, "33.7.1-jre", Location(pom, 7))

    @kills.replace(
        _update_pom_xml,
        "report_new_versions(before, after, resolved)",
        "report_new_versions(before, resolved, resolved)",
    )
    def test_a_dependency_maven_left_alone_is_neither_reported_nor_asked_about(self):
        """Test that nothing in a pom Maven left alone is reported or asked about, what the parent versions included."""
        spring = dependency_element("org.springframework", "spring-core", "${spring.version}")
        unchanged = pom_declaring(guava_element("33.7.1-jre"), spring, dependency_element("junit", "junit", None))
        effective_guava = effective_dependency_element(GUAVA, "33.7.1-jre", line=5)
        effective_spring = effective_dependency_element("org.springframework:spring-core", "6.1.0", line=10)
        effective_junit = effective_dependency_element("junit:junit", "4.13.2", line=15, managed_at=(PARENT_POM_ID, 20))
        effective_pom = effective_pom_declaring(effective_guava, effective_spring, effective_junit)
        self.find_rewritten_pom(unchanged, unchanged, effective_pom)
        get_changes = Mock()
        with maven_central_source(changes=get_changes):
            _update_pom_xmls()
        self.assert_maven_ran(rules=RULE_SET_FILE)  # The pom was examined, so reporting nothing says something.
        self.assert_no_new_version_logged()
        get_changes.assert_not_called()


def _on_jersey_core(artefact: str) -> bool:
    """Stand in for Maven Central, serving the artefacts of Jersey's core group alone."""
    return artefact.startswith("org.glassfish.jersey.core:")
