"""Unit tests for the rules and the configuration of the versions plugin that the pom.xml updater runs."""

from typing import Final
from unittest.mock import ANY, Mock

from mutation_time.mutation import kills

from update_time.domain.bound import UpdateLevel
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import Cause, bound_decides_nothing
from update_time.io.log import (
    Logger,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _hold_back_cause,
)
from update_time.manifests.pom_xml import PomXml, _command_line_configuration, _first_input_location, _plugin_entry
from update_time.package_managers.maven import versions_plugin
from update_time.package_managers.maven.marker_policy import _marker_policy
from update_time.package_managers.maven.reactor import _ReactorModule
from update_time.package_managers.maven.version_range import _Boundary, _Interval, _kept
from update_time.package_managers.maven.versions_plugin import OverrideConsequence
from update_time.primitives.location import Location
from update_time.updaters.update_pom_xml import _update_pom_xmls

from tests.environment import patch_environ
from tests.update_time.manifests.manifest_contents import (
    EFFECTIVE_GUAVA,
    GUAVA,
    PARENT_POM_ID,
    SUREFIRE,
    build_element,
    dependency_element,
    dependency_management_element,
    effective_plugin_element,
    effective_pom_declaring,
    guava_element,
    located_setting,
    marked_at_its_version,
    plugin_element,
    pom_declaring,
    properties_element,
)
from tests.update_time.run_settings import max_update_level

from .pom_xml_test_cases import (
    GUAVA_33_7_1_HELD_BACK,
    POM_DECLARING_GUAVA,
    RULE_SET_FILE,
    PomXmlTestCase,
    exact_version_element,
    marked_property,
    maven_command,
    maven_succeeded,
    pom_marking_guava,
    rule,
    rule_ignoring,
    rule_set,
    variant_element,
)

# The `<ignoreVersion>` element matching every version.
_EVERY_VERSION: Final[str] = '<ignoreVersion type="regex">.*</ignoreVersion>'

# The rule set a run writes where a marker holds back every version of guava.
_GUAVA_HELD_BACK: Final[str] = rule_set(rule_ignoring("com.google.guava", "guava", _EVERY_VERSION))

# The rule set a run writes where nothing but guava's `-jre` variant holds a version back.
_GUAVA_ON_ITS_VARIANT: Final[str] = rule_set(rule("com.google.guava", "guava", "33.0.0-jre"))

# A plugin whose `<version>` element holds a version, with a marker holding its update back.
_SUREFIRE_MARKED: Final[str] = marked_at_its_version(plugin_element("maven-surefire-plugin", "3.5.0"), "ignore[update]")

# The versions plugin, whose settings these tests configure.
_VERSIONS: Final[str] = "org.codehaus.mojo:versions-maven-plugin"

# Where the parent sets the settings of the versions plugin in these tests.
_SET_BY_THE_PARENT: Final[tuple[str, int]] = (PARENT_POM_ID, 12)

# A setting of the versions plugin naming rules of the pom's own, which the parent sets.
_RULES_URI: Final[str] = located_setting("rulesUri", "file:///project/rules.xml", _SET_BY_THE_PARENT)


def _configuration_element(settings: str) -> str:
    """Return a `<configuration>` element holding the settings."""
    return f"        <configuration>\n{settings}        </configuration>\n"


def _versions_configured(settings: str) -> str:
    """Return the versions plugin as the effective pom lists it, with the settings of its `<configuration>`."""
    return effective_plugin_element(_VERSIONS, "2.23.0", line=11, elements=_configuration_element(settings))


# The versions plugin as the effective pom lists it, configured with rules of the pom's own.
_VERSIONS_NAMING_RULES: Final[str] = _versions_configured(_RULES_URI)


