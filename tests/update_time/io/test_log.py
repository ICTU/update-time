"""Logger unit tests."""

import inspect
import logging
import re
import signal
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final
from unittest import TestCase
from unittest.mock import ANY, Mock, patch
lazy from collections.abc import Callable

from mutation_time.mutation import kills
from rich.logging import RichHandler

from update_time.domain.archival import Archival, ArchivedSubject
from update_time.domain.bound import BoundRedundancy, Verb
from update_time.domain.changelog import NO_CHANGES, Changes
from update_time.domain.dependency import (
    DependencyVersion,
    FloatingPin,
    Unserved,
)
from update_time.domain.marker import Marker, Scope
from update_time.domain.marker_parser import parse_directives
from update_time.domain.redundancy import Cause, Consequence
from update_time.domain.reference import DriftedPin, DriftKind, Reference, RefKind
from update_time.domain.release import Release
from update_time.domain.source import NotLookedUp
from update_time.domain.yank import Yank
from update_time.io import log
from update_time.io.console import CHANGES, NOTE
from update_time.io.log import (
    _DRIFT_MOVES,
    FileContent,
    Logger,
    NotRunCause,
    ReactorCause,
    ToolTask,
    WriteFailureConsequence,
    _binary_lock_reason,
    _branch_drift_inquiry,
    _changed_declaration_count_reason,
    _compiled_source_reason,
    _cooldown_cause,
    _hold_back_cause,
    _locked_version,
    _LogMessage,
    _LogMethod,  # simplint: ignore[private-import-path] # annotates with it
    _manager_not_on_path_reason,
    _manager_too_old_reason,
    _missing_source_reason,
    _node_managers_reason,
    _not_run_reason,
    _python_managers_reason,
    _reactor_clauses,
    _ref_commit_inquiry,
    _release_commit_inquiry,
    _undated_drift_inquiry,
    _unreadable_effective_pom,
    _unreadable_updated_pom_reason,
    _unscanned_source_reason,
    _unsupported_manager_reason,
    get_logger,
    set_log_level,
)
from update_time.primitives.location import Location
from update_time.primitives.lookup import LookedUp
from update_time.primitives.timestamp import utc_date_and_time

from tests.environment import patch_environ
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.domain_objects import bound, reference, resolved_reference, vulnerability
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, DIGEST, DIGEST1, DIGEST2

from .log_fields import at, create_location, dependency, published_version
from .log_messages import adopted_drift_report, logged_extra, message_of


class GetLoggerTests(TestCase):
    """Unit tests for how get_logger and set_log_level configure the root logger."""

    def test_diagnostics_are_sent_to_stderr(self):
        """Test that the root logger sends all diagnostics to stderr, keeping stdout clean for --version/--help."""
        get_logger("stderr")  # Ensure the root logger has been configured.
        rich_handlers = [handler for handler in logging.getLogger().handlers if isinstance(handler, RichHandler)]
        self.assertTrue(rich_handlers)
        self.assertTrue(all(handler.console.stderr for handler in rich_handlers))

    @kills.delete_statement(set_log_level, "_configure_root_logger()")
    @patch_environ()
    @patch("update_time.io.log.configure_logging")
    def test_setting_the_log_level_configures_the_root_logger_at_it(self, mock_configure_logging: Mock):
        """Test that setting the log level configures the root logger at that level at once."""
        set_log_level("DEBUG")
        mock_configure_logging.assert_called_once_with(ANY, "DEBUG")


_TEST_EVERY_MESSAGE_NAMES_ITS_HOLES_PATTERN: Final[re.Pattern[str]] = re.compile(r"%(?!\()")


class LogMessageTests(TestCase):
    """Unit tests for the log message type and the messages declared with it."""

    MESSAGE = _LogMessage(level=logging.WARNING, format="Stale dependency %(dependency)s", name="stale-dependency")

    def test_a_message_renders_as_its_format_string(self):
        """Test that a message renders as its format string, so logging can interpolate the arguments into it."""
        self.assertEqual(str(self.MESSAGE), "Stale dependency %(dependency)s")

    def test_a_message_reprs_as_its_format_string_and_its_name(self):
        """Test that a message reprs as its format string and its name, so a failing assertion names the message."""
        self.assertEqual(repr(self.MESSAGE), "'Stale dependency %(dependency)s' (stale-dependency)")

    def test_no_message_contains_a_full_stop(self):
        """Test that no log message contains a full stop, keeping the style consistent (commas and semicolons).

        Each log method holds its message templates. Each string attribute of `Logger` is a fragment substituted
        into one, and so is each word a kind of drift fills in.
        """
        fragments = [
            value
            for name, value in inspect.getmembers_static(Logger)
            if isinstance(value, str) and not name.startswith("__")
        ]
        messages = [str(message) for message in Logger.messages()] + fragments
        # These enums carry message fragments of their own, so the fragments are read off the enums rather than off
        # the logger.
        enums = (
            Cause,
            Consequence,
            BoundRedundancy,
            FileContent,
            ToolTask,
            ReactorCause,
            NotRunCause,
            NotLookedUp,
            Unserved,
        )
        messages += [str(member) for enum in enums for member in enum]
        messages += [*(move.mover, move.moved, move.advice) for move in _DRIFT_MOVES.values()]
        # Guard against the introspection silently covering the fragments alone, as it did when the messages stopped
        # being plain strings:
        self.assertIn(str(message_of(Logger.reference_left_as_is)), messages)
        self.assertIn(str(Cause.NO_YANK_CONCEPT), messages)
        self.assertIn(_DRIFT_MOVES[DriftKind.TAG].advice, messages)
        for message in messages:
            with self.subTest(message=message):
                self.assertNotIn(".", message)

    def test_every_message_names_its_holes(self):
        """Test that every message interpolates by name, so its log method hands the logger named fields."""
        messages = Logger.messages()
        self.assertIn("reference-left-as-is", [message.name for message in messages])  # The methods' messages are read
        for message in messages:
            with self.subTest(message=message.name):
                self.assertEqual(_TEST_EVERY_MESSAGE_NAMES_ITS_HOLES_PATTERN.findall(message.format), [])

    def test_no_two_messages_share_a_name(self):
        """Test that no two log messages share a name."""
        names = Counter(message.name for message in Logger.messages())
        self.assertIn("cooldown-not-verified", names)  # The decorated methods' messages are read
        self.assertEqual([name for name, count in names.items() if count > 1], [])


class RenderTests(TestCase):
    """Unit tests for how the logger renders a dependency and a location for the highlighter to pick up."""

    def test_render_wraps_the_relative_path_and_line_in_the_delimiter(self):
        """Test that a location renders as the delimiter-wrapped relative path, with the line appended when present."""
        path = Path.cwd() / "docs" / "requirements.txt"
        self.assertEqual(Logger._render_field("location", Location(path, 42)), at("docs/requirements.txt:42"))
        self.assertEqual(Logger._render_field("location", Location(path)), at("docs/requirements.txt"))

    def test_several_locations_render_as_a_list(self):
        """Test that several locations render each wrapped, as a sentence lists them."""
        locations = (Location(Path.cwd() / "a.in"), Location(Path.cwd() / "b.in"))
        self.assertEqual(Logger._render_field("sources", locations), f"{at('a.in')} and {at('b.in')}")

    def test_an_empty_tuple_renders_as_it_is(self):
        """Test that an empty tuple is passed through as it is, since there is no location in it to list."""
        self.assertEqual(Logger._render_field("sources", ()), ())

    @patch("logging.Logger.log")
    def test_a_location_field_is_wrapped_and_a_plain_field_is_not(self, mock_log: Mock):
        """Test that a location passed as a named field is wrapped, while a plain field is passed through as it is."""
        message = _LogMessage(level=logging.INFO, format="Skipping %(location)s: %(reason)s", name="skipped")
        _new_logger()._emit(message, {"location": create_location("Dockerfile", 1), "reason": "it is compiled"}, {})
        mock_log.assert_called_once_with(
            message.level, message, {"location": at("Dockerfile:1"), "reason": "it is compiled"}, extra=ANY
        )

    @patch("logging.Logger.log")
    def test_the_dependency_field_is_wrapped_in_its_delimiter(self, mock_log: Mock):
        """Test that the field named `dependency` is wrapped, so no log method has to render one itself."""
        message = _LogMessage(
            level=logging.WARNING, format="Could not find where %(dependency)s is declared", name="not-found"
        )
        _new_logger()._emit(message, {"dependency": "actions/checkout"}, {})
        mock_log.assert_called_once_with(
            message.level, message, {"dependency": dependency("actions/checkout")}, extra=ANY
        )


def _new_logger() -> Logger:
    """Return a logger of its own, so what one test suppressed is not still suppressed for the next."""
    return Logger("test")


