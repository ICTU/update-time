"""The base test case, fixtures, and helpers the tests of the pom.xml updater share."""

import contextlib
import dataclasses
import re
from pathlib import Path
from subprocess import CalledProcessError  # nosec
from typing import Final, override
from unittest.mock import (
    Mock,
    _Call,  # simplint: ignore[private-import-path] # no public call type
    _patch,  # simplint: ignore[private-import-path] # no public patcher type
    call,
    patch,
)
lazy from collections.abc import Generator

from update_time.domain.changelog import NO_CHANGES
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.project import Project
from update_time.domain.release import Release
from update_time.package_managers.maven import reactor, versions_plugin
from update_time.primitives.command import Command
from update_time.sources import maven_central
from update_time.sources.maven_central import lacks_a_github_repository, project, serves
from update_time.updaters.update_pom_xml import _update_pom_xmls
lazy from update_time.domain.source import (
    Source,
    _ChangesGetter,  # simplint: ignore[private-import-path] # annotates with it
    _PublicationDateGetter,  # simplint: ignore[private-import-path] # annotates with it
)

from tests.file_mocks import mock_path
from tests.process_mocks import SUBPROCESS_RUN_OPTIONS
from tests.update_time.base_test_cases import ExecutablesOnPathTestCase
from tests.update_time.domain_objects import days_ago
from tests.update_time.fixtures import SCAN_ROOT, STALE_DATE
from tests.update_time.manifests.manifest_contents import (
    dependency_management_element,
    effective_pom_declaring,
    guava_element,
    marked_at_its_version,
    pom_declaring,
    properties_element,
)
from tests.update_time.sources.maven_central_answers import (
    GUAVA_SCM,
    maven_central_listing,
    maven_central_pom,
    maven_central_version_row,
    patch_maven_central,
)
from tests.update_time.sources.osv_answers import assert_osv_asked_about
from tests.update_time.updaters.scanning import ScanTestCase

# The tests discover each pom in this directory or in one below it. The scan runs in `SCAN_ROOT`, so a Maven run in
# the wrong directory shows.
PROJECT_DIRECTORY: Final[Path] = SCAN_ROOT / "project"

# The rule set file these tests hand Update-time, standing in for the temporary file a real run writes.
RULE_SET_FILE: Final[Path] = Path("/rules.xml")

# Maven writes the effective pom to this file in these tests. It stands in for the temporary file a real run names.
_EFFECTIVE_POM: Final[str] = "/effective-pom.xml"

# The listing the repository serves where a test lets it answer for itself: guava's version, dated yesterday.
_LISTING: Final[str] = maven_central_listing(maven_central_version_row("33.0.0-jre", days_ago(1)))

# The pom Maven Central serves beside guava's version where a test has it name a repository on GitHub.
POM_ON_GITHUB: Final[str] = maven_central_pom(GUAVA_SCM)


def _plugin_version(plugin: str) -> str:
    """Return the release of the plugin that the pom Update-time ships declares, read off that pom's own text."""
    pom = (Path(versions_plugin.__file__).parent / "pom.xml").read_text()
    declared = re.search(rf"<{plugin}\.plugin\.version>(?P<version>[^<]+)</{plugin}\.plugin\.version>", pom)
    return declared["version"] if declared else ""


def rule(group: str, artifact: str, current: str, *versions: str) -> str:
    """Return the rule Update-time writes for the artefact on the current version, naming the given versions."""
    return rule_ignoring(group, artifact, variant_element(current), *map(exact_version_element, versions))


def exact_version_element(version: str) -> str:
    """Return the `<ignoreVersion>` element matching the version exactly."""
    return f"<ignoreVersion>{version}</ignoreVersion>"


def variant_element(*currents: str) -> str:
    """Return the `<ignoreVersion>` element matching every version on another variant than the current versions."""
    return f'<ignoreVersion type="regex">{versions_plugin._other_variants(*currents)}</ignoreVersion>'


