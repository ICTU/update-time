"""Unit tests for the Maven runs of the pom.xml updater, and for the poms and reactors it cannot read."""

from typing import Final
from unittest.mock import Mock, patch

from mutation_time.mutation import kills

from update_time.domain.dependency import PinnedDependency
from update_time.io.log import (
    FileContent,
    Logger,
    NotRunCause,
    ReactorCause,
    _changed_declaration_count_reason,
    _reactor_clauses,
    _unreadable_updated_pom_reason,
)
from update_time.manifests.pom_xml import Pom
from update_time.package_managers.maven import reactor as reactor_module
from update_time.primitives.location import Location
from update_time.updaters.update_pom_xml import _update_pom_xml, _update_pom_xmls
lazy from update_time.primitives.command import Command

from tests.mock_calls import first_arguments
from tests.update_time.io.log_fields import not_run
from tests.update_time.io.log_messages import manager_not_on_path, pom_changes_unknown
from tests.update_time.manifests.manifest_contents import GUAVA, dependency_element, guava_element, pom_declaring
from tests.update_time.sources.osv_answers import osv

from .pom_xml_test_cases import (
    POM_DECLARING_GUAVA,
    PROJECT_DIRECTORY,
    RULE_SET_FILE,
    PomXmlTestCase,
    assert_osv_asked_about_maven,
    maven_command,
    maven_failed,
    maven_run,
    maven_succeeded,
    pom_marking_guava,
)

# What a Maven run writes where it cannot read a pom of its reactor.
_UNREADABLE_REACTOR_OUTPUT: Final[str] = "[ERROR] The build could not read 1 project -> [Help 1]"


