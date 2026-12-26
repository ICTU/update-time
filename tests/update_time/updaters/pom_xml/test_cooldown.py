"""Unit tests for the cooldown the pom.xml updater applies."""

from typing import Final

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency import PinnedDependency
from update_time.domain.reference import Reference
from update_time.manifests.pom_xml import versioned_declarations, with_resolved_coordinates
from update_time.package_managers.maven.reactor import _ReactorModule
from update_time.package_managers.maven.versions_plugin import _DeclaredArtefact, _Update
from update_time.primitives.command import Command
from update_time.updaters.update_pom_xml import _update_pom_xmls

from tests.environment import patch_environ
from tests.mock_calls import first_arguments
from tests.update_time.manifests.manifest_contents import (
    EFFECTIVE_GUAVA,
    GUAVA,
    PARENT_POM_ID,
    dependency_element,
    effective_dependency_element,
    effective_pom_declaring,
    guava_element,
    marked_at_its_version,
    pom_declaring,
)
from tests.update_time.sources.osv_answers import osv

from .pom_xml_test_cases import (
    EFFECTIVE_POM_GOAL,
    EFFECTIVE_POM_OPTIONS,
    EMPTY_EFFECTIVE_POM,
    GUAVA_33_7_1_HELD_BACK,
    POM_DECLARING_GUAVA,
    RULE_SET_FILE,
    VERSIONS_GOALS,
    PomXmlTestCase,
    assert_osv_asked_about_maven,
    marked_property,
    maven_failed,
    maven_options,
    rule,
    rule_set,
    versions_options,
)

# A dependency whose group names a property the parent declares, and the entry the effective pom lists for it where a
# pom declares that dependency alone.
_SPRING_LEAVING_ITS_GROUP: Final[str] = dependency_element("${spring.group}", "spring-core", "6.1.0")
_EFFECTIVE_SPRING: Final[str] = effective_dependency_element("org.springframework:spring-core", "6.1.0", line=5)