def rule_ignoring(group: str, artifact: str, *ignore_versions: str) -> str:
    """Return a rule for the artefact holding the given `<ignoreVersion>` elements."""
    ignored = "".join(f"        {ignore_version}\n" for ignore_version in ignore_versions)
    return (
        f'    <rule groupId="{group}" artifactId="{artifact}">\n'
        f"      <ignoreVersions>\n{ignored}      </ignoreVersions>\n"
        "    </rule>\n"
    )


def rule_set(*rules: str) -> str:
    """Return the rule set Update-time writes for Maven, holding the given rules."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ruleset xmlns="http://mojo.codehaus.org/versions-maven-plugin/rule/2.0.0">\n'
        f"  <rules>\n{''.join(rules)}  </rules>\n"
        "</ruleset>\n"
    )


# The rule set a run writes where the cooldown holds back guava 33.7.1-jre.
GUAVA_33_7_1_HELD_BACK: Final[str] = rule_set(rule("com.google.guava", "guava", "33.0.0-jre", "33.7.1-jre"))


# The goal writing the effective pom, and its options. Each goal names the plugin release the shipped pom declares.
EFFECTIVE_POM_GOAL: Final[str] = f"org.apache.maven.plugins:maven-help-plugin:{_plugin_version('help')}:effective-pom"
EFFECTIVE_POM_OPTIONS: Final[tuple[str, ...]] = ("-Dverbose", f"-Doutput={_EFFECTIVE_POM}")

# The versions plugin's two goals.
VERSIONS_GOALS: Final[tuple[str, ...]] = (
    f"org.codehaus.mojo:versions-maven-plugin:{_plugin_version('versions')}:use-latest-releases",
    f"org.codehaus.mojo:versions-maven-plugin:{_plugin_version('versions')}:update-properties",
)

# The tests hand every run this effective pom by default. It does not list a dependency, so it resolves nothing.
EMPTY_EFFECTIVE_POM: Final[str] = effective_pom_declaring()

# A pom declaring guava 33.0.0-jre, its `<version>` on line 6.
POM_DECLARING_GUAVA: Final[str] = pom_declaring(guava_element("33.0.0-jre"))


def marked_property(name: str, value: str, directives: str) -> str:
    """Return a `<properties>` element declaring the property, with a marker carrying the directives on its line."""
    return properties_element({name: value}).replace(f"</{name}>", f"</{name}>  <!-- update-time: {directives} -->")


def guava_twice_by_property(properties: str) -> str:
    """Return a pom declaring guava as managed and as a dependency, both at the version `${guava.version}` names."""
    guava = guava_element("${guava.version}")
    return pom_declaring(guava, properties=properties, managed=dependency_management_element(guava))


@contextlib.contextmanager
def stale_maven_central_release(version: str = "33.0.0-jre") -> Generator[None]:
    """Have Maven Central report the version as the stale newest release of every artefact."""
    with patch.object(maven_central, "project", Mock(return_value=Project(newest=Release(version, STALE_DATE)))):
        yield


def assert_osv_asked_about_maven(mock_post: Mock, *pins: tuple[str, str]) -> None:
    """Assert that OSV was asked once about the pins, each in the Maven ecosystem."""
    assert_osv_asked_about(mock_post, *pins, ecosystem="Maven")


def maven_failed(output: str) -> CalledProcessError:
    """Return the error a Maven run raises when it exits non-zero, having written its output to stdout."""
    return CalledProcessError(cmd="", returncode=1, output=output, stderr="")


def marked_at_its_element(element: str, directives: str) -> str:
    """Return the element with a marker carrying the directives at the end of its opening tag's line."""
    return element.replace(">\n", f">  <!-- update-time: {directives} -->\n", 1)