class LoggerTests(LoggingTestCase):
    """Unit tests for the logger class."""

    def test_a_changelog_is_shown_again_once_the_shown_changelogs_are_forgotten(self):
        """Test that forgetting the changelogs shown makes a logger show a changelog it has already shown."""
        pin = reference("dependency", create_location("pyproject.toml", 5))
        version = DependencyVersion("1.0", Changes("Changelog", markdown=False, url=""))
        available = f"New version available for {dependency('dependency')} in {at('pyproject.toml:5')}: 1.0"
        logger = get_logger("reset suppression")
        logger.new_version(pin, version)
        logger.new_version(pin, version)
        self.assert_last_message(Logger.new_version, logging.INFO, available)
        self.assert_note("Suppressing changelog already shown, see above")
        logger.forget_shown_changelogs()
        logger.new_version(pin, version)
        self.assert_last_message(Logger.new_version, logging.INFO, available)
        self.assert_changes("Changelog")

    def assert_last_message(self, log_method: _LogMethod[...], level: int, rendered: str) -> None:
        """Assert the most recent record is the log method's message at the level with exactly its fields."""
        logged_level, template, fields = self.mock_log.call_args.args
        self.assertEqual((logged_level, template), (level, message_of(log_method)))
        self.assertEqual(set(fields), template.holes)
        self.assertEqual(str(template) % fields, rendered)
        self._error_expected |= level == logging.ERROR

    def assert_note(self, note: str) -> None:
        """Assert the most recent record carries Update-time's own note about the changes beside its fields."""
        self.assertEqual(logged_extra(self.mock_log.call_args.kwargs), {NOTE: note})

    def assert_changes(self, changes: str) -> None:
        """Assert the most recent record carries a changelog's changes beside its fields."""
        self.assertEqual(logged_extra(self.mock_log.call_args.kwargs), {CHANGES: changes})

    def test_new_version_without_publication_date(self):
        """Test that the version is logged without a publication date when it is unknown."""
        location = create_location("a.txt", 3)
        _new_logger().new_version(
            reference("dependency", location), DependencyVersion("1.0", Changes("Changelog", markdown=False, url=""))
        )
        self.assert_message(
            Logger.new_version,
            logging.INFO,
            f"New version available for {dependency('dependency')} in {at('a.txt:3')}: 1.0",
        )
        self.assert_changes("Changelog")

    def assert_message(self, log_method: _LogMethod[...], level: int, rendered: str) -> None:
        """Assert the log method emitted its message once, at the level, reading as the given text."""
        self.mock_log.assert_called_once()
        self.assert_last_message(log_method, level, rendered)

    @kills.delete(Logger.option_overridden_by_the_pom, 'f", set on line {line} of {pom}," if pom else ', case="located")
    @kills.delete(Logger.option_overridden_by_the_pom, ' if pom else ""', case="not located")
    def test_a_setting_of_the_versions_plugin_names_where_the_pom_sets_it(self):
        """Test that a versions plugin setting that wins names the pom and line setting it, where Maven locates it."""
        pom = Path.cwd() / "pom.xml"
        for case, (set_in, line, set_at) in {
            "located": ("parent/pom.xml", 12, ", set on line 12 of parent/pom.xml,"),
            "not located": ("", 0, ""),
        }.items():
            with self.subTest(case=case):
                _new_logger().option_overridden_by_the_pom(
                    pom, "ignoredVersions", "the marker holds nothing back", set_in, line
                )
                self.assert_message(
                    Logger.option_overridden_by_the_pom,
                    logging.DEBUG,
                    f"The versions plugin's ignoredVersions{set_at} wins over Update-time for {at('pom.xml')}, "
                    "so the marker holds nothing back",
                )

    @kills.delete(_unreadable_updated_pom_reason, " ({error})", case="unreadable")
    @kills.replace(
        _changed_declaration_count_reason, "{before} dependencies", "{after} dependencies", case="declaration count"
    )
    def test_a_pom_whose_changes_are_unknown_is_reported_with_the_reason(self):
        """Test that a pom unreadable after the update, or whose declaration count changed, is one message."""
        pom, error = Path.cwd() / "pom.xml", PermissionError(13, "Permission denied")
        cases = {
            "unreadable": (
                lambda logger: logger.pom_unreadable_after_update(pom, error),
                f"Update-time cannot read it after the update ({error})",
            ),
            "declaration count": (
                lambda logger: logger.declarations_changed(pom, 12, 11),
                "it declared 12 dependencies and plugins before the update and 11 after it",
            ),
        }
        for case, (report, reason) in cases.items():
            with self.subTest(case):
                report(_new_logger())
                self.assert_message(
                    Logger._pom_changes_unknown,
                    logging.ERROR,
                    f"Could not tell what changed in {at('pom.xml')}: {reason}",
                )

    @kills.delete(_unreadable_effective_pom, "Could not read the effective pom of ", case="unreadable")
    @kills.replace(
        Logger.effective_pom_without_input_locations,
        "_effective_pom_without_input_locations(path)",
        "_unreadable_effective_pom(path)",
        case="without input locations",
    )
    def test_an_unused_effective_pom_is_warned_about_with_its_problem_and_likely_cause(self):
        """Test that an effective pom Update-time cannot use is warned about, naming its problem and likely cause."""
        pom = at("pom.xml")
        cases = {
            "unreadable": (
                Logger.effective_pom_unreadable,
                f"Could not read the effective pom of {pom}",
                "perhaps a --quiet in the project's Maven config hid where Maven wrote it",
            ),
            "without input locations": (
                Logger.effective_pom_without_input_locations,
                f"The effective pom of {pom} lacks the input locations Update-time reads",
                "the project's help plugin configuration sets verbose to false",
            ),
        }
        for case, (warn, problem, cause) in cases.items():
            with self.subTest(case):
                warn(_new_logger(), Path.cwd() / "pom.xml")
                self.assert_message(
                    Logger._effective_pom_unused,
                    logging.WARNING,
                    f"{problem}, so the cooldown and the checks passed over any group or artifact the pom leaves to "
                    "its parent, and the vulnerability check passed over any version the pom leaves to another pom "
                    f"or to Maven; {cause}",
                )

    def test_an_unwritten_source_of_a_compiled_file_leaves_the_header_cooldown(self):
        """Test that a source of a compiled file that cannot be written leaves the header's cooldown to later runs."""
        error = PermissionError(13, "Permission denied")
        _new_logger().file_not_written(Path.cwd() / "requirements.in", error, WriteFailureConsequence.COMPILED_COOLDOWN)
        self.assert_message(
            Logger.file_not_written,
            logging.ERROR,
            f"Could not write {at('requirements.in')} ({error}), so later runs leave the cooldown the compiled file's "
            "header records as it is",
        )

    def test_an_unwritten_file_locked_together_with_others_names_no_manager(self):
        """Test that a file locked together with others that cannot be written leaves those to its package manager."""
        error = PermissionError(13, "Permission denied")
        _new_logger().file_not_written(Path.cwd() / "pyproject.toml", error, WriteFailureConsequence.LOCKED_TOGETHER)
        self.assert_message(
            Logger.file_not_written,
            logging.ERROR,
            f"Could not write {at('pyproject.toml')} ({error}), so the dependencies its package manager locks together "
            "with it are not updated",
        )

    @kills.replace(_unscanned_source_reason, "its source {_delimited(source)}", "{_delimited(source)}", case="source")
    @kills.replace(
        Logger.source_workspace_root_outside_the_scan,
        "_unscanned_workspace_root_reason(source, root)",
        "_unscanned_source_reason(source)",
        case="workspace root",
    )
    @kills.force_empty_string(Logger.compiled_file_without_a_source, '"it does not name a source"', case="no source")
    def test_a_skipped_compiled_file_names_the_missing_source_or_what_the_scan_leaves_out(self):
        """Test that a compiled file without a source, or whose source or its root the scan leaves out, says why."""
        compiled, source = Path.cwd() / "requirements.txt", Path.cwd() / "pyproject.toml"
        root = Path.cwd().parent / "pyproject.toml"
        cases = {
            "no source": (
                lambda logger: logger.compiled_file_without_a_source(compiled),
                "it does not name a source",
            ),
            "source": (
                lambda logger: logger.source_outside_the_scan(compiled, source),
                f"the scan leaves out its source {at('pyproject.toml')}",
            ),
            "workspace root": (
                lambda logger: logger.source_workspace_root_outside_the_scan(compiled, source, root),
                (
                    f"the scan leaves out {at('../pyproject.toml')}, the root of the uv workspace of its source "
                    f"{at('pyproject.toml')}"
                ),
            ),
        }
        for case, (leave, reason) in cases.items():
            with self.subTest(case):
                leave(_new_logger())
                self.assert_message(
                    Logger._compiled_file_skipped, logging.DEBUG, f"Leaving {at('requirements.txt')} as it is: {reason}"
                )

    @kills.delete(_missing_source_reason, " does not exist", case="missing source")
    @kills.delete(
        _compiled_source_reason, " is itself compiled, which Update-time does not support", case="compiled source"
    )
    def test_a_compiled_file_with_an_unusable_source_names_the_source_and_what_is_wrong_with_it(self):
        """Test that a compiled file whose source is missing, or is itself compiled, is warned about as one message."""
        compiled, source = Path.cwd() / "requirements.txt", Path.cwd() / "requirements.in"
        cases = {
            "missing source": (
                lambda logger: logger.source_not_found(compiled, source),
                f"its source {at('requirements.in')} does not exist",
            ),
            "compiled source": (
                lambda logger: logger.compiled_source_unsupported(compiled, source),
                f"its source {at('requirements.in')} is itself compiled, which Update-time does not support",
            ),
        }
        for case, (warn, reason) in cases.items():
            with self.subTest(case):
                warn(_new_logger())
                self.assert_message(
                    Logger._compiled_source_unusable,
                    logging.WARNING,
                    f"Leaving {at('requirements.txt')} as it is: {reason}",
                )

    def test_pinned(self):
        """Test that pinning a previously unpinned reference to a digest is logged."""
        location = create_location("Dockerfile", 1)
        _new_logger().pinned(reference("dependency", location), DependencyVersion("1.0", sha=DIGEST))
        self.assert_message(
            Logger.pinned,
            logging.INFO,
            f"Pinned {dependency('dependency')} in {at('Dockerfile:1')} to 1.0@{DIGEST}",
        )

    @kills.delete(Logger.pinned, ' if version.sha else ""')
    def test_pinned_without_a_hash(self):
        """Test that pinning a reference to a version without a hash is logged without one."""
        _new_logger().pinned(reference("python", create_location("Dockerfile", 2)), DependencyVersion("3.14.7"))
        self.assert_message(
            Logger.pinned, logging.INFO, f"Pinned {dependency('python')} in {at('Dockerfile:2')} to 3.14.7"
        )

    def test_unpinned_floating_tag(self):
        """Test that a floating tag pinned to no version is reported with the reason it was left as it is."""
        location = create_location("docker-compose.yml", 7)
        cases = {"a floating tag": ("dev", "dev", ":dev"), "a tagless reference": ("", "latest", "")}
        for case, (tag, release, rendered_tag) in cases.items():
            with self.subTest(case):
                floating = reference("acme/api", location, tag)
                _new_logger().unpinned_floating_tag(floating, DependencyVersion(release), FloatingPin.NO_VERSION_TAG)
                self.assert_message(
                    Logger.reference_left_as_is,
                    logging.DEBUG,
                    f"Reference {dependency('acme/api')}{rendered_tag} in {at('docker-compose.yml:7')} was left as "
                    f"it is: {FloatingPin.NO_VERSION_TAG}",
                )

    @kills.replace(_release_commit_inquiry, 'pinned to it: {url}"', 'pinned to it"', case="release")
    @kills.replace(_ref_commit_inquiry, "of the {kind} {", "of the tag {", case="branch")
    @kills.replace(_ref_commit_inquiry, "of the {kind} {", "of the branch {", case="tag")
    @kills.force_empty_string(_branch_drift_inquiry, '"the pin was left unchanged"', case="branch drift")
    def test_a_commit_github_did_not_give_is_reported_with_what_it_leaves_undone(self):
        """Test that a commit GitHub did not give is reported with what was asked, why it failed, and what follows."""
        workflow = at(".github/workflows/ci.yml:17")
        checkout = dependency("actions/checkout")
        branch = reference("actions/checkout", create_location(".github/workflows/ci.yml", 17), "main")
        url = "https://github.com/actions/checkout/releases/tag/v4.3.0"
        cases = {
            "release": (
                lambda logger: logger.no_commit_sha("actions/checkout", "v4.3.0", "HTTP 403", url),
                (
                    f"Could not fetch the commit of the release {checkout}@v4.3.0 (HTTP 403), so a reference cannot "
                    f"be pinned to it: {url}"
                ),
            ),
            "branch": (
                lambda logger: logger.unpinned_ref(branch, "HTTP 404, Not Found", RefKind.BRANCH),
                (
                    f"Could not fetch the commit of the branch {checkout}@main in {workflow} (HTTP 404, Not Found), "
                    "so it was left as it is"
                ),
            ),
            "tag": (
                lambda logger: logger.unpinned_ref(branch, "HTTP 404, Not Found", RefKind.TAG),
                (
                    f"Could not fetch the commit of the tag {checkout}@main in {workflow} (HTTP 404, Not Found), so "
                    "it was left as it is"
                ),
            ),
            "branch drift": (
                lambda logger: logger.unchecked_branch_drift(branch, COMMIT_SHA2, "HTTP 403"),
                (
                    f"Could not compare the pinned commit of {checkout}@main in {workflow} with {COMMIT_SHA2}, the "
                    "branch's newest commit older than the cooldown (HTTP 403), so the pin was left unchanged"
                ),
            ),
        }
        for case, (report, message) in cases.items():
            with self.subTest(case):
                report(_new_logger())
                self.assert_message(Logger._commit_not_fetched, logging.ERROR, message)

    @kills.delete(_reactor_clauses, ", ReactorCause.UNPARSABLE_POM", case="unparsable pom")
    @kills.delete(_reactor_clauses, "ReactorCause.AS_FOUND, ", case="as found")
    @kills.delete(_reactor_clauses, ' if cause is ReactorCause.UPDATED_POM else ""', case="read earlier")
    @kills.replace(_reactor_clauses, "_delimited(pom)", "str(pom)", case="updated pom")
    @kills.delete(_reactor_clauses, ' if poms else ""', case="updated last pom")
    def test_unreadable_reactor(self):
        """Test that a reactor Maven cannot read names the cause, the poms Maven does not run over, and any fix."""
        reactor = f"Maven cannot read the reactor in {at('.')}"
        updated, unparsable = at("bom/pom.xml"), at("sub/pom.xml")
        not_run = "so Update-time does not run Maven over"
        fix = "revert that pom and hold the update that broke the reactor back with a marker, or fix what Maven reports"
        cases = {
            "read earlier": (ReactorCause.READ_EARLIER, 50, None, f"{reactor}, {not_run} the 50 poms left in it"),
            "as found": (
                ReactorCause.AS_FOUND,
                118,
                None,
                f"{reactor} as the scan found it, {not_run} its 118 other poms",
            ),
            "updated pom": (
                ReactorCause.UPDATED_POM,
                1,
                Path("bom/pom.xml"),
                f"{reactor} since Update-time updated {updated}, {not_run} the 1 pom left in it; {fix}",
            ),
            "updated last pom": (
                ReactorCause.UPDATED_POM,
                0,
                Path("bom/pom.xml"),
                f"{reactor} since Update-time updated {updated}; {fix}",
            ),
            "unparsable pom": (
                ReactorCause.UNPARSABLE_POM,
                118,
                Path("sub/pom.xml"),
                f"{reactor} since {unparsable} does not parse, {not_run} its 118 other poms",
            ),
        }
        for case, (cause, poms, pom, rendered) in cases.items():
            with self.subTest(case):
                _new_logger().unreadable_reactor(Path(), cause, poms, pom)
                self.assert_message(Logger.unreadable_reactor, logging.ERROR, rendered)

    @kills.replace(NotRunCause, "to install", "to resolve", case="nothing to install")
    @kills.replace(NotRunCause, "to resolve", "to install", case="nothing to resolve")
    @kills.delete(NotRunCause, ", and %(manager)s would write %(file)s", case="no lock file")
    @kills.delete(NotRunCause, ", and %(file)s does not exist", case="not a uv project")
    @kills.replace(_not_run_reason, '"[tool.uv.build-backend]"', '"[tool.uv]"', case="not a uv project")
    @kills.delete(NotRunCause, " of %(file)s", case="marked unmanaged")
    @kills.replace(_not_run_reason, "_delimited(file)", "str(file)", case="workspace root outside the scan")
    @kills.delete(NotRunCause, " %(file)s says why", case="left with the workspace root")
    @kills.delete(NotRunCause, " %(file)s updates it", case="updated by the workspace root")
    @kills.delete(NotRunCause, " this pom is part of", case="reactor unreadable")
    def test_manager_not_run(self):
        """Test that a package manager not run for a file names the file, the manager, and the cause."""
        package_json, pyproject_toml = Path("app/package.json"), Path("app/pyproject.toml")
        cases = {
            "nothing to install": (
                package_json,
                "npm",
                NotRunCause.NO_DEPENDENCIES_TO_INSTALL,
                None,
                "it does not declare dependencies for npm to install",
            ),
            "nothing to resolve": (
                pyproject_toml,
                "uv",
                NotRunCause.NO_DEPENDENCIES_TO_RESOLVE,
                None,
                "it does not declare dependencies for uv to resolve",
            ),
            "no lock file": (
                package_json,
                "npm",
                NotRunCause.NO_LOCK_FILE,
                Path("app/package-lock.json"),
                f"it does not have a lock file, and npm would write {at('app/package-lock.json')}",
            ),
            "not a uv project": (
                pyproject_toml,
                "uv",
                NotRunCause.NOT_A_UV_PROJECT,
                Path("app/uv.lock"),
                (
                    "it does not have a [tool.uv] table besides [tool.uv.build-backend], and "
                    f"{at('app/uv.lock')} does not exist"
                ),
            ),
            "marked unmanaged": (
                pyproject_toml,
                "uv",
                NotRunCause.MARKED_UNMANAGED,
                Path("pyproject.toml"),
                f"the [tool.uv] table of {at('pyproject.toml')} sets managed = false",
            ),
            "workspace root outside the scan": (
                pyproject_toml,
                "uv",
                NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN,
                Path("pyproject.toml"),
                f"its uv workspace root {at('pyproject.toml')} lies outside the scan root",
            ),
            "left with the workspace root": (
                package_json,
                "yarn",
                NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT,
                Path("package.json"),
                f"the warning about its workspace root {at('package.json')} says why",
            ),
            "updated by the workspace root": (
                package_json,
                "bun",
                NotRunCause.UPDATED_BY_THE_WORKSPACE_ROOT,
                Path("package.json"),
                f"the bun run for its workspace root {at('package.json')} updates it",
            ),
            "reactor unreadable": (
                Path("sub/pom.xml"),
                "Maven",
                NotRunCause.REACTOR_UNREADABLE,
                None,
                "Maven cannot read the reactor this pom is part of",
            ),
        }
        for case, (path, manager, cause, other, reason) in cases.items():
            with self.subTest(case):
                _new_logger().manager_not_run(path, manager, cause, other)
                self.assert_message(
                    Logger.manager_not_run, logging.DEBUG, f"Not running {manager} for {at(str(path))}: {reason}"
                )

    def test_tool_failed(self):
        """Test that a tool that failed to do its task names the task, the file, and the tool."""
        _new_logger().tool_failed(Path("requirements.txt"), ToolTask.RECOMPILE, "uv pip compile")
        self.assert_message(
            Logger.tool_failed, logging.ERROR, f"Could not recompile {at('requirements.txt')}: uv pip compile failed"
        )

    @kills.replace(Logger.comment_naming_no_ref, 'replace(reference, current_version="")', "reference")
    def test_comment_naming_no_ref(self):
        """Test that a commit SHA whose comment does not name a ref is reported with the comment and its location."""
        location = create_location(".github/workflows/ci.yml", 17)
        _new_logger().comment_naming_no_ref(reference("actions/checkout", location, "pinned"))
        self.assert_message(
            Logger.reference_left_as_is,
            logging.DEBUG,
            f"Reference {dependency('actions/checkout')} in {at('.github/workflows/ci.yml:17')} was left as it "
            "is: its comment pinned does not name a branch or tag of the repository",
        )

    def test_unpinned_floating_tag_reason_names_the_tag_looked_up(self):
        """Test that a reason about the tag names the tag looked up, which for a reference naming none is `latest`."""
        location = create_location(".circleci/config.yml", 1)
        cases = {
            FloatingPin.NOT_LISTED: "latest is not among the tags listed for the image",
            FloatingPin.NOT_AMONG_EXAMINED: "latest is not among the newest tags examined for the image",
            FloatingPin.NO_MANIFEST: (
                "the registry does not serve a manifest for latest, so what that tag serves is unknown"
            ),
        }
        for reason, explanation in cases.items():
            with self.subTest(reason.name):
                release = DependencyVersion("latest", floating=reason)
                _new_logger().unpinned_floating_tag(reference("default", location), release, reason)
                self.assert_message(
                    Logger.reference_left_as_is,
                    logging.DEBUG,
                    f"Reference {dependency('default')} in {at('.circleci/config.yml:1')} was left as it is: "
                    f"{explanation}",
                )

    @kills.replace(
        Logger,
        '"Reference %(dependency)s%(tag)s in %(location)s was left as it is: %(reason)s"',
        '"Reference %(dependency)s%(tag)s in %(location)s was left as it is"',
    )
    def test_reference_left_as_is(self):
        """Test that a reference left as it is is reported with the tag it names and the reason."""
        location = create_location("docker-compose.yml", 4)
        _new_logger().reference_left_as_is(reference("acme/api", location, "1.2.3"), NotLookedUp.BUILT_IMAGE)
        self.assert_message(
            Logger.reference_left_as_is,
            logging.DEBUG,
            f"Reference {dependency('acme/api')}:1.2.3 in {at('docker-compose.yml:4')} was left as it is: "
            "the Compose file builds this image",
        )

    @kills.replace(Logger.keeping_floating_pin, '("floating tag", ":")', '("floating tag", "@")', case="a floating tag")
    @kills.replace(
        Logger.keeping_floating_pin,
        "tag_of(reference.current_version, separator)",
        "separator + reference.current_version",
        case="a tagless reference",
    )
    @kills.replace(Logger.keeping_floating_pin, '(ref, "@")', '(ref, ":")', case="a branch")
    def test_keeping_a_floating_pin(self):
        """Test that keeping a floating pin is reported by its kind, with the name it has and what it resolves to."""
        location = create_location("ci.yml", 17)
        release = DependencyVersion("4.3.0", sha=COMMIT_SHA1)
        directive = "allow[floating-pin]"
        for case, (name, version, ref, pin, rendered_version) in {
            "a floating tag": ("python", "latest", None, "floating tag", ":latest"),
            "a tagless reference": ("python", "", None, "floating tag", ""),
            "a branch": ("actions/checkout", "main", RefKind.BRANCH, "branch", "@main"),
        }.items():
            with self.subTest(case):
                _new_logger().keeping_floating_pin(reference(name, location, version), release, directive, ref)
                self.assert_message(
                    Logger.keeping_floating_pin,
                    logging.DEBUG,
                    f"Keeping the {pin} {dependency(name)}{rendered_version} in {at('ci.yml:17')}: it resolves to "
                    f"4.3.0@{COMMIT_SHA1} (update-time: {directive})",
                )

    def test_drift(self):
        """Test that a hash pin whose target changed under it is warned about, naming the kind of drift."""
        checkout, ci = dependency("actions/checkout"), at(".github/workflows/ci.yml:17")
        cases = {
            "digest": (
                DriftKind.DIGEST,
                "3.14",
                (
                    f"Digest drift for {dependency('dependency')}:3.14 in {at('Dockerfile:2')}: pinned to "
                    f"{DIGEST1} but the registry now serves {DIGEST2}; the pin was left unchanged, verify the change "
                    "is expected before updating the pin"
                ),
            ),
            "tag": (
                DriftKind.TAG,
                "4.1.1",
                (
                    f"Tag drift for {checkout}@4.1.1 in {ci}: pinned to commit {COMMIT_SHA1} but the tag now "
                    f"points at {COMMIT_SHA2}; the pin was left unchanged, verify the tag was moved deliberately "
                    "before updating the pin"
                ),
            ),
            "branch": (
                DriftKind.BRANCH,
                "main",
                (
                    f"Branch drift for {checkout}@main in {ci}: pinned to commit {COMMIT_SHA1} but the branch has "
                    f"moved on to {COMMIT_SHA2}; the pin was left unchanged, verify the branch moved to a commit you "
                    "trust before updating the pin"
                ),
            ),
            "ref": (
                DriftKind.REF,
                "stable-2024",
                (
                    f"Ref drift for {checkout}@stable-2024 in {ci}: pinned to commit {COMMIT_SHA1} but the ref now "
                    f"points at {COMMIT_SHA2}; the pin was left unchanged, verify the ref moved to a commit you trust "
                    "before updating the pin"
                ),
            ),
            "digest of a tagless reference": (
                DriftKind.DIGEST,
                "",
                (
                    f"Digest drift for {dependency('dependency')} in {at('Dockerfile:2')}: pinned to {DIGEST1} but the "
                    f"registry now serves {DIGEST2}; the pin was left unchanged, verify the change is expected before "
                    "updating the pin"
                ),
            ),
        }
        for name, (kind, version, rendered) in cases.items():
            with self.subTest(name):
                _new_logger().drift(_drifted_pin(kind, version))
                self.assert_message(Logger.drift, logging.WARNING, rendered)

    @kills.replace(log, 'source="Docker Hub",', 'source="",', case="image tag")
    @kills.replace(log, 'source="GitHub",', 'source="",', case="tagged commit")
    @kills.force_true(_undated_drift_inquiry, "drifted.kind is DriftKind.DIGEST", case="moved branch")
    @kills.force_false(_undated_drift_inquiry, "drifted.kind is DriftKind.DIGEST", case="re-pushed digest")
    def test_an_unverified_cooldown_names_what_the_source_did_not_date_and_what_follows(self):
        """Test that an unverified cooldown names what the source did not date, and what Update-time does then."""
        python, checkout = dependency("python"), dependency("actions/checkout")
        workflow = create_location(".github/workflows/ci.yml", 17)
        moved_branch = DriftedPin(
            "actions/checkout", "main", workflow, COMMIT_SHA1, kind=DriftKind.BRANCH, new_sha=COMMIT_SHA2
        )
        pushed_digest = DriftedPin(
            "python", "3.14", create_location("Dockerfile", 1), DIGEST1, kind=DriftKind.DIGEST, new_sha=DIGEST2
        )
        cases = {
            "image tag": (
                lambda logger: logger.undated_push("python", "3.15.0", "3.14.6", "HTTP 429"),
                (
                    f"Could not determine from Docker Hub when {python}:3.15.0 was pushed (HTTP 429), so the cooldown "
                    f"can't be verified; {python} stays on 3.14.6 rather than trying the tags in between"
                ),
            ),
            "tagged commit": (
                lambda logger: logger.undated_commit("actions/checkout", "v4.4.0", "4.3.0", "HTTP 403"),
                (
                    f"Could not determine from GitHub when {checkout} v4.4.0 was committed (HTTP 403), so the cooldown "
                    f"can't be verified; {checkout} stays on 4.3.0 rather than trying the versions in between"
                ),
            ),
            "moved branch": (
                lambda logger: logger.undated_drift(moved_branch, "HTTP 403, API rate limit exceeded"),
                (
                    f"Could not determine from GitHub the date of commit {COMMIT_SHA2} that {checkout}@main in "
                    f"{at('.github/workflows/ci.yml:17')} now points at (HTTP 403, API rate limit exceeded), so the "
                    "cooldown can't be verified; not adopting the drift"
                ),
            ),
            "re-pushed digest": (
                lambda logger: logger.undated_drift(pushed_digest, "HTTP 429"),
                (
                    f"Could not determine from Docker Hub when {python}:3.14 in {at('Dockerfile:1')} was pushed "
                    "(HTTP 429), so the cooldown can't be verified; not adopting the drift"
                ),
            ),
        }
        for case, (report, message) in cases.items():
            with self.subTest(case):
                report(_new_logger())
                self.assert_message(Logger._cooldown_not_verified, logging.ERROR, message)

    @kills.replace(_locked_version, "if version:", "if True:", case="no locked version")
    @kills.replace(_locked_version, "if version:", "if False:", case="a locked version")
    def test_range_rewrite(self):
        """Test that a rewritten range names the version the lock file held, and says so where it held none."""
        pin = reference("minimatch", create_location("package.json", 3), "^3.1.2")
        rewrite = f"npm rewrote the range of {dependency('minimatch')} in {at('package.json:3')} from ^3.1.2 to ^3.1.5"
        cases = {
            "a locked version": ("3.1.5", "the version in the lock file is unchanged at 3.1.5"),
            "no locked version": ("", "the lock file did not record a version before"),
        }
        for case, (version, locked) in cases.items():
            with self.subTest(case=case):
                _new_logger().range_rewrite("npm", pin, "^3.1.5", version)
                self.assert_message(Logger.range_rewrite, logging.INFO, f"{rewrite}; {locked}")

    def test_adopted_drift(self):
        """Test that adopted drift is logged at info level, naming the kind of drift and the opt-in that caused it."""
        action, ci = dependency("actions/checkout"), at(".github/workflows/ci.yml:17")
        image, dockerfile = dependency("dependency"), at("Dockerfile:2")
        directive = "allow[hash-drift]"
        sha = f"re-pinned from {COMMIT_SHA1} to {COMMIT_SHA2} (update-time: {directive})"
        digest = f"re-pinned from {DIGEST1} to {DIGEST2} (update-time: {directive})"
        cases = {
            "digest": (DriftKind.DIGEST, "3.14", f"Adopted digest drift for {image}:3.14 in {dockerfile}: {digest}"),
            "tag": (DriftKind.TAG, "4.1.1", f"Adopted tag drift for {action}@4.1.1 in {ci}: {sha}"),
            "branch": (DriftKind.BRANCH, "main", f"Adopted branch drift for {action}@main in {ci}: {sha}"),
            "ref": (DriftKind.REF, "stable-2024", f"Adopted ref drift for {action}@stable-2024 in {ci}: {sha}"),
        }
        for name, (kind, version, rendered) in cases.items():
            with self.subTest(name):
                _new_logger().adopted_drift(drifted := _drifted_pin(kind, version), directive)
                log_method, _fields = adopted_drift_report(drifted, directive)
                self.assert_message(log_method, logging.INFO, rendered)

    def test_stale_dependency_warning(self):
        """Test that an old newest release is warned about at warning level, naming the release and the threshold."""
        newest = Release("5.0.0", datetime.now(UTC) - timedelta(days=512, hours=1))
        _new_logger().stale_dependency(reference("humanize", create_location("requirements.txt", 9)), newest, 90)
        self.assert_message(
            Logger.stale_dependency,
            logging.WARNING,
            f"Stale dependency {dependency('humanize')} in {at('requirements.txt:9')}: "
            "newest release 5.0.0 was published 512 days ago (> 90)",
        )

    @kills.replace(log, 'refusal="uv refuses to run for the project"', 'refusal=""', case="Python")
    @kills.replace(log, 'runtime="Node",', 'runtime="",', case="Node")
    def test_a_runtime_version_outside_its_range_is_warned_about(self):
        """Test that a runtime version outside the project's range is warned about with a label, as a dependency is."""
        entry = reference("python", create_location(".python-version", 1), "3.13.2")
        requires_python = reference("python", create_location("pyproject.toml", 2), ">=3.10,<3.12")
        nvmrc = reference("node", create_location(".nvmrc", 1), "26.7.0")
        node_engine = reference("node", create_location("package.json", 3), ">=20 <25")
        cases = {
            "Python": (
                lambda logger: logger.python_version_outside_requires_python(entry, requires_python),
                (
                    f"Python version {dependency('python')} in {at('.python-version:1')}: version 3.13.2 falls "
                    f"outside the requires-python >=3.10,<3.12 of {at('pyproject.toml:2')}, so uv refuses to run for "
                    "the project"
                ),
            ),
            "Node": (
                lambda logger: logger.node_version_outside_node_engine(nvmrc, node_engine),
                (
                    f"Node version {dependency('node')} in {at('.nvmrc:1')}: version 26.7.0 falls outside the Node "
                    f"engine >=20 <25 of {at('package.json:3')}, so npm warns about the engine, and refuses to "
                    "install under engine-strict"
                ),
            ),
        }
        for case, (warn, ending) in cases.items():
            with self.subTest(case):
                warn(_new_logger())
                self.assert_message(Logger._incompatible_runtime_version, logging.WARNING, f"Incompatible {ending}")

    @kills.replace(log, 'form="a version specifier"', 'form=""', case="requires-python")
    @kills.replace(log, 'form="a range npm can read"', 'form=""', case="Node engine")
    def test_an_unreadable_version_range_is_warned_about_as_ignored(self):
        """Test that a `requires-python` or a Node engine that cannot be read is ignored, saying what it is not."""
        requires_python = reference("python", create_location("pyproject.toml", 2), ">=3.10,<<3.12")
        node_engine = reference("node", create_location("package.json", 3), ">=20 <<25")
        cases = {
            "requires-python": (
                lambda logger: logger.invalid_requires_python(requires_python),
                f"the requires-python of {at('pyproject.toml:2')}: it is not a version specifier",
            ),
            "Node engine": (
                lambda logger: logger.invalid_node_engine(node_engine),
                f"the Node engine of {at('package.json:3')}: it is not a range npm can read",
            ),
        }
        for case, (warn, ending) in cases.items():
            with self.subTest(case):
                warn(_new_logger())
                self.assert_message(Logger._version_range_ignored, logging.WARNING, f"Ignoring {ending}")

    @kills.replace(Logger.malformed_cvss_vector, "_CVSS_VECTOR)", "_AFFECTED_VERSIONS)", case="CVSS vector")
    @kills.replace(
        Logger.unreadable_affected_versions, "_AFFECTED_VERSIONS)", "_CVSS_VECTOR)", case="affected versions"
    )
    def test_an_unreadable_part_of_an_advisory_is_warned_about_naming_the_part_and_what_follows(self):
        """Test that an unreadable CVSS vector and unreadable affected versions are warned about as one message."""
        cases = {
            "CVSS vector": (
                lambda logger: logger.malformed_cvss_vector("GHSA-1", ValueError("unknown metric 'XX'")),
                "the CVSS vector of advisory GHSA-1 (unknown metric 'XX'), so its risk level is unknown",
            ),
            "affected versions": (
                lambda logger: logger.unreadable_affected_versions("GHSA-1", ValueError("Invalid version: 'x'")),
                (
                    "the affected versions of advisory GHSA-1 (Invalid version: 'x'), so the vulnerability check "
                    "passes over that part of the advisory"
                ),
            ),
        }
        for case, (warn, ending) in cases.items():
            with self.subTest(case):
                warn(_new_logger())
                self.assert_message(Logger._advisory_unreadable, logging.WARNING, f"Could not read {ending}")

    def test_yanked_dependency_warning(self):
        """Test that the warning quotes the maintainer's reason, and says so where they gave none."""
        location = create_location("requirements.txt", 9)
        for case, (reason, clause) in {
            "no reason": ("", "version 4.15.0 was yanked (reason not specified)"),
            "a reason": ("broke Python 3.10 support", 'version 4.15.0 was yanked ("broke Python 3.10 support")'),
        }.items():
            with self.subTest(case=case):
                version = DependencyVersion("4.15.0", yank=Yank(yanked=True, reason=reason))
                _new_logger().yanked_dependency(resolved_reference("humanize", location, version))
                self.assert_message(
                    Logger.yanked_dependency,
                    logging.WARNING,
                    f"Yanked dependency {dependency('humanize')} in {at('requirements.txt:9')}: {clause}",
                )

    def test_archived_dependency_warning(self):
        """Test that the warning quotes the reason the source published, and ends where it published none."""
        location = create_location("requirements.txt", 9)
        for case, (reason, clause) in {
            "no reason": ("", "the project was archived"),
            "a reason": ("superseded by humanize2", 'the project was archived ("superseded by humanize2")'),
        }.items():
            with self.subTest(case=case):
                archival = Archival(archived=True, reason=reason)
                _new_logger().archived_dependency(reference("humanize", location), archival)
                self.assert_message(
                    Logger.archived_dependency,
                    logging.WARNING,
                    f"Archived dependency {dependency('humanize')} in {at('requirements.txt:9')}: {clause}",
                )

    def test_ignored_warning(self):
        """Test that a warning a marker silenced reads with the warning's name and the directive that silenced it."""
        for scope, directive, advisory, name in (
            (Scope.STALE, "set[stale-after=0]", "", "staleness"),
            (Scope.YANKED, "ignore[yanked]", "", "yank"),
            (Scope.ARCHIVED, "ignore[archived]", "", "archival"),
            (
                Scope.VULNERABLE,
                "set[vulnerability-level=none]",
                "GHSA-2gwj-7jmv-h26r",
                "GHSA-2gwj-7jmv-h26r vulnerability",
            ),
        ):
            with self.subTest(scope=scope):
                _new_logger().ignored_warning(
                    reference("humanize", create_location("requirements.txt", 9)), scope, directive, advisory=advisory
                )
                self.assert_message(
                    Logger.silenced_warning,
                    logging.DEBUG,
                    f"Ignoring the {name} warning for {dependency('humanize')} in {at('requirements.txt:9')} "
                    f"(update-time: {directive})",
                )

    def test_an_invalid_item_is_warned_about_naming_the_item(self):
        """Test that an item the marker language cannot read is warned about at warning level, naming it alone."""
        _new_logger().invalid_bracket_item(reference("python", create_location("Dockerfile", 2)), "@@@")
        self.assert_message(
            Logger.invalid_bracket_item,
            logging.WARNING,
            f"Invalid '@@@' in the update-time marker for {dependency('python')} in {at('Dockerfile:2')}",
        )

    def test_redundant_bound(self):
        """Test that a bound deciding nothing for a 3.12 pin is warned about, naming it and how it is redundant."""
        location = create_location("Dockerfile", 6)
        for verb, item, redundancy in (
            (Verb.ALLOW, "update>=0", BoundRedundancy.NO_EFFECT),
            (Verb.IGNORE, "update>=0", BoundRedundancy.BLOCKS_ALL),
        ):
            directive = f"{verb.value}[{item}]"
            with self.subTest(bound=directive):
                marker = Marker(version_bound=bound(verb, item))
                _new_logger().redundant_bound(Reference("python", "3.12", location, marker=marker), redundancy)
                self.assert_message(
                    Logger.redundant_directive,
                    logging.WARNING,
                    f"Redundant update-time directive {directive} for {dependency('python')} in {at('Dockerfile:6')}: "
                    f"this bound {redundancy} at version 3.12",
                )

    def test_recognised_marker(self):
        """Test that a reference's marker is logged at debug level verbatim, exactly as the user wrote it."""
        # The raw text combines scopes and bracket items, so echoing it verbatim shows the log takes the user's marker.
        raw = "ignore[update] set[stale-after=0] allow[update<3.13, hash-drift]"
        marker = parse_directives(raw)
        _new_logger().recognised_marker(Reference("python", "", create_location("Dockerfile", 6), marker=marker))
        self.assert_message(
            Logger.recognised_marker,
            logging.DEBUG,
            f"Recognised update-time marker {raw} for {dependency('python')} in {at('Dockerfile:6')}",
        )

    @kills.delete(_cooldown_cause, 'f" ({_marker(directive)})" if directive else ', case="marker's cooldown")
    @kills.delete(_cooldown_cause, ' if directive else ""', case="run's cooldown")
    @kills.force_false(_hold_back_cause, "marker.ignores(Scope.UPDATE)", case="ignore[update]")
    @kills.replace(Logger.holding_back_range, 'f"the versions {maven_range}"', "maven_range", case="Maven range")
    @kills.replace(Logger.held_back_by_requires_python, "_REQUIRES_PYTHON", "_NODE_ENGINE", case="requires-python")
    @kills.force_empty_string(Logger.held_back_by_node_engine, '"the versions"', case="Node engine")
    def test_held_back_versions_are_logged_with_what_holds_them_back(self):
        """Test that held-back versions are logged with what holds them back: the cooldown, a marker, or a range."""
        fresh = Release("3.15.0", datetime(2026, 10, 8, 13, 1, tzinfo=UTC))
        python = reference("python", create_location("Dockerfile", 2))
        ignoring_marker = parse_directives("ignore[update] set[stale-after=0] allow[update<3.13, hash-drift]")
        guava_marker = parse_directives("ignore[update>=34]")
        guava = Reference("com.google.guava:guava", "33.0.0-jre", create_location("pom.xml", 12), marker=guava_marker)
        entry = reference("python", create_location(".python-version", 1), "3.10")
        requires_python = reference("python", create_location("pyproject.toml", 2), ">=3.10,<3.12")
        nvmrc = reference("node", create_location(".nvmrc", 1), "24.22.1")
        node_engine = reference("node", create_location("package.json", 3), ">=20 <25")
        line_start = f"Holding back version 3.15.0 of {dependency('python')} in {at('Dockerfile:2')}: published"
        cases = {
            "run's cooldown": (
                lambda logger: logger.held_back_by_cooldown(python, fresh, 7, ""),
                f"{line_start} 2026-10-08 13:01 UTC, within the cooldown of 7 days until 2026-10-15 13:01 UTC",
            ),
            "marker's cooldown": (
                lambda logger: logger.held_back_by_cooldown(python, fresh, 30, "set[cooldown=30]"),
                (
                    f"{line_start} 2026-10-08 13:01 UTC, within the cooldown of 30 days until 2026-11-07 13:01 UTC "
                    "(update-time: set[cooldown=30])"
                ),
            ),
            "ignore[update]": (
                lambda logger: logger.ignored(
                    Reference("python", "", create_location("Dockerfile", 6), marker=ignoring_marker)
                ),
                (
                    f"Holding back every version of {dependency('python')} in {at('Dockerfile:6')} "
                    "(update-time: ignore[update])"
                ),
            ),
            "Maven range": (
                lambda logger: logger.holding_back_range(guava, "[34,)"),
                (
                    f"Holding back the versions [34,) of {dependency('com.google.guava:guava')} in "
                    f"{at('pom.xml:12')} (update-time: ignore[update>=34])"
                ),
            ),
            "requires-python": (
                lambda logger: logger.held_back_by_requires_python(entry, requires_python),
                (
                    f"Holding back the versions of {dependency('python')} in {at('.python-version:1')} that the "
                    f"requires-python >=3.10,<3.12 of {at('pyproject.toml:2')} excludes"
                ),
            ),
            "Node engine": (
                lambda logger: logger.held_back_by_node_engine(nvmrc, node_engine),
                (
                    f"Holding back the versions of {dependency('node')} in {at('.nvmrc:1')} that the Node engine "
                    f">=20 <25 of {at('package.json:3')} excludes"
                ),
            ),
        }
        for case, (hold_back, message) in cases.items():
            with self.subTest(case):
                hold_back(_new_logger())
                self.assert_message(Logger._held_back, logging.DEBUG, message)

    def test_redundant_ignore(self):
        """Test that an `ignore` silencing nothing reads with what it judged: the version, or the archived subject."""
        cases = {
            "yanked": (Scope.YANKED, "ignore[yanked]", "4.15.0", "version 4.15.0 was not yanked"),
            "vulnerable": (
                Scope.VULNERABLE,
                "ignore[vulnerable=CVE-2022-28346]",
                "4.15.0",
                "version 4.15.0 has no such vulnerability",
            ),
            "archived project": (
                Scope.ARCHIVED,
                "ignore[archived]",
                ArchivedSubject.PROJECT,
                "the project is not archived",
            ),
            "archived repository": (
                Scope.ARCHIVED,
                "ignore[archived]",
                ArchivedSubject.REPOSITORY,
                "the repository is not archived",
            ),
        }
        for case, (scope, directive, judged, finding) in cases.items():
            with self.subTest(case):
                location = create_location("requirements.txt", 9)
                _new_logger().redundant_ignore(reference("humanize", location), scope, directive, judged)
                self.assert_message(
                    Logger.redundant_directive,
                    logging.WARNING,
                    f"Redundant update-time directive {directive} for {dependency('humanize')} in "
                    f"{at('requirements.txt:9')}: {finding}",
                )

    @kills.replace(Logger.globally_ignored_vulnerability, "{','.join(sorted(passed))}", "{vulnerability.advisory}")
    def test_globally_ignored_vulnerability(self):
        """Test that the run-wide option's line reads with the advisory, and quotes the identifiers it was passed."""
        pin = reference("django", create_location("requirements.txt", 9), "3.2.0")
        reported = vulnerability("GHSA-2gwj-7jmv-h26r", "SQL Injection in Django", "critical")
        _new_logger().globally_ignored_vulnerability(pin, reported, frozenset({"CVE-2022-28346", "CVE-2021-31542"}))
        self.assert_message(
            Logger.silenced_warning,
            logging.DEBUG,
            f"Ignoring the GHSA-2gwj-7jmv-h26r vulnerability warning for {dependency('django')} "
            f"in {at('requirements.txt:9')} (--ignore-vulnerability CVE-2021-31542,CVE-2022-28346)",
        )

    @kills.replace(_binary_lock_reason, "_delimited(lock)", "lock", case="binary bun lock")
    @kills.replace(_node_managers_reason, "_delimited", "str", case="several node package managers")
    @kills.replace(_python_managers_reason, "_delimited", "str", case="several python package managers")
    @kills.delete(_unsupported_manager_reason, "only ", case="unsupported package manager")
    def test_manager_cannot_run(self):
        """Test that a package manager Update-time cannot run is warned about, naming the manager and the reason."""
        package_json, pyproject_toml, here = Path.cwd() / "package.json", Path.cwd() / "pyproject.toml", Path.cwd()
        node, python = at("package.json"), at("pyproject.toml")
        cases: dict[str, tuple[Callable[[Logger], None], str]] = {
            "binary bun lock": (
                lambda log: log.binary_lock(package_json, here / "bun.lockb", here / "bun.lock"),
                (
                    f"Not running bun for {node}: it locks its dependencies in the binary {at('bun.lockb')}, which "
                    f"Update-time cannot read; run bun install --save-text-lockfile to convert it to {at('bun.lock')}"
                ),
            ),
            "several node package managers": (
                lambda log: log.files_of_more_than_one_manager(package_json, [here / "pnpm.yaml", here / "bun.lockb"]),
                (
                    f"Not running a package manager for {node}: {at('pnpm.yaml')} and {at('bun.lockb')} name different "
                    "ones; set the packageManager field to the one to run"
                ),
            ),
            "several python package managers": (
                lambda log: log.signals_of_more_than_one_manager(
                    pyproject_toml, [here / "uv.lock", here / "pdm.lock"], []
                ),
                (
                    f"Not running a package manager for {python}: {at('uv.lock')} and {at('pdm.lock')} name different "
                    "package managers; remove the lock file or the table of the one the project no longer uses"
                ),
            ),
            "unsupported package manager": (
                lambda log: log.unsupported_package_manager(pyproject_toml, "poetry", "uv"),
                f"Not running poetry for {python}: Update-time supports only uv",
            ),
        }
        for case, (log_message, rendered) in cases.items():
            with self.subTest(case):
                log_message(_new_logger())
                self.assert_message(Logger.manager_cannot_run, logging.WARNING, rendered)

    @kills.replace(_python_managers_reason, '[f"[tool.{table}]" for table in tables]', "list(tables)")
    def test_manager_cannot_run_names_the_tables_of_the_managers(self):
        """Test that the tables naming different package managers are named as the pyproject.toml writes them."""
        _new_logger().signals_of_more_than_one_manager(Path.cwd() / "pyproject.toml", [], ["poetry", "pdm"])
        self.assert_message(
            Logger.manager_cannot_run,
            logging.WARNING,
            f"Not running a package manager for {at('pyproject.toml')}: [tool.poetry] and [tool.pdm] name different "
            "package managers; remove the lock file or the table of the one the project no longer uses",
        )

    @kills.replace(_manager_too_old_reason, 'f"{minimum} or later"', 'f"{version} or later"', case="too old")
    @kills.delete(_manager_not_on_path_reason, " is not on the path", case="not on the path")
    def test_an_unavailable_manager_is_an_error_naming_why(self):
        """Test that a package manager not on the path, or older than its minimum, is one error saying which."""
        package_json = Path.cwd() / "package.json"
        cases = {
            "too old": (
                lambda logger: logger.manager_too_old(
                    package_json, "yarn", Path.cwd() / "web", "1.22.22", minimum="4.10"
                ),
                f"the yarn that runs in {at('web')} is version 1.22.22, and Update-time needs version 4.10 or later",
            ),
            "not on the path": (
                lambda logger: logger.manager_not_on_path(package_json, "yarn"),
                "yarn is not on the path",
            ),
        }
        for case, (report, reason) in cases.items():
            with self.subTest(case):
                report(_new_logger())
                self.assert_message(
                    Logger._manager_unavailable, logging.ERROR, f"Not running yarn for {at('package.json')}: {reason}"
                )

    def test_redundant_directive(self):
        """Test that a directive holding nothing back is reported with the directive and the reason, as given."""
        cases = {
            "set[cooldown=30]": Cause.NO_COOLDOWN_DATES,
            "ignore[yanked]": Cause.NO_YANK_CONCEPT,
            "set[stale-after=90]": Cause.NO_STALENESS_DATES,
        }
        for directive, reason in cases.items():
            with self.subTest(directive=directive):
                location = create_location("Dockerfile", 2)
                _new_logger().redundant_directive(reference("python", location), directive, reason)
                self.assert_message(
                    Logger.redundant_directive,
                    logging.WARNING,
                    f"Redundant update-time directive {directive} for {dependency('python')} in "
                    f"{at('Dockerfile:2')}: {reason}",
                )

    def test_path_logged_at_debug(self):
        """Test that the per-file 'checking for updates' progress is logged at debug level."""
        _new_logger().path(Path.cwd() / "config.yml")
        self.assert_message(Logger.path, logging.DEBUG, f"Checking if there are updates for {at('config.yml')}")

    @kills.replace(
        Logger.configured_cooldown,
        "self._file_fields(recorded_in, configured=Location(path),",
        "self._file_fields(path, configured=Location(recorded_in),",
    )
    def test_configured_cooldown(self):
        """Test that a cooldown Update-time set is logged, naming the file it is set for and the file recording it."""
        compiled, source = Path.cwd() / "requirements.txt", Path.cwd() / "requirements.in"
        _new_logger().configured_cooldown(compiled, source, "7 days", "uv exclude-newer")
        self.assert_message(
            Logger.configured_cooldown,
            logging.INFO,
            f"Set uv exclude-newer to '7 days' for {at('requirements.txt')}, and recorded in {at('requirements.in')} "
            "that Update-time manages it",
        )

    def test_excluded_path_logged_at_debug(self):
        """Test that a directory held back by --exclude-path is logged at debug level, with its path undelimited."""
        _new_logger().excluded_path(Path("vendor"))
        self.assert_message(Logger.excluded_path, logging.DEBUG, "Excluding vendor from the scan (--exclude-path)")

    def test_missing_excluded_path_logged_at_warning(self):
        """Test that a non-existing --exclude-path directory is logged as a warning, not an error."""
        _new_logger().missing_excluded_path(Path("vendor"))
        self.assert_message(
            Logger.missing_excluded_path,
            logging.WARNING,
            "Path vendor passed to --exclude-path does not exist",
        )

    def test_request_failed(self):
        """Test that a failed request is warned about with its URL and why it failed."""
        url = "https://pypi.org/pypi/humanize/json"
        _new_logger().request_failed(url, "HTTP 404 Not Found")
        self.assert_message(Logger.request_failed, logging.WARNING, f"Could not fetch {url}: HTTP 404 Not Found")

    @kills.replace(Logger.unserved_changelog, "_CHANGELOG)", "_VERSION_LISTING)", case="changelog")
    @kills.replace(Logger.unserved_listing, "_VERSION_LISTING)", "_CHANGELOG)", case="version listing")
    @kills.replace(Logger.unserved_repository, "_REPOSITORY)", "_CHANGELOG)", case="repository")
    def test_an_unserved_url_is_logged_at_debug_naming_what_was_not_served(self):
        """Test that an unserved changelog, version listing, or repository is logged as one message."""
        cases = {
            "changelog": (
                lambda logger: logger.unserved_changelog("https://changes", "HTTP 404"),
                "the changelog at https://changes: HTTP 404",
            ),
            "version listing": (
                lambda logger: logger.unserved_listing("https://listing/", "HTTP 404"),
                "the version listing at https://listing/: HTTP 404",
            ),
            "repository": (
                lambda logger: logger.unserved_repository("https://repository", "HTTP 404"),
                "the repository at https://repository: HTTP 404",
            ),
        }
        for case, (log_unserved, ending) in cases.items():
            with self.subTest(case):
                log_unserved(_new_logger())
                self.assert_message(Logger._url_not_served, logging.DEBUG, f"Could not fetch {ending}")

    def test_running_logged_at_debug(self):
        """Test that the version of Update-time, and the OS and Python version it runs on, are logged at debug level."""
        _new_logger().running("0.0.48", "macOS-26.7.1-arm64-arm-64bit-Mach-O", "3.14.7")
        self.assert_message(
            Logger.running,
            logging.DEBUG,
            "Running Update-time v0.0.48 on macOS-26.7.1-arm64-arm-64bit-Mach-O with Python 3.14.7",
        )

    @kills.replace(Logger.arguments, "shlex", '" "', case="argument with a space")
    @kills.delete(Logger.arguments, ' or "none"', case="no arguments")
    def test_arguments_logged_at_debug(self):
        """Test that the command-line arguments are logged at debug level, quoted as the shell reads them."""
        cases: tuple[tuple[str, list[str], str], ...] = (
            ("argument with a space", ["my project"], "'my project'"),
            ("no arguments", [], "none"),
        )
        for case, arguments, rendered in cases:
            with self.subTest(case):
                _new_logger().arguments(arguments)
                self.assert_message(Logger.arguments, logging.DEBUG, f"Command-line arguments: {rendered}")

    def test_tool_version_logged_at_debug(self):
        """Test that the version a tool reports in a directory is logged at debug level, every line of it."""
        maven = "Apache Maven 3.9.16 (2bdd9fd)\nMaven home: /opt/maven\nJava version: 27"
        for case, executable, directory, rendered, output in (
            ("a subdirectory", "npm", Path.cwd() / "frontend", "frontend", "11.19.1"),
            ("the scan root", "npm", Path.cwd(), ".", "11.19.1"),
            ("several lines", "./mvnw", Path.cwd(), ".", maven),
        ):
            with self.subTest(case):
                _new_logger().tool_version(executable, directory, output)
                expected = f"Version of {executable} in {at(rendered)}: {output}"
                self.assert_message(Logger.tool_version, logging.DEBUG, expected)

    def test_credentials_logged_at_debug(self):
        """Test that which credential variables are set is logged at debug level, naming each variable."""
        names = ("GITHUB_TOKEN", "DOCKER_HUB_USERNAME", "DOCKER_HUB_TOKEN")
        for case, set_variables, rendered in (
            ("all set", names, "GITHUB_TOKEN set, DOCKER_HUB_USERNAME set, DOCKER_HUB_TOKEN set"),
            ("none set", (), "GITHUB_TOKEN not set, DOCKER_HUB_USERNAME not set, DOCKER_HUB_TOKEN not set"),
            (
                "one of two set",
                ("DOCKER_HUB_USERNAME",),
                "GITHUB_TOKEN not set, DOCKER_HUB_USERNAME set, DOCKER_HUB_TOKEN not set",
            ),
        ):
            with self.subTest(case):
                _new_logger().credentials({name: name in set_variables for name in names})
                self.assert_message(Logger.credentials, logging.DEBUG, f"Credentials: {rendered}")

    def test_network_settings_logged_at_debug(self):
        """Test that the proxies, the hosts they skip, and the CA bundle are logged at debug level."""
        proxy = "proxy.acme.com:3128"
        for case, proxies, no_proxy, ca_bundle, rendered in (
            (
                "configured",
                {"http": proxy, "https": proxy},
                "localhost,.acme.internal",
                "/etc/ssl/acme.pem",
                (
                    f"proxies http={proxy}, https={proxy}, except for localhost,.acme.internal; "
                    "CA bundle /etc/ssl/acme.pem"
                ),
            ),
            ("proxies for every host", {"https": proxy}, "", "", f"proxies https={proxy}; the default CA bundle"),
            ("defaults", {}, "", "", "direct connections; the default CA bundle"),
        ):
            with self.subTest(case):
                _new_logger().network_settings(proxies, no_proxy, ca_bundle)
                self.assert_message(Logger.network_settings, logging.DEBUG, f"Network settings: {rendered}")

    @kills.replace(Logger.github_rate_limit_used_up, "if authenticated else", "if True else", case="anonymous")
    @kills.replace(Logger.github_rate_limit_used_up, "if authenticated else", "if False else", case="with a token")
    def test_used_up_github_rate_limit_logged_at_error(self):
        """Test that a used-up GitHub rate limit is reported with its limit and reset, advising a missing token."""
        reset = datetime(2026, 10, 17, 15, 42, tzinfo=UTC)
        until = utc_date_and_time(reset)
        for case, (limit, authenticated, rendered) in {
            "anonymous": (60, False, f"60 requests is used up until {until}; set GITHUB_TOKEN to raise it"),
            "with a token": (5000, True, f"5000 requests for GITHUB_TOKEN is used up until {until}"),
        }.items():
            with self.subTest(case):
                _new_logger().github_rate_limit_used_up(limit, reset, authenticated=authenticated)
                self.assert_message(
                    Logger.github_rate_limit_used_up,
                    logging.ERROR,
                    f"GitHub's API rate limit of {rendered}",
                )

    def test_unreadable_github_rate_limit_logged_at_debug(self):
        """Test that rate-limit headers that cannot be read are logged at debug level, with the reason."""
        _new_logger().unreadable_github_rate_limit(ValueError("invalid literal for int() with base 10: 'soon'"))
        self.assert_message(
            Logger.unreadable_github_rate_limit,
            logging.DEBUG,
            "Could not read GitHub's rate-limit headers: invalid literal for int() with base 10: 'soon'",
        )

    @kills.delete(log, 'SIGINT: "Ctrl-C", ', case="SIGINT")
    @kills.delete(log, ', SIGQUIT: "Ctrl-\\\\"', case="SIGQUIT")
    @kills.replace(Logger.update_stopped, 'f"the update of {dependency_type}"', '"Update-time"', case="update")
    def test_stopped_run_logged_at_error(self):
        """Test that a stopped run or update is logged as an error, naming the signal and what it stopped."""
        cases = {
            "SIGINT": (lambda logger: logger.stopped(signal.SIGINT), "SIGINT (Ctrl-C)", "Update-time"),
            "SIGQUIT": (lambda logger: logger.stopped(signal.SIGQUIT), "SIGQUIT (Ctrl-\\)", "Update-time"),
            "update": (
                lambda logger: logger.update_stopped("Maven dependencies", signal.SIGKILL),
                "SIGKILL",
                "the update of Maven dependencies",
            ),
        }
        for case, (stop, name, run) in cases.items():
            with self.subTest(case):
                stop(_new_logger())
                self.assert_message(
                    Logger._stopped,
                    logging.ERROR,
                    f"{name} stopped {run} before it finished, so an update may be partly done; revert the "
                    "changes and run Update-time again",
                )

    def test_forced_outside_git_repository_logged_at_warning(self):
        """Test that running outside a git repository because of --force is logged as a warning, with the scan root."""
        _new_logger().forced_outside_git_repository(Path("/home/user/project"))
        self.assert_message(
            Logger.forced_outside_git_repository,
            logging.WARNING,
            "Running outside a git repository (/home/user/project) because --force was given; changes are made in "
            "place and cannot be reverted",
        )

    def test_new_version_with_publication_date(self):
        """Test that the publication date is appended to the version when it is known, with or without a changelog."""
        published = datetime(2026, 5, 29, 13, 54, tzinfo=UTC)
        cases = {
            "a changelog": (Changes("Changelog", markdown=False, url=""), {CHANGES: "Changelog"}),
            "no changelog": (NO_CHANGES, {NOTE: "No changelog available!"}),
        }
        for case, (changes, extra) in cases.items():
            with self.subTest(case):
                version = DependencyVersion("1.0", changes, publication=LookedUp(published))
                _new_logger().new_version(reference("dependency", create_location("a.txt", 3)), version)
                self.assert_message(
                    Logger.new_version,
                    logging.INFO,
                    f"New version available for {dependency('dependency')} in {at('a.txt:3')}: "
                    f"{published_version('1.0', published)}",
                )
                self.assertEqual(logged_extra(self.mock_log.call_args.kwargs), extra)


def _drifted_pin(kind: DriftKind, version: str) -> DriftedPin:
    """Return a pin of an image or an action at the version, drifted from the first digest or commit to the second."""
    if kind == DriftKind.DIGEST:
        return DriftedPin("dependency", version, create_location("Dockerfile", 2), DIGEST1, kind=kind, new_sha=DIGEST2)
    workflow = create_location(".github/workflows/ci.yml", 17)
    return DriftedPin("actions/checkout", version, workflow, COMMIT_SHA1, kind=kind, new_sha=COMMIT_SHA2)