class MavenRunTest(PomXmlTestCase):
    """Unit tests for running Maven over each pom of a reactor, and for the poms Maven cannot read."""

    def test_an_unparsable_pom_is_skipped(self):
        """Test that a pom whose XML does not parse is warned about, and leaves the next pom checked as usual."""
        poms = {"broken": "<project><broken>", "app": pom_declaring(guava_element("33.7.1-jre"))}
        broken, second = self.find_reactor(poms)
        _update_pom_xmls()
        self.assert_unreadable_file_logged(broken, FileContent.DEPENDENCIES, "it is not valid XML")
        self.assert_path_logged(second)
        # Maven ran for the pom that parsed, and not for the one that did not.
        self.assert_maven_runs(maven_command(rules=RULE_SET_FILE), directory=PROJECT_DIRECTORY / "app")

    def find_reactor(self, poms: dict[str, str]) -> list[Mock]:
        """Discover a mock pom.xml per directory below the project directory, holding the contents given for it."""
        found = self.find_poms(*poms.values())
        for pom, directory in zip(found, poms, strict=True):
            pom.parent = PROJECT_DIRECTORY / directory
        return found

    def test_an_unreadable_pom_is_warned_about_and_skipped(self):
        """Test that a pom the run cannot read is warned about as unreadable, and the next pom checked as usual."""
        poms = {
            "unreadable": pom_declaring(guava_element("33.7.1-jre")),
            "app": pom_declaring(guava_element("33.7.1-jre")),
        }
        unreadable, second = self.find_reactor(poms)
        unreadable.read_bytes.side_effect = denied = PermissionError(13, "Permission denied", "pom.xml")
        _update_pom_xmls()
        self.assert_unreadable_file_logged(unreadable, FileContent.DEPENDENCIES, denied)
        self.assert_path_logged(second)
        self.assert_maven_runs(maven_command(rules=RULE_SET_FILE), directory=PROJECT_DIRECTORY / "app")

    def test_a_pom_that_no_longer_parses_after_the_run_is_an_error(self):
        """Test that a pom Maven left unparsable is reported as a failed update, and then left alone."""
        pom = self.find_rewritten_pom(POM_DECLARING_GUAVA, "<project><broken>")
        with osv() as mock_post:
            _update_pom_xmls()
        self.assert_errors_logged(
            pom_changes_unknown(pom, _unreadable_updated_pom_reason(ValueError("it is not valid XML")))
        )
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()  # The pom was not skipped: Maven ran and rewrote it.
        mock_post.assert_not_called()  # There is no reading to check, so OSV is asked about nothing.

    @kills.replace(
        _update_pom_xml,
        "!= len(after)",
        "!= len(before)",
        raises="ValueError: zip() argument 2 is shorter than argument 1",
    )
    @kills.append(
        _update_pom_xml,
        "_LOG.declarations_changed(pom_xml, len(before), len(after))",
        "\n        warn_about_projects(before, maven_central.project, _LOG)",
    )
    def test_a_pom_holding_fewer_declarations_after_the_run_is_an_error(self):
        """Test that a pom Maven removed a declaration from is reported as an error, and left unchecked."""
        before = pom_declaring(
            guava_element("33.0.0-jre"), dependency_element("org.springframework", "spring-core", "6.1.0")
        )
        pom = self.find_rewritten_pom(before, pom_declaring(guava_element("33.7.1-jre")))
        _update_pom_xmls()
        self.assert_errors_logged(pom_changes_unknown(pom, _changed_declaration_count_reason(2, 1)))
        self.assert_no_new_version_logged()
        self.mock_project.assert_not_called()  # The pom is reported, not checked on a reading it cannot pair up.

    @kills.replace(reactor_module._maven, 'return f"./{_WRAPPER}"', "return _MVN")
    @kills.replace(reactor_module._maven, "(directory / _WRAPPER).exists()", "Path(_WRAPPER).exists()")
    @kills.replace(reactor_module.Reactor.update, "_maven(self._root)", "_maven(pom_xml.parent)")
    def test_the_maven_wrapper_runs_when_it_sits_in_the_reactor_root(self):
        """Test that the wrapper in the reactor root runs for each pom of the reactor, even without mvn on the path."""
        self.leave_off_the_path("mvn", "./mvnw")
        self.find_reactor({".": _aggregator("app"), "app": "<project/>"})
        with patch("pathlib.Path.exists", lambda self: self == PROJECT_DIRECTORY / "mvnw"):
            _update_pom_xmls()
        self.assert_maven_runs(maven_command("./mvnw"), maven_command("./mvnw", directory="app"))

    @kills.replace(Pom.modules, 'self.project.child("modules")', 'next(self.project.descendants("modules"), None)')
    def test_a_module_a_profile_lists_runs_maven_on_its_own(self):
        """Test that a module only a profile lists runs Maven from its own directory."""
        root = "<project><profiles><profile><modules><module>app</module></modules></profile></profiles></project>"
        self.find_reactor({".": root, "app": "<project/>"})
        _update_pom_xmls()
        self.assertEqual(self.mock_run.call_args_list[1], maven_run(maven_command(), PROJECT_DIRECTORY / "app"))

    def test_a_module_listed_by_another_path_runs_maven_from_the_reactor_root(self):
        """Test that a module listed by a path outside its aggregator, or by its pom, runs from the reactor root."""
        root = PROJECT_DIRECTORY / "root"
        # Each case lists a module by the path given, puts it in the directory given, and selects it by the path given.
        cases = {"a sibling": ("../sibling", "sibling", "../sibling"), "a pom file": ("app/pom.xml", "root/app", "app")}
        for case, (listed, directory, selected) in cases.items():
            with self.subTest(case=case):
                self.find_reactor({"root": _aggregator(listed), directory: "<project/>"})
                _update_pom_xmls()
                self.assert_maven_runs(*(maven_command(), maven_command(directory=selected)), directory=root)

    def test_a_pom_listing_itself_as_a_module_runs_maven_selecting_itself(self):
        """Test that a pom listing its own directory as a module runs Maven once, from its own directory."""
        self.updated_pom(_aggregator("."))
        self.assert_maven_ran()

    def test_each_pom_of_a_reactor_runs_maven_from_the_topmost_aggregator(self):
        """Test that each pom of a reactor runs Maven from the topmost aggregator's directory, selecting itself."""
        reactor = {".": _aggregator("config"), "config": _aggregator("spring"), "config/spring": "<project/>"}
        self.find_reactor(reactor)
        _update_pom_xmls()
        self.assert_maven_runs(*(maven_command(directory=directory) for directory in reactor))

    @kills.replace(reactor_module, r"\d+ projects?", "1 project")
    def test_an_unreadable_reactor_stops_maven_for_its_later_poms_alone(self):
        """Test that a run that cannot read its reactor stops Maven for the reactor's later poms, not another's."""
        poms = {".": _aggregator("app", "lib"), "app": "<project/>", "lib": "<project/>", "other": "<project/>"}
        _, *later_poms, _ = self.find_reactor(poms)
        output = "[ERROR] The build could not read 2 projects -> [Help 1]"
        self.mock_run.side_effect = [maven_failed(output), *[maven_succeeded()] * (len(poms) - 1)]
        _update_pom_xmls()
        self.assert_unreadable_reactor_logged(ReactorCause.AS_FOUND, 2, output=output)
        runs = [maven_run(maven_command()), maven_run(maven_command(), PROJECT_DIRECTORY / "other")]
        self.assertEqual(self.mock_run.call_args_list, runs)
        self.assert_maven_not_run_logged(*later_poms)

    def assert_unreadable_reactor_logged(
        self,
        cause: ReactorCause,
        poms: int,
        pom: Mock | None = None,
        directory: str = ".",
        output: str = _UNREADABLE_REACTOR_OUTPUT,
    ) -> None:
        """Assert that the run's errors were the failed run over the directory, then the error about the reactor."""
        failed = maven_command(directory=directory)
        self.assert_errors_logged(
            (Logger.command_failed, {"command": failed, "output": output}),
            (
                Logger.unreadable_reactor,
                {"location": Location(PROJECT_DIRECTORY), **_reactor_clauses(cause, poms, pom)},
            ),
        )

    def assert_maven_not_run_logged(self, *poms: Mock) -> None:
        """Assert that the poms, and no others, were logged as left without a Maven run, in this order."""
        not_run_fields = not_run("Maven", NotRunCause.REACTOR_UNREADABLE)
        expected = [
            self._expected_call(Logger.manager_not_run, {"location": Location(pom), **not_run_fields}) for pom in poms
        ]
        self.assertEqual(self.records_of(Logger.manager_not_run), expected)

    def test_an_unreadable_reactor_is_reported_as_broken_by_the_pom_update_time_updated(self):
        """Test that the error names the pom an earlier run changed, and the poms left where there are any."""
        cases = {"poms left": (("app", "lib"), 1), "the reactor's last pom": (("app",), 0)}
        for case, (later, poms_left) in cases.items():
            with self.subTest(case=case):
                bom = self.find_reactor_updated_by_bom(*later, failing="app")
                _update_pom_xmls()
                self.assert_unreadable_reactor_logged(ReactorCause.UPDATED_POM, poms_left, bom, "app")

    def find_reactor_updated_by_bom(self, *later: str, failing: str) -> Mock:
        """Discover a reactor whose run over `bom` moves guava, and whose run over `failing` cannot read it.

        The other runs change nothing. The poms in the `later` directories, `failing` among them, come after `bom`, in
        this order.
        """
        poms = {".": _aggregator("bom", *later), "bom": POM_DECLARING_GUAVA}
        _, bom, *_ = self.find_reactor(poms | dict.fromkeys(later, "<project/>"))
        _rewrite_on_its_own_run(self.mock_run, bom, pom_declaring(guava_element("33.7.1-jre")))
        runs_read = [maven_succeeded()] * (".", "bom", *later).index(failing)
        self.mock_run.side_effect = [*runs_read, maven_failed(_UNREADABLE_REACTOR_OUTPUT)]
        return bom

    @kills.replace(reactor_module.Reactor.update, "else None", "else self._changed_pom")
    @kills.force_true(reactor_module.Reactor._report_unreadable, "self._first_run")
    def test_a_reactor_read_after_the_update_is_reported_without_a_cause(self):
        """Test that the error leaves the update out where a later run read the reactor without changing a pom."""
        self.find_reactor_updated_by_bom("app", "lib", "web", failing="lib")
        _update_pom_xmls()
        self.assert_unreadable_reactor_logged(ReactorCause.READ_EARLIER, 1, directory="lib")

    def test_a_reactor_holding_a_pom_that_does_not_parse_runs_maven_over_none_of_its_poms(self):
        """Test that a pom that does not parse leaves every pom of its reactor without a Maven run, logging why once."""
        root, app, lib = self.find_reactor({".": _aggregator("app", "lib"), "app": "<project>", "lib": "<project/>"})
        _update_pom_xmls()
        self.assert_maven_runs()
        self.assert_error_logged(
            Logger.unreadable_reactor,
            location=Location(PROJECT_DIRECTORY),
            **_reactor_clauses(ReactorCause.UNPARSABLE_POM, 2, app),
        )
        self.assert_maven_not_run_logged(root, lib)

    @kills.replace(reactor_module._unreadable_cause, "ReactorCause.UNREADABLE_POM", "ReactorCause.UNPARSABLE_POM")
    def test_a_reactor_holding_a_pom_that_cannot_be_read_names_the_read_as_the_cause(self):
        """Test that a pom that cannot be read leaves its reactor without a Maven run, and is not said not to parse."""
        poms = {".": _aggregator("app", "lib"), "app": pom_declaring(), "lib": pom_declaring()}
        root, app, lib = self.find_reactor(poms)
        app.read_bytes.side_effect = denied = PermissionError(13, "Permission denied", "pom.xml")
        _update_pom_xmls()
        self.assert_maven_runs()
        self.assert_error_logged(
            Logger.unreadable_reactor,
            location=Location(PROJECT_DIRECTORY),
            **_reactor_clauses(ReactorCause.UNREADABLE_POM, 2, app),
        )
        self.assert_unreadable_file_logged(app, FileContent.DEPENDENCIES, denied)
        self.assert_maven_not_run_logged(root, lib)

    def test_a_missing_maven_is_reported_once_for_each_pom_that_parses(self):
        """Test that a missing mvn is reported once for each pom that parses, where another pom does not parse."""
        self.leave_off_the_path("mvn")
        root, _app, lib = self.find_reactor({".": _aggregator("app", "lib"), "app": "<project>", "lib": "<project/>"})
        _update_pom_xmls()
        self.assert_errors_logged(
            manager_not_on_path(root, "mvn"),
            manager_not_on_path(lib, "mvn"),
        )
        self.assert_maven_not_run_logged()

    @kills.replace(
        reactor_module.Reactor.update,
        "manager_not_on_path(pom_xml, _MVN)\n            return None",
        "manager_not_on_path(pom_xml, _MVN)\n            return _MavenRun(effective_pom=None)",
    )
    def test_a_pom_without_a_maven_to_run_is_not_checked(self):
        """Test that a pom without a wrapper or mvn on the path gets the error, and its dependency is not checked."""
        self.leave_off_the_path("mvn")
        pom = self.find_pom(pom_marking_guava("ignore[archived]"))
        with osv() as mock_post:
            _update_pom_xmls()
        mock_post.assert_not_called()
        self.mock_project.assert_not_called()
        self.assert_none_logged(Logger.recognised_marker, "recognised marker")
        self.assert_manager_not_on_path_logged(pom, "mvn")

    def test_a_single_pom_maven_cannot_read_gets_mavens_error_alone(self):
        """Test that a pom forming a reactor of its own, which Maven cannot read, gets Maven's error alone."""
        self.find_pom()
        self.mock_run.side_effect = maven_failed(_UNREADABLE_REACTOR_OUTPUT)
        _update_pom_xmls()
        self.assert_command_failed_logged(maven_command(), _UNREADABLE_REACTOR_OUTPUT)

    def test_a_pom_left_without_a_maven_run_is_still_checked(self):
        """Test that the dependencies of a pom Maven does not run over still reach Maven Central and OSV."""
        self.find_reactor({".": _aggregator("app"), "app": POM_DECLARING_GUAVA})
        self.mock_run.side_effect = maven_failed(_UNREADABLE_REACTOR_OUTPUT)
        with osv() as mock_post:
            _update_pom_xmls()
        self.assert_unreadable_reactor_logged(ReactorCause.AS_FOUND, 1)
        self.assert_maven_runs(maven_command())
        assert_osv_asked_about_maven(mock_post, (GUAVA, "33.0.0-jre"))
        self.assertEqual(first_arguments(self.mock_project), [PinnedDependency(GUAVA, "33.0.0-jre")])

    @kills.replace(reactor_module, r'"The build could not read \d+ projects?"', r'"\[ERROR\]"')
    def test_a_goal_failing_for_one_pom_still_runs_maven_over_the_next(self):
        """Test that Maven still runs over the next pom of the reactor after a run that failed a goal."""
        self.find_reactor({".": _aggregator("app"), "app": "<project/>"})
        output = "[ERROR] Failed to execute goal org.codehaus.mojo:versions-maven-plugin on project root"
        self.mock_run.side_effect = [maven_failed(output), maven_succeeded()]
        _update_pom_xmls()
        self.assert_command_failed_logged(maven_command(), output)
        self.assert_maven_runs(maven_command(), maven_command(directory="app"))
        self.assert_maven_not_run_logged()


def _aggregator(*paths: str) -> str:
    """Return a pom listing a module at each of the paths in its own `<modules>` element."""
    modules = "".join(f"<module>{path}</module>" for path in paths)
    return f"<project><modules>{modules}</modules></project>"


def _rewrite_on_its_own_run(mock_run: Mock, pom: Mock, after: str) -> None:
    """Have the pom read as it does until a Maven run selects its directory, and as `after` from then on."""
    before = pom.read_bytes.return_value
    directory = str(pom.parent.relative_to(PROJECT_DIRECTORY))

    def contents() -> bytes:
        """Return what the pom holds, which the run selecting its directory changes."""
        selected = any(_selected_directory(run.args[0]) == directory for run in mock_run.call_args_list)
        return after.encode() if selected else before

    pom.read_bytes = Mock(side_effect=contents)


def _selected_directory(command: Command) -> str:
    """Return the directory the Maven command selects in the reactor."""
    return command[command.index("--projects") + 1]