class PomXmlTestCase(ScanTestCase, ExecutablesOnPathTestCase):
    """Base for the tests that scan pom.xml files and run Maven over each of them."""

    @override
    def setUp(self) -> None:
        """Start each test with the scan, the commands, and Maven Central patched, and every path missing."""
        super().setUp()
        self.mock_project = self.enterContext(patch.object(maven_central, "project", Mock(return_value=Project())))
        self.mock_serves = self.enterContext(patch.object(maven_central, "serves", Mock(return_value=True)))
        self.mock_lacks_a_github_repository = self.enterContext(
            patch.object(maven_central, "lacks_a_github_repository", Mock(return_value=False))
        )
        self.mock_changes, self.mock_publication_date = Mock(return_value=NO_CHANGES), Mock(return_value=None)
        self.enterContext(maven_central_source(changes=self.mock_changes, publication_date=self.mock_publication_date))
        self.enterContext(patch.object(maven_central, "versions_held_back", Mock(return_value=())))
        self.enterContext(patch("pathlib.Path.exists", Mock(return_value=False)))
        self.mock_run = self.enterContext(patch("subprocess.run"))

    def updated_pom(self, contents: str = "<project/>", effective_pom: str = EMPTY_EFFECTIVE_POM) -> Mock:
        """Run the updater on a single mock pom.xml holding the contents, and return that pom."""
        pom = self.find_pom(contents, effective_pom)
        _update_pom_xmls()
        return pom

    def find_pom(self, contents: str = "<project/>", effective_pom: str = EMPTY_EFFECTIVE_POM) -> Mock:
        """Discover a single mock pom.xml holding the contents, with Maven stubbed to print nothing."""
        return self.find_poms(contents, effective_pom=effective_pom)[0]

    def find_poms(self, *contents: str, effective_pom: str = EMPTY_EFFECTIVE_POM) -> list[Mock]:
        """Discover a mock pom.xml per given contents, with Maven stubbed to print nothing and the past calls forgotten.

        The file Maven writes the effective pom to holds `effective_pom`. That file of a real run is gone by the time
        the run ends, so the file is stood in for here. The rule set file is stood in for too, and `rule_sets` collects
        the rule set each Maven run reads.
        """
        poms = [mock_path(text, parent=PROJECT_DIRECTORY, name="pom.xml") for text in contents]
        self.mock_glob.return_value = poms
        maven_central_mocks = (self.mock_project, self.mock_serves, self.mock_lacks_a_github_repository)
        for mock in (self.mock_run, *maven_central_mocks, self.mock_changes, self.mock_publication_date):
            mock.reset_mock()
        self.mock_run.return_value = maven_succeeded()
        written = mock_path(effective_pom, name=_EFFECTIVE_POM)
        self.rule_sets: list[str] = []

        @contextlib.contextmanager
        def effective_pom_file(_suffix: str) -> Generator[Mock]:
            yield written

        @contextlib.contextmanager
        def rule_set_file(_suffix: str, rule_set: str) -> Generator[Path]:
            self.rule_sets.append(rule_set)
            yield RULE_SET_FILE

        self.enterContext(patch.object(reactor, "temporary_file", effective_pom_file))
        self.enterContext(patch.object(versions_plugin, "temporary_file", rule_set_file))
        return poms

    def find_marked_pom(self, directives: str) -> Mock:
        """Discover a single mock pom.xml declaring guava, with a marker carrying the directives at its version."""
        return self.find_pom(pom_marking_guava(directives))

    @contextlib.contextmanager
    def maven_central_answering(self, pom: str, *, archived: bool = False) -> Generator[Mock]:
        """Let Maven Central answer for itself, serving guava's listing and the pom, and yield the mock Session.get."""
        with (
            patch.object(maven_central, "project", project),
            patch.object(maven_central, "serves", serves),
            patch.object(maven_central, "lacks_a_github_repository", lacks_a_github_repository),
            patch_maven_central(_LISTING, pom, archived=archived) as mock_get,
        ):
            yield mock_get

    def find_rewritten_pom(self, before: str, after: str, effective_pom: str = EMPTY_EFFECTIVE_POM) -> Mock:
        """Discover a single mock pom.xml that reads as `before` until the versions plugin's goals rewrite it."""
        pom = self.find_pom(before, effective_pom)
        self.let_the_versions_goals_rewrite(pom, before, after)
        return pom

    def let_the_versions_goals_rewrite(self, pom: Mock, before: str, after: str) -> None:
        """Have the pom read as `before` until the versions plugin's goals rewrite it to `after`."""
        pom.read_bytes = Mock(
            side_effect=lambda: after.encode() if _versions_goals_ran(self.mock_run) else before.encode()
        )

    def assert_maven_ran(self, executable: str = "mvn", rules: Path | None = None) -> None:
        """Assert that the Maven command ran once, with the given executable, in the project directory."""
        self.assert_maven_runs(maven_command(executable, rules))

    def assert_maven_runs(self, *commands: Command, directory: Path = PROJECT_DIRECTORY) -> None:
        """Assert that Maven ran the given commands, in this order, in the directory."""
        self.assertEqual(self.mock_run.call_args_list, [maven_run(command, directory) for command in commands])

    @contextlib.contextmanager
    def hold_back(self, versions: dict[str, tuple[str, ...]], cooldown_days: int = COOLDOWN.default) -> Generator[None]:
        """Hold the named versions back per artefact, where the cooldown is `cooldown_days`."""

        def versions_held_back(artefact: str, days: int) -> tuple[str, ...]:
            return versions.get(artefact, ()) if days == cooldown_days else ()

        with patch.object(maven_central, "versions_held_back", versions_held_back):
            yield

    @contextlib.contextmanager
    def asked_about(self) -> Generator[list[str]]:
        """Collect the artefacts the cooldown asks the repository about, and do not hold any version back."""
        asked: list[str] = []

        def versions_held_back(artefact: str, _days: int) -> tuple[str, ...]:
            asked.append(artefact)
            return ()

        with patch.object(maven_central, "versions_held_back", versions_held_back):
            yield asked