class VersionsPluginTest(PomXmlTestCase):
    """Unit tests for the versions the versions plugin holds back, and for a pom configuring the plugin itself."""

    def test_an_artefact_holding_nothing_back_gets_a_rule_keeping_it_on_its_variant(self):
        """Test that the rule set Maven reads keeps an artefact on its variant where nothing else is held back."""
        self.updated_pom(POM_DECLARING_GUAVA)
        self.assertEqual(self.rule_sets, [_GUAVA_ON_ITS_VARIANT])
        self.assert_maven_ran(rules=RULE_SET_FILE)

    @kills.delete(versions_plugin._DeclaredArtefact.rule, " if ignored else None")
    def test_a_pom_holding_nothing_back_gets_no_rule_set(self):
        """Test that a run over a pom where nothing holds a version back does not write a rule set or hand Maven one."""
        self.updated_pom(pom_declaring(guava_element("r09")))
        self.assertEqual(self.rule_sets, [])
        self.assert_maven_ran()

    def test_a_run_advances_the_properties_its_pom_declares_and_names_alone(self):
        """Test that the run lists each property the pom declares and its declarations name, once, and those alone."""
        pom = pom_declaring(
            guava_element("${guava.version}"),
            dependency_element("commons-io", "commons-io", "${commons-io.version}"),
            dependency_element("junit", "junit", "4.13.2"),
            properties=properties_element({"guava.version": "33.0.0-jre"}),
            managed=dependency_management_element(guava_element("${guava.version}")),
        )
        self.updated_pom(pom)
        self.assert_maven_runs(maven_command(rules=RULE_SET_FILE, properties="guava.version"))

    @kills.delete(_plugin_entry, ' if management is None else management.child("plugins")', case="a managed plugin")
    @kills.delete(versions_plugin, '"ruleSet": OverrideConsequence.RULES,', case="a rule set")
    @kills.delete(versions_plugin, '"ignoredVersions": OverrideConsequence.PRE_RELEASES,', case="ignored versions")
    @kills.delete(versions_plugin, '"includeProperties": OverrideConsequence.PROPERTIES,', case="included properties")
    @kills.delete(versions_plugin._overrides_the_option, ".lower()", case="backup poms")
    @kills.delete(versions_plugin, '"allowSnapshots": OverrideConsequence.SNAPSHOTS,', case="snapshots")
    @kills.delete(versions_plugin, '"processParent": OverrideConsequence.PARENT,', case="the parent")
    @kills.delete(versions_plugin, '"processPlugins": OverrideConsequence.PLUGINS,', case="plugins switched off")
    @kills.replace(
        _first_input_location, "return _first_input_location(element.children[0])", "return own", case="a rule set"
    )
    @kills.delete(
        _first_input_location,
        " or not element.children",
        raises="IndexError: tuple index out of range",
        case="a setting Maven does not locate",
    )
    @kills.delete(versions_plugin._overrides_the_option, "name in _OVERRIDING_WHEN_EMPTY or ", case="an empty rule set")
    def test_a_pom_overriding_an_option_the_versions_plugin_takes_is_reported(self):
        """Test that a versions plugin, managed or not, whose configuration overrides an option is reported."""
        # Maven locates the leaves of a rule set alone, so the rule set is located where its first leaf is.
        ignore_version = located_setting("ignoreVersion", "nothing", (PARENT_POM_ID, 14))
        rule_set = _versions_configured(f"          <ruleSet>\n  {ignore_version}          </ruleSet>\n")
        # Maven does not locate a setting in an effective pom it writes without verbose.
        unlocated = _versions_configured("          <rulesUri>file:///project/rules.xml</rulesUri>\n")
        rules = OverrideConsequence.RULES
        cases: dict[str, tuple[str, _Fields]] = {
            "a managed plugin": (build_element(managed=_VERSIONS_NAMING_RULES), _set_by_the_parent("rulesUri", rules)),
            "a rule set": (build_element(rule_set), _set_by_the_parent("ruleSet", rules, line=14)),
            "a setting Maven does not locate": (
                build_element(unlocated),
                {"setting": "rulesUri", "set_at": "", "consequence": rules},
            ),
            "ignored versions": (
                build_element(_versions_set_by_the_parent("ignoredVersions", "nothing")),
                _set_by_the_parent("ignoredVersions", OverrideConsequence.PRE_RELEASES),
            ),
            # Maven reads an empty rule set as a rule set without rules.
            "an empty rule set": (
                build_element(_versions_set_by_the_parent("ruleSet", "")),
                _set_by_the_parent("ruleSet", rules),
            ),
            "included properties": (
                build_element(_versions_set_by_the_parent("includeProperties", "spring.version")),
                _set_by_the_parent("includeProperties", OverrideConsequence.PROPERTIES),
            ),
            # Maven reads a switch as on whatever its case.
            "backup poms": (
                build_element(_versions_set_by_the_parent("generateBackupPoms", "True")),
                _set_by_the_parent("generateBackupPoms", OverrideConsequence.BACKUP_POMS),
            ),
            "snapshots": (
                build_element(_versions_set_by_the_parent("allowSnapshots", "true")),
                _set_by_the_parent("allowSnapshots", OverrideConsequence.SNAPSHOTS),
            ),
            "the parent": (
                build_element(_versions_set_by_the_parent("processParent", "true")),
                _set_by_the_parent("processParent", OverrideConsequence.PARENT),
            ),
            # Maven reads a switch as off whatever its value, unless that is `true`.
            "plugins switched off": (
                build_element(_versions_set_by_the_parent("processPlugins", "no")),
                _set_by_the_parent("processPlugins", OverrideConsequence.PLUGINS),
            ),
        }
        for case, (build, fields) in cases.items():
            with self.subTest(case=case):
                pom = self.updated_pom(POM_DECLARING_GUAVA, _effective_pom_building(build))
                self.assert_logged_among_others(Logger.option_overridden_by_the_pom, location=Location(pom), **fields)

    @kills.force_true(
        versions_plugin._overrides_the_option,
        "name in _OVERRIDING_WHEN_EMPTY or not setting.is_empty",
        case="an empty rules URI",
    )
    @kills.delete(versions_plugin._overrides_the_option, '"generateBackupPoms", ', case="backup poms switched off")
    @kills.delete(versions_plugin._overrides_the_option, '"allowSnapshots", ', case="snapshots switched off")
    @kills.delete(versions_plugin._overrides_the_option, ', "processParent"', case="the parent switched off")
    @kills.force_false(
        versions_plugin._overrides_the_option, 'name == "processPlugins" and switched_on', case="plugins switched on"
    )
    @kills.replace(
        versions_plugin._overrides_the_option,
        " and switched_on:\n        return False",
        ":\n        return not switched_on",
        case="an empty plugins switch",
    )
    @kills.delete(
        _command_line_configuration,
        'if _coordinate(execution, "id") == _COMMAND_LINE_EXECUTION',
        case="another execution",
    )
    @kills.replace(
        _command_line_configuration,
        '(plugin if command_line is None else command_line).child("configuration")',
        'plugin.child("configuration")',
        case="a setting the execution for the command line leaves out",
    )
    @kills.swap(
        _plugin_entry,
        'None if build is None else build.child("plugins")',
        ",\n        ",
        'None if management is None else management.child("plugins")',
        case="a managed setting the plugin's own entry leaves out",
    )
    def test_a_pom_configuring_the_versions_plugin_without_overriding_an_option_is_not_reported(self):
        """Test that a versions plugin configured without overriding an option leaves markers be."""
        recorder_setting = located_setting("changeRecorderFormat", "none", _SET_BY_THE_PARENT)
        recorder = _versions_configured(recorder_setting)
        for case, effective_pom in {
            # Maven ignores an empty element of a setting that holds a value.
            "an empty rules URI": _effective_pom_building(build_element(_versions_set_by_the_parent("rulesUri", ""))),
            # Maven configures the goals run from the command line with the `default-cli` execution alone.
            "another execution": _effective_pom_building(build_element(_versions_executed("nightly", _RULES_URI))),
            "backup poms switched off": _effective_pom_building(
                build_element(_versions_set_by_the_parent("generateBackupPoms", "false"))
            ),
            "snapshots switched off": _effective_pom_building(
                build_element(_versions_set_by_the_parent("allowSnapshots", "false"))
            ),
            "the parent switched off": _effective_pom_building(
                build_element(_versions_set_by_the_parent("processParent", "false"))
            ),
            "plugins switched on": _effective_pom_building(
                build_element(_versions_set_by_the_parent("processPlugins", "true"))
            ),
            "an empty plugins switch": _effective_pom_building(
                build_element(_versions_set_by_the_parent("processPlugins", ""))
            ),
            # Maven configures a plugin with its own entry where it has one, and with its managed entry otherwise.
            "a managed setting the plugin's own entry leaves out": _effective_pom_building(
                build_element(recorder, managed=_VERSIONS_NAMING_RULES)
            ),
            # Maven configures the goals run from the command line with the `default-cli` execution where there is one.
            "a setting the execution for the command line leaves out": _effective_pom_building(
                build_element(_versions_executed("default-cli", recorder_setting, plugin_settings=_RULES_URI))
            ),
        }.items():
            with self.subTest(case=case):
                pom = self.updated_pom(pom_marking_guava("ignore[update>=34]"), effective_pom)
                self.assert_none_logged(Logger.option_overridden_by_the_pom, "overridden option")
                self.assert_logged_among_others(
                    Logger._held_back,
                    dependency=GUAVA,
                    location=Location(pom, 6),
                    versions="the versions [34,)",
                    cause=" (update-time: ignore[update>=34])",
                )

    def test_a_version_without_a_number_puts_no_variant_in_its_rule(self):
        """Test that the rule for an artefact on a version without a number holds the cooldown's versions alone."""
        self.find_pom(pom_declaring(guava_element("r09")))
        with self.hold_back({GUAVA: ("33.7.1-jre",)}):
            _update_pom_xmls()
        held_back_rule = rule_ignoring("com.google.guava", "guava", exact_version_element("33.7.1-jre"))
        self.assertEqual(self.rule_sets, [rule_set(held_back_rule)])

    def test_each_artefact_gets_a_rule_naming_its_own_held_back_versions(self):
        """Test that the rule set Maven reads names each artefact's held-back versions under that artefact alone."""
        pom = pom_declaring(
            guava_element("33.0.0-jre"), dependency_element("org.springframework", "spring-core", "6.1.0")
        )
        self.find_pom(pom)
        with self.hold_back({GUAVA: ("33.7.0-jre", "33.7.1-jre"), "org.springframework:spring-core": ("7.1.0",)}):
            _update_pom_xmls()
        guava = rule("com.google.guava", "guava", "33.0.0-jre", "33.7.0-jre", "33.7.1-jre")
        spring = rule("org.springframework", "spring-core", "6.1.0", "7.1.0")
        self.assertEqual(self.rule_sets, [rule_set(guava, spring)])
        self.assert_maven_ran(rules=RULE_SET_FILE)

    def test_a_marker_holding_every_version_back_gets_a_rule_for_every_version(self):
        """Test that `ignore[update]`, or a bound naming a non-release, holds every version back."""
        for directives in (
            "ignore[update]",
            "ignore[update] allow[update<34]",
            "ignore[update<=34.1rc1]",
            "ignore[update===nightly]",
        ):
            with self.subTest(directives=directives):
                self.find_marked_pom(directives)
                with self.asked_about() as asked:
                    _update_pom_xmls()
                self.assertEqual(self.rule_sets, [_GUAVA_HELD_BACK])
                self.assertEqual(asked, [])  # The repository is not asked which versions to hold back.
                self.assert_maven_ran(rules=RULE_SET_FILE)

    def test_a_bound_holds_back_the_range_it_names(self):
        """Test that a bound holds back the range of versions each kind of clause drops, rather than every version."""
        for directive, maven_range in {
            "ignore[update<34]": "(,34)",
            "ignore[update<=34]": "(,34.0.0.0.1)",
            "ignore[update>34]": "[34.0.0.0.1,)",
            "ignore[update>=34]": "[34,)",
            "ignore[update==34.1]": "[34.1,34.1.0.0.0.1)",
            "ignore[update===34.1]": "[34.1]",
            "ignore[update!=34.1]": "(,34.1),[34.1.0.0.0.1,)",
            "ignore[update==34.*]": "[34,35)",
            "ignore[update!=34.*]": "(,34),[35,)",
            "ignore[update~=34.1]": "[34.1,35)",
        }.items():
            with self.subTest(directive=directive):
                self.updated_pom(pom_marking_guava(directive))
                self.assertEqual(self.rule_sets, [_guava_range_held_back(maven_range)])
                self.assert_maven_ran(rules=RULE_SET_FILE)

    @kills.force_false(
        _Interval.empty, "not (self.lower.included and self.upper.included)", case="ignore[update===34.1,!=34.1]"
    )
    @kills.replace(
        _Interval.__and__,
        "_tighter(self.upper, other.upper, after=False)",
        "_tighter(self.upper, other.upper, after=True)",
        case="ignore[update!=34.1,<35]",
    )
    @kills.replace(
        _kept,
        "kept = _intersection(kept, part_kept)",
        "kept = part_kept",
        case="set[max-update-level=minor] ignore[update>=33.2,<33.4]",
    )
    @kills.delete(_Boundary.lower_end, " if self.included else '('", case="allow[update===34.1]")
    def test_a_bound_holds_back_the_versions_all_its_clauses_match(self):
        """Test that a bound of several clauses holds back the versions every clause matches, and nothing where none.

        An `allow` bound holds back what its clause does not match, and a level beside a bound holds back what either
        drops.
        """
        for directive, rule_sets_written in {
            "ignore[update!=34.1,<35]": [_guava_range_held_back("(,34.1),[34.1.0.0.0.1,35)")],
            "ignore[update===34.1,!=34.1]": [_GUAVA_ON_ITS_VARIANT],
            "allow[update===34.1]": [_guava_range_held_back("(,34.1),(34.1,)")],
            "set[max-update-level=minor] ignore[update>=33.2,<33.4]": [
                _guava_range_held_back("(,33),[33.2,33.4),[34,)")
            ],
        }.items():
            with self.subTest(directive=directive):
                self.updated_pom(pom_marking_guava(directive))
                self.assertEqual(self.rule_sets, rule_sets_written)

    def test_a_level_holds_back_what_it_drops_from_a_property_or_every_version(self):
        """Test that a level holds back what it drops from its property's version on, or every version."""
        own_property = marked_property("guava.version", "32.1.0-jre", "set[max-update-level=patch]")
        cases = {
            "a property of its own": (
                pom_declaring(guava_element("${guava.version}"), properties=own_property),
                [_guava_range_held_back("(,32.1),[32.2,)")],
            ),
            "a version without numbers": (
                pom_declaring(marked_at_its_version(guava_element("RELEASE"), "set[max-update-level=minor]")),
                [_GUAVA_HELD_BACK],
            ),
            "a level keeping every version": (
                pom_marking_guava("set[max-update-level=major]"),
                [_GUAVA_ON_ITS_VARIANT],
            ),
        }
        for case, (pom, rule_sets_written) in cases.items():
            with self.subTest(case=case):
                self.updated_pom(pom)
                self.assertEqual(self.rule_sets, rule_sets_written)

    @kills.replace(_kept, "is None:\n                return None", "is None:\n                continue")
    def test_a_level_beside_a_bound_on_a_version_without_numbers_holds_back_every_version(self):
        """Test that a level beside a bound holds back every version of a declaration on `RELEASE`."""
        marker = "set[max-update-level=minor] allow[update<34]"
        self.updated_pom(pom_declaring(marked_at_its_version(guava_element("RELEASE"), marker)))
        self.assertEqual(self.rule_sets, [_GUAVA_HELD_BACK])

    @kills.delete(_hold_back_cause, "marker.max_update_level.value is None and ", case="a level of its own")
    @kills.delete_statement(
        _hold_back_cause, 'causes.append(f"--max-update-level {run_level}")', case="the run's level"
    )
    @kills.replace(_hold_back_cause, "'; '.join(causes)", "causes[0]", case="a bound under the run's level")
    def test_what_a_level_holds_back_is_reported_naming_the_level(self):
        """Test that the versions a level holds back are reported, naming the marker, the option, or both."""
        level = "set[max-update-level=minor]"
        for case, (contents, versions, cause) in {
            "a level of its own": (pom_marking_guava(level), "the versions (,33),[34,)", f"update-time: {level}"),
            "the run's level": (
                POM_DECLARING_GUAVA,
                "the versions (,33),[34,)",
                "--max-update-level minor",
            ),
            "a bound under the run's level": (
                pom_marking_guava("allow[update<33.5]"),
                ANY,
                "update-time: allow[update<33.5]; --max-update-level minor",
            ),
        }.items():
            with self.subTest(case), max_update_level(UpdateLevel.MINOR):
                pom = self.updated_pom(contents)
                fields = {"dependency": GUAVA, "location": Location(pom, 6), "versions": versions}
                self.assert_logged_among_others(Logger._held_back, **fields, cause=f" ({cause})")

    @kills.replace(
        MarkerPolicy._redundant_hold_back_directives,
        "(bound := marker.version_bound_directive)",
        "(bound := None)",
        case="a bound",
    )
    @kills.replace(
        MarkerPolicy._redundant_hold_back_directives,
        "(level := marker.max_update_level.directive)",
        "(level := None)",
        case="a level",
    )
    def test_a_bound_or_a_level_is_redundant_where_the_pom_names_rules_of_its_own(self):
        """Test that a bound or a level on a pom whose versions plugin names rules of its own holds nothing back."""
        reason = bound_decides_nothing(Cause.RULES_OF_THE_POM)
        for case, directive in {"a bound": "ignore[update>=34]", "a level": "set[max-update-level=minor]"}.items():
            with self.subTest(case):
                pom = self.find_pom_naming_rules_of_its_own(directive)
                _update_pom_xmls()
                self.assert_redundant_directive_logged(reason, GUAVA, Location(pom, 6), directive)
                self.assert_none_logged(Logger._held_back, "range held back")

    def find_pom_naming_rules_of_its_own(self, directives: str) -> Mock:
        """Discover a single mock pom.xml marking guava on line 6, whose versions plugin names rules of its own."""
        effective_pom = _effective_pom_building(build_element(_VERSIONS_NAMING_RULES))
        return self.find_pom(pom_marking_guava(directives), effective_pom)

    def test_a_cooldown_where_the_pom_names_rules_of_its_own_is_redundant_once(self):
        """Test that a cooldown on an artefact Maven Central does not serve, in a pom naming rules, warns once."""
        pom = self.find_pom_naming_rules_of_its_own("set[cooldown=30]")
        self.mock_serves.return_value = False
        _update_pom_xmls()
        self.assert_redundant_directive_logged(Cause.RULES_OF_THE_POM, GUAVA, Location(pom, 6), "set[cooldown=30]")

    @kills.replace(
        versions_plugin.OverridingSettings.switches_plugin_updates_off,
        "self._has_consequence(OverrideConsequence.PLUGINS)",
        "bool(self.settings)",
    )
    def test_a_marker_on_a_plugins_literal_version_is_redundant_where_the_pom_names_rules_of_its_own(self):
        """Test that such a marker is redundant because of the rules, not because plugin updates are switched off."""
        effective_pom = _effective_pom_building(build_element(_VERSIONS_NAMING_RULES))
        pom = self.updated_pom(pom_declaring(build=build_element(_SUREFIRE_MARKED)), effective_pom)
        self.assert_redundant_directive_logged(Cause.RULES_OF_THE_POM, SUREFIRE, Location(pom, 9), "ignore[update]")

    @kills.force_false(_marker_policy, "declaration.literal_plugin_version and overriding.switches_plugin_updates_off")
    @kills.delete(PomXml._declaration, " and is_resolved(version.text)")
    @kills.delete(PomXml._declaration, 'element.tag == "plugin" and ')
    def test_a_marker_on_a_plugins_literal_version_is_redundant_where_the_pom_switches_plugins_off(self):
        """Test that such a marker is redundant, unlike one on a dependency or on the property of another plugin."""
        declared = pom_declaring(
            marked_at_its_version(guava_element("33.0.0-jre"), "ignore[update]"),
            properties=marked_property("jar.version", "3.3.0", "ignore[update]"),
            build=build_element(_SUREFIRE_MARKED, plugin_element("maven-jar-plugin", "${jar.version}")),
        )
        switched_off = build_element(_versions_set_by_the_parent("processPlugins", "false"))
        pom = self.updated_pom(declared, _effective_pom_building(switched_off))
        reason = Cause.PLUGIN_UPDATES_SWITCHED_OFF
        self.assert_redundant_directive_logged(reason, SUREFIRE, Location(pom, 17), "ignore[update]")
        self.assert_ignored_logged(GUAVA, Location(pom, 9), "ignore[update]", among_others=True)
        jar = "org.apache.maven.plugins:maven-jar-plugin"
        self.assert_ignored_logged(jar, Location(pom, 3), "ignore[update]", among_others=True)
        self.assertEqual(len(self.records_of(Logger._held_back, versions="every version")), 2)

    def test_a_marker_on_a_version_maven_leaves_holds_back_nothing(self):
        """Test that a marker on a version a parent's property holds leaves the artefact to the cooldown."""
        parents = marked_at_its_version(guava_element("${parent.guava.version}"), "ignore[update]")
        self.find_pom(pom_declaring(guava_element("33.0.0-jre"), managed=dependency_management_element(parents)))
        with self.hold_back({GUAVA: ("33.7.1-jre",)}):
            _update_pom_xmls()
        self.assertEqual(self.rule_sets, [GUAVA_33_7_1_HELD_BACK])

    def test_a_marker_on_a_plugins_literal_version_holds_the_update_back(self):
        """Test that `ignore[update]` on a plugin's `<version>` element holds the update back and logs that it does."""
        pom = self.updated_pom(pom_declaring(build=build_element(_SUREFIRE_MARKED)))
        surefire_held_back = rule_ignoring("org.apache.maven.plugins", "maven-surefire-plugin", _EVERY_VERSION)
        self.assertEqual(self.rule_sets, [rule_set(surefire_held_back)])
        self.assert_ignored_logged(SUREFIRE, Location(pom, 9), "ignore[update]", among_others=True)
        self.assert_no_redundant_directive_logged()

    @kills.delete(_ReactorModule._run_goals, "report_skipped_releases(self.pom_xml, result.stdout)")
    def test_a_plugin_release_maven_skips_is_logged_with_mavens_reason(self):
        """Test that each plugin release Maven skips is logged, unlike the release it updates the plugin to."""
        requires = "it requires Maven 3.6.3, but the project requires Maven 3.2.5"
        pom = self.find_pom(pom_declaring(build=build_element(plugin_element("maven-surefire-plugin", "3.5.0"))))
        skipped = f"[INFO] Not updating {SUREFIRE}:maven-plugin:3.5.0 to"
        unreadable = "its POM cannot be read to check the Maven version it requires (repo.maven.apache.org: timed out)"
        self.mock_run.return_value = maven_succeeded(
            "[INFO] --- versions:2.26.0:use-latest-releases (default-cli) @ app ---\n"
            f"{skipped} 3.5.4: {requires}\n"
            f"{skipped} 3.5.3: {unreadable}\n"
            f"[INFO] Updated {SUREFIRE}:maven-plugin:3.5.0 to version 3.5.2 in org.example:app:1.0\n"
        )
        _update_pom_xmls()
        fields = {"dependency": SUREFIRE, "location": Location(pom)}
        log_method = Logger.plugin_release_skipped
        self.assert_logged_among_others(log_method, **fields, version="3.5.4", reason=requires)
        self.assert_logged_among_others(log_method, **fields, version="3.5.3", reason=unreadable)
        self.assertEqual(len(self.records_of(log_method)), 2)

    @kills.replace(
        versions_plugin._DeclaredArtefact.cooldown_days,
        "max(declaration.cooldown_days for declaration in self.declarations)",
        "self.declarations[-1].cooldown_days",
        case="the second declaration setting a shorter cooldown",
    )
    @kills.replace(
        versions_plugin._DeclaredArtefact.cooldown_days,
        "max(declaration.cooldown_days for declaration in self.declarations)",
        "self.declarations[0].cooldown_days",
        case="the first declaration setting a shorter cooldown",
    )
    @kills.append(
        versions_plugin._DeclaredArtefact.rule,
        "held_back for declaration in self.declarations",
        "[-1:]",
        case="each declaration setting a bound of its own",
    )
    @kills.append(
        versions_plugin._DeclaredArtefact.rule,
        "held_back for declaration in self.declarations",
        "[:1]",
        case="each declaration setting a bound of its own",
    )
    @kills.delete(versions_plugin._DeclaredArtefact.rule, "unique", case="both declarations setting one bound")
    @kills.replace(
        versions_plugin._DeclaredArtefact._variant_versions,
        "_other_variants(*(declaration.current_version for declaration in self.declarations))",
        "_other_variants(self.declarations[0].current_version)",
        case="the declarations on two variants",
    )
    def test_an_artefact_declared_twice_gets_one_rule_for_both_declarations(self):
        """Test that a twice-declared artefact's rule holds back what either marker does, and keeps either variant."""
        guava = guava_element("33.0.0-jre")
        shorter = marked_at_its_version(guava, "set[cooldown=0]")
        from_34 = marked_at_its_version(guava, "ignore[update>=34]")
        from_35 = marked_at_its_version(guava, "ignore[update>=35]")
        on_34 = marked_at_its_version(guava, "ignore[update==34.*]")
        # The pom declares the managed guava first, and the other guava after it.
        cases = {
            "the first declaration setting a shorter cooldown": (shorter, guava, [GUAVA_33_7_1_HELD_BACK]),
            "the second declaration setting a shorter cooldown": (guava, shorter, [GUAVA_33_7_1_HELD_BACK]),
            "each declaration setting a bound of its own": (
                from_35,
                on_34,
                [_guava_range_held_back("[35,)", "[34,35)", versions=("33.7.1-jre",))],
            ),
            "both declarations setting one bound": (
                from_34,
                from_34,
                [_guava_range_held_back("[34,)", versions=("33.7.1-jre",))],
            ),
            "the declarations on two variants": (
                guava,
                guava_element("33.0.0-android"),
                [
                    rule_set(
                        rule_ignoring(
                            "com.google.guava",
                            "guava",
                            variant_element("33.0.0-jre", "33.0.0-android"),
                            exact_version_element("33.7.1-jre"),
                        )
                    )
                ],
            ),
        }
        for case, (managed, declared, expected_rule_sets) in cases.items():
            with self.subTest(case=case):
                self.find_pom(pom_declaring(declared, managed=dependency_management_element(managed)))
                with self.hold_back({GUAVA: ("33.7.1-jre",)}):
                    _update_pom_xmls()
                self.assertEqual(self.rule_sets, expected_rule_sets)

    @patch_environ({COOLDOWN.name: "0"})
    def test_a_marker_holds_the_update_back_with_the_cooldown_switched_off(self):
        """Test that the rule set holds back every version of a marked artefact when the cooldown holds nothing back."""
        self.updated_pom(pom_marking_guava("ignore[update]"))
        self.assertEqual(self.rule_sets, [_GUAVA_HELD_BACK])
        self.assert_maven_ran(rules=RULE_SET_FILE)