class CooldownTest(PomXmlTestCase):
    """Unit tests for the versions the cooldown holds back, and for the artefacts it asks Maven Central about."""

    @kills.delete(with_resolved_coordinates, " if is_resolved(declaration.dependency)")
    @kills.force_true(_Update.new_version, "self.effective.is_fully_resolved")
    @kills.replace(_ReactorModule.update, "if result.succeeded:", "if effective_pom is not None:")
    @kills.delete(versioned_declarations, " and is_resolved(declaration.dependency)")
    def test_coordinates_without_an_effective_pom_are_not_asked_about(self):
        """Test that every check passes over a dependency whose group the parent declares, without an effective pom."""
        # A pom can spell a dependency's group as a property its parent declares, which this pom does not hold. Maven
        # rewrote the pom, but Update-time cannot read the effective pom that would resolve the group.
        inherited = dependency_element("${spring.group}", "spring-core", "${spring.version}")
        before = pom_declaring(
            marked_at_its_version(guava_element("33.0.0-jre"), "set[cooldown=30]"),
            inherited,
            properties=marked_property("spring.version", "6.1.0", "set[cooldown=30]"),
        )
        after = before.replace("33.0.0-jre", "33.7.1-jre").replace("6.1.0", "7.1.0")
        self.find_rewritten_pom(before, after, effective_pom="")
        with self.asked_about() as asked, osv() as mock_post:
            _update_pom_xmls()
        # Guava reaches every check, so the dependency beside it reaching none says something about its coordinates.
        self.assertEqual(asked, [GUAVA])
        self.assertEqual(first_arguments(self.mock_serves), [GUAVA])
        assert_osv_asked_about_maven(mock_post, (GUAVA, "33.7.1-jre"))
        self.assertEqual(first_arguments(self.mock_project), [PinnedDependency(GUAVA, "33.7.1-jre")])
        self.assertEqual(first_arguments(self.mock_changes), [PinnedDependency(GUAVA, "33.7.1-jre")])
        self.assertEqual(first_arguments(self.mock_publication_date), [PinnedDependency(GUAVA, "33.7.1-jre")])

    def test_the_cooldown_skips_a_dependency_without_a_version(self):
        """Test that the repository is not asked which versions to hold back for a dependency Maven does not update."""
        # In the last case guava's group names a parent's property, so the rule set reads the effective pom, which gives
        # spring the version the parent manages.
        managed = effective_pom_declaring(
            EFFECTIVE_GUAVA,
            effective_dependency_element(
                "org.springframework:spring-core", "6.1.0", line=10, managed_at=(PARENT_POM_ID, 12)
            ),
        )
        cases = {
            "no version": (guava_element("33.0.0-jre"), None, EMPTY_EFFECTIVE_POM),
            "an empty version": (guava_element("33.0.0-jre"), "", EMPTY_EFFECTIVE_POM),
            "a version the parent manages": (
                dependency_element("${guava.group}", "guava", "33.0.0-jre"),
                None,
                managed,
            ),
        }
        for case, (guava, version, effective_pom) in cases.items():
            with self.subTest(case=case):
                unversioned = dependency_element("org.springframework", "spring-core", version)
                self.find_pom(pom_declaring(guava, unversioned), effective_pom)
                with self.asked_about() as asked:
                    _update_pom_xmls()
                # Guava is asked about, so the dependency beside it going unasked says something about its version.
                self.assertEqual(asked, [GUAVA])

    @patch_environ({COOLDOWN.name: "30"})
    def test_the_repository_is_asked_about_the_window_the_run_sets(self):
        """Test that the cooldown the repository is asked about is the one --cooldown sets, not the default one."""
        self.find_pom(POM_DECLARING_GUAVA)
        with self.hold_back({GUAVA: ("33.7.1-jre",)}, cooldown_days=30):
            _update_pom_xmls()
        self.assertEqual(self.rule_sets, [GUAVA_33_7_1_HELD_BACK])

    def test_a_marker_cooldown_holds_back_the_versions_inside_its_window(self):
        """Test that the rule names the versions inside the cooldown the marker sets, whatever cooldown the run sets."""
        for case, run_cooldown in {"no cooldown": "0", "a longer cooldown": "60"}.items():
            with self.subTest(case=case), patch_environ({COOLDOWN.name: run_cooldown}):
                self.find_marked_pom("set[cooldown=30]")
                with self.hold_back({GUAVA: ("33.7.1-jre",)}, cooldown_days=30):
                    _update_pom_xmls()
                self.assertEqual(self.rule_sets, [GUAVA_33_7_1_HELD_BACK])

    @kills.append(_ReactorModule.update, "self._run_goals(options", "[:-1]")
    @kills.replace(
        _ReactorModule.update,
        "self._run_goals(options, VERSIONS_GOALS)",
        "self._run_goals_writing_effective_pom(options, VERSIONS_GOALS)",
    )
    def test_coordinates_from_a_parent_get_a_rule_as_maven_resolves_them(self):
        """Test that the rule set names a dependency whose group the parent declares, as Maven resolves it."""
        self.find_pom(pom_declaring(_SPRING_LEAVING_ITS_GROUP), effective_pom_declaring(_EFFECTIVE_SPRING))
        with self.hold_back({"org.springframework:spring-core": ("7.1.0",)}):
            _update_pom_xmls()
        self.assertEqual(self.rule_sets, [rule_set(rule("org.springframework", "spring-core", "6.1.0", "7.1.0"))])
        versions_command = Command("mvn", *maven_options(), *versions_options(RULE_SET_FILE, ""), *VERSIONS_GOALS)
        self.assert_maven_runs(_effective_pom_command(), versions_command)

    @kills.force_true(_ReactorModule.update, "result.succeeded")
    def test_a_failed_effective_pom_run_is_reported_once_and_skips_the_updates(self):
        """Test that a failed run writing the effective pom is reported with its output, and the updates do not run."""
        # Maven stops before any goal runs, so the file for the effective pom stays empty.
        self.find_pom(pom_declaring(_SPRING_LEAVING_ITS_GROUP), effective_pom="")
        output = "[ERROR] Non-resolvable parent POM for org.example:child:1.0"
        self.mock_run.side_effect = maven_failed(output)
        _update_pom_xmls()
        self.assert_command_failed_logged(_effective_pom_command(), output)
        self.assert_maven_runs(_effective_pom_command())
        self.assert_no_warnings_logged()

    @kills.replace(_DeclaredArtefact._cooldown_versions, "self.cooldown_days <= 0", "self.cooldown_days < 0")
    @kills.replace(
        Reference.cooldown_days,
        "self.marker.cooldown.value_or(COOLDOWN.get())",
        "self.marker.cooldown.value or COOLDOWN.get()",
    )
    def test_the_cooldown_skips_the_repository_when_it_is_switched_off(self):
        """Test that a marker switching the cooldown off skips the repository while Maven still runs."""
        self.find_marked_pom("set[cooldown=0]")
        with self.asked_about() as asked:
            _update_pom_xmls()
        self.assertEqual(asked, [])
        # Asserting Maven ran, so the cooldown rather than a pom that was never read is what left the artefacts alone.
        # The staleness check asks the repository whatever the cooldown is, so this says nothing about that request.
        self.assert_maven_ran(rules=RULE_SET_FILE)


def _effective_pom_command() -> Command:
    """Return the command writing the effective pom of a pom leaving a group or an artifact to its parent."""
    return Command("mvn", *maven_options(), *EFFECTIVE_POM_OPTIONS, EFFECTIVE_POM_GOAL)