def maven_central_source(
    changes: _ChangesGetter | None = None, publication_date: _PublicationDateGetter | None = None
) -> _patch[Source]:
    """Return a patch of Maven Central's record, with the getters given in place of its own."""
    source = maven_central.SOURCE
    patched = dataclasses.replace(
        source, changes=changes or source.changes, publication_date=publication_date or source.publication_date
    )
    return patch.object(maven_central, "SOURCE", patched)


def maven_succeeded(output: str = "") -> Mock:
    """Return the result of a Maven run that exits zero, having written its output to stdout."""
    return Mock(stdout=output, stderr="")


def pom_marking_guava(directives: str) -> str:
    """Return a pom declaring guava 33.0.0-jre, with a marker carrying the directives at its version on line 6."""
    return pom_declaring(marked_at_its_version(guava_element("33.0.0-jre"), directives))


def _versions_goals_ran(mock_run: Mock) -> bool:
    """Return whether a Maven run so far ran the versions plugin's goals, which rewrite the pom."""
    return any(VERSIONS_GOALS[0] in run.args[0] for run in mock_run.call_args_list)


def maven_command(
    executable: str = "mvn", rules: Path | None = None, directory: str = ".", properties: str = ""
) -> Command:
    """Return the command Update-time runs over a pom whose coordinates resolve: the effective pom, then the updates."""
    return Command(
        executable,
        *maven_options(directory),
        *versions_options(rules, properties),
        *EFFECTIVE_POM_OPTIONS,
        EFFECTIVE_POM_GOAL,
        *VERSIONS_GOALS,
    )


def maven_options(directory: str = ".") -> tuple[str, ...]:
    """Return the options opening each Maven command, which name the pom's directory relative to the reactor root."""
    return ("--batch-mode", "--no-transfer-progress", "--projects", directory)


def versions_options(rules: Path | None, properties: str) -> tuple[str, ...]:
    """Return the options the versions plugin's goals take, naming the rule set file where a run holds versions back."""
    rules_option = (f"-Dmaven.version.rules={rules.as_uri()}",) if rules else ()
    pre_releases = f"-Dmaven.version.ignore={versions_plugin._PRE_RELEASES}"
    options = ("-DgenerateBackupPoms=false", "-DprocessPlugins=true", pre_releases)
    return (*options, f"-DincludeProperties={properties}", *rules_option)


def maven_run(command: Command, directory: Path = PROJECT_DIRECTORY) -> _Call:
    """Return the call that runs the Maven command in the directory."""
    return call(command, **SUBPROCESS_RUN_OPTIONS, cwd=directory)