def _set_by_the_parent(setting: str, consequence: OverrideConsequence, line: int = _SET_BY_THE_PARENT[1]) -> _Fields:
    """Return the fields reporting that the setting the parent sets, on the line, wins over Update-time."""
    return {"setting": setting, "set_at": f", set on line {line} of {PARENT_POM_ID},", "consequence": consequence}


def _versions_set_by_the_parent(setting: str, value: str) -> str:
    """Return the versions plugin as the effective pom lists it, configured with the setting the parent sets."""
    return _versions_configured(located_setting(setting, value, _SET_BY_THE_PARENT))


def _effective_pom_building(build: str) -> str:
    """Return the effective pom listing guava, with the `<build>` element."""
    return effective_pom_declaring(EFFECTIVE_GUAVA, build=build)


def _versions_executed(execution_id: str, settings: str, plugin_settings: str = "") -> str:
    """Return the versions plugin as the effective pom lists it, with the settings of an execution's configuration.

    The plugin settings, if any, configure the plugin beside the execution.
    """
    execution = f"          <execution>\n            <id>{execution_id}</id>\n{_configuration_element(settings)}"
    executions = f"        <executions>\n{execution}          </execution>\n        </executions>\n"
    configured = _configuration_element(plugin_settings) if plugin_settings else ""
    return effective_plugin_element(_VERSIONS, "2.23.0", line=11, elements=executions + configured)


def _guava_range_held_back(*maven_ranges: str, versions: tuple[str, ...] = ()) -> str:
    """Return the rule set a run writes for guava: its markers' ranges, its variant, then the cooldown's versions.

    Each guava the callers declare is on the `-jre` variant, so one variant element serves each current version.
    """
    ranges = (f'<ignoreVersion type="range">{maven_range}</ignoreVersion>' for maven_range in maven_ranges)
    variant = variant_element("33.0.0-jre")
    return rule_set(rule_ignoring("com.google.guava", "guava", *ranges, variant, *map(exact_version_element, versions)))
