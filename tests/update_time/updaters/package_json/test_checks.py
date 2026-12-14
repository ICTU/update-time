"""Unit tests for the checks the package.json updater runs, and for the package.json files it skips."""

import json
from unittest.mock import Mock

from mutation_time.mutation import kills
from update_time.domain.marker import Marker, Threshold
from update_time.domain.yank import Yank
from update_time.io.log import FileContent, Logger, NotRunCause
from update_time.manifests.npm_declaration import declaration
from update_time.manifests.package_json import PackageJson
from update_time.package_managers.node.package_manager import PackageManager
from update_time.primitives.location import Location
from update_time.updaters.update_package_json import _checked_workspace_files, _update_package_jsons

from tests.file_mocks import mock_path
from tests.http_mocks import error_response, mock_response, patch_get
from tests.update_time.base_test_cases import ExecutablesOnPathTestCase, LoggingTestCase
from tests.update_time.fixtures import SCAN_ROOT, STALE_DATE
from tests.update_time.io.log_fields import not_run
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.npm_answers import npm_registry
from tests.update_time.sources.osv_answers import assert_osv_asked_about, osv
from tests.update_time.updaters.fixtures import ADVISORY, VULNERABILITY
from tests.update_time.updaters.scanning import discovered_file

from .package_json_test_cases import (
    NoUpdateTestCase,
    PackageJsonFilesTestCase,
    PatchedScanTestCase,
    declared_twice,
    find_workspace_files,
)


def _registry_without_deprecations() -> Mock:
    """Return a `Session.get` mock answering the npm registry with a document that does not deprecate any version."""
    return Mock(return_value=npm_registry({}))


class SkipUnsupportedPackageManagerTest(PatchedScanTestCase, LoggingTestCase):
    """Unit tests for skipping package.json files whose `packageManager` field names an unsupported package manager."""

    def test_skip_unsupported_package_manager(self):
        """Test that a package.json with an unsupported `packageManager` field is skipped without running anything."""
        mock_package_json = discovered_file(self.mock_glob, '{"packageManager": "deno@2.5.0"}')
        _update_package_jsons()
        self.mock_run.assert_not_called()
        mock_package_json.write_text.assert_not_called()
        self.assert_unsupported_package_manager_logged(mock_package_json, "deno", "npm, pnpm, yarn, and bun")
        self.assert_no_new_version_logged()


class SkipPackageJsonWithoutDependenciesTest(PatchedScanTestCase, ExecutablesOnPathTestCase):
    """Unit tests for a package.json that declares nothing for its package manager to update."""

    @kills.replace(
        PackageJson.declares_workspaces,
        "bool(self.workspace_patterns())",
        '"workspaces" in self.contents',
        case="empty workspaces",
    )
    @kills.replace(
        PackageJson.declares_a_dependency,
        "self.contents.get(section)",
        "section in self.contents",
        case="empty sections",
    )
    def test_package_manager_not_run(self):
        """Test that npm, off the path, skips a package.json declaring nothing it installs, saying why."""
        self.leave_off_the_path("npm")
        self.mock_run.return_value = Mock(stdout="", stderr="")
        cases = {
            "empty sections": '{"dependencies": {}, "devDependencies": {}}',
            "empty workspaces": '{"workspaces": []}',
        }
        for case, contents in cases.items():
            with self.subTest(case):
                mock_package_json = discovered_file(self.mock_glob, contents)
                _update_package_jsons()
                self.mock_run.assert_not_called()
                mock_package_json.write_text.assert_not_called()
                self.assert_debug_logged_after_path(
                    mock_package_json,
                    Logger.manager_not_run,
                    **not_run("npm", NotRunCause.NO_DEPENDENCIES_TO_INSTALL),
                )


@patch_get(_registry_without_deprecations())
@staleness_disabled()
class VulnerableDependencyTest(NoUpdateTestCase):
    """Unit tests for the package.json vulnerability check, which looks up each dependency pinned to a version."""

    def test_each_pin_of_a_name_warned_at_its_line(self):
        """Test that each pin of a name two sections declare is warned about at its own line."""
        self.fail_on_any_command()
        package_json = discovered_file(self.mock_glob, declared_twice("left-pad", "1.3.0", "1.2.0"))
        with osv(ADVISORY):
            _update_package_jsons()
        self.assert_vulnerable_dependency_logged(
            "left-pad", "1.3.0", VULNERABILITY, Location(package_json, 3), among_others=True
        )
        self.assert_vulnerable_dependency_logged(
            "left-pad", "1.2.0", VULNERABILITY, Location(package_json, 6), among_others=True
        )

    @kills.replace(_checked_workspace_files, "_LOG.path(path)", "str(path)")
    def test_vulnerable_pin_in_a_pnpm_catalog_warned(self):
        """Test that a pnpm-workspace.yaml is logged as checked, and its vulnerable catalog entry warned about."""
        workspace = mock_path("catalog:\n  left-pad: 1.3.0\n", parent=SCAN_ROOT, name="pnpm-workspace.yaml")
        find_workspace_files(self.mock_glob, workspace)
        with osv(ADVISORY):
            _update_package_jsons()
        self.assert_path_logged_first(workspace)
        self.assert_vulnerable_dependency_logged("left-pad", "1.3.0", VULNERABILITY, Location(workspace, 2))

    @kills.delete(_checked_workspace_files, ", _UNREADABLE_CATALOGS")
    def test_a_pnpm_workspace_file_that_cannot_be_read_is_warned_about_and_passed_over(self):
        """Test that a pnpm-workspace.yaml that cannot be read is warned about, and the one after it still checked."""
        undecodable = mock_path("", parent=SCAN_ROOT / "binary", name="pnpm-workspace.yaml")
        undecodable.read_text.side_effect = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        invalid = mock_path("catalog: [\n", parent=SCAN_ROOT / "broken", name="pnpm-workspace.yaml")
        workspace = mock_path("catalog:\n  left-pad: 1.3.0\n", parent=SCAN_ROOT, name="pnpm-workspace.yaml")
        find_workspace_files(self.mock_glob, undecodable, invalid, workspace)
        with osv(ADVISORY):
            _update_package_jsons()
        error = "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"
        self.assert_logged_among_others(
            Logger.unreadable_file, content=FileContent.CATALOGS, location=Location(undecodable), error=error
        )
        self.assert_logged_among_others(
            Logger.unreadable_file,
            content=FileContent.CATALOGS,
            location=Location(invalid),
            error="it is not valid YAML",
        )
        location = Location(workspace, 2)
        self.assert_vulnerable_dependency_logged("left-pad", "1.3.0", VULNERABILITY, location, among_others=True)

    @kills.delete(declaration, 'aliased["range"] or ')
    def test_osv_is_asked_about_the_exact_pins_alone(self):
        """Test that OSV is asked about each exact pin, an alias's as the package it aliases, and not about a range."""
        self.fail_on_any_command()
        dependencies = '{"left-pad": "1.3.0", "react": "^17.0.2", "baz": "npm:react-is@18.0.0"}'
        discovered_file(self.mock_glob, f'{{"dependencies": {dependencies}}}')
        with osv() as mock_post:
            _update_package_jsons()
        assert_osv_asked_about(mock_post, ("left-pad", "1.3.0"), ("react-is", "18.0.0"), ecosystem="npm")

    def test_pnpm_project_checked(self):
        """Test that a dependency a pnpm project pins to a version is looked up, as an npm project's is."""
        discovered_file(self.mock_glob, '{"packageManager": "pnpm@9.15.0", "dependencies": {"left-pad": "1.3.0"}}')
        with osv() as mock_post:
            _update_package_jsons()
        assert_osv_asked_about(mock_post, ("left-pad", "1.3.0"), ecosystem="npm")


@staleness_disabled()
class YankedDependencyTest(NoUpdateTestCase):
    """Unit tests for the package.json yank check, which reads each pinned version's deprecation on npm."""

    def test_deprecated_pin_warned(self):
        """Test that a pin on a version npm deprecates is warned about as yanked, and a pin on another one is not."""
        self.fail_on_any_command()
        self.get.return_value = npm_registry({}, deprecated={"1.3.0": "use 2.0 instead"})
        contents = (
            '{\n  "name": "app",\n  "dependencies": {\n    "left-pad": "1.3.0",\n    "right-pad": "2.0.0"\n  }\n}\n'
        )
        package_json = discovered_file(self.mock_glob, contents)
        _update_package_jsons()
        deprecation = Yank(yanked=True, reason="use 2.0 instead")
        self.assert_yanked_dependency_logged("left-pad", "1.3.0", Location(package_json, 4), deprecation)

    def test_unreachable_registry_reported_without_a_yank(self):
        """Test that a registry the yank check cannot reach is reported, and leaves the pin unreported as yanked."""
        self.fail_on_any_command()
        url = "https://registry.npmjs.org/left-pad"
        self.get.return_value = error_response(503, url=url)
        discovered_file(self.mock_glob, '{\n  "name": "app",\n  "dependencies": {\n    "left-pad": "1.3.0"\n  }\n}\n')
        _update_package_jsons()
        self.assert_could_not_fetch_logged(url, status=503, reason="Service Unavailable")


class StaleDependencyTest(NoUpdateTestCase):
    """Unit tests for the package.json staleness check, which makes its own npm registry pass over the deps."""

    def test_dependency_declared_in_two_sections(self):
        """Test that a dependency two sections declare is warned about at each of the lines declaring it."""
        package_json = self.run_on_package_json(declared_twice("clipboard", "^2.0.11"), STALE_DATE)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 3), Location(package_json, 6))

    def test_stale_dependency_a_marker_silences_not_warned(self):
        """Test that a `set[stale-after=0]` marker is recognised, quoted as the field, and silences the warning."""
        package_json = self.run_on_package_json(self.clipboard_contents(marker="set[stale-after=0]"), STALE_DATE)
        self.assert_no_warnings_logged()
        self.assert_recognised_marker_logged("clipboard", Location(package_json, 4), Marker(stale=Threshold(value=0)))
        self.assert_recognised_marker_spelled('{"dependencies": {"clipboard": "set[stale-after=0]"}}')

    def test_catalog_entry_warned_unless_the_marker_its_catalog_names_silences_it(self):
        """Test that a catalog entry is warned about at its line, and that the marker named under its path steers it."""
        contents = json.dumps(
            {
                "workspaces": {"catalog": {"clipboard": "^2.0.11"}, "catalogs": {"legacy": {"clipboard": "^2.0.11"}}},
                "update-time": {"workspaces": {"catalogs": {"legacy": {"clipboard": "set[stale-after=0]"}}}},
            },
            indent=2,
        )
        package_json = self.run_on_package_json(contents, STALE_DATE)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))
        self.assert_recognised_marker_logged("clipboard", Location(package_json, 8), Marker(stale=Threshold(value=0)))

    def test_recent_dependency_not_warned(self):
        """Test that a direct dependency whose newest release is recent is not warned about as stale."""
        self.run_on_package_json(self.clipboard_contents())
        self.assert_no_warnings_logged()

    def test_dependency_without_release_skipped(self):
        """Test that a declared dependency the registry has no release for is skipped without warning or crashing."""
        self.fail_on_any_command()
        self.get.return_value = mock_response({})  # the document dates no version, so newest_release returns None
        discovered_file(self.mock_glob, self.clipboard_contents())
        _update_package_jsons()
        self.assert_no_warnings_logged()

    @staleness_disabled()
    def test_disabled_makes_no_registry_request(self):
        """Test that `--stale-after 0` skips the staleness pass entirely, so it makes no npm registry request."""
        self.fail_on_any_command()
        discovered_file(self.mock_glob, self.clipboard_contents())
        _update_package_jsons()
        self.get.assert_not_called()
        self.assert_no_warnings_logged()


class MissingPackageManagerTest(PackageJsonFilesTestCase, NoUpdateTestCase):
    """Unit tests for a package.json whose package manager is not on the path, beside the lock it would update."""

    lock_file_name = "package-lock.json"
    run_side_effect = FileNotFoundError

    @kills.replace(
        PackageManager.update_package_json,
        "_LOG.tool_failed(path, ToolTask.UPDATE, executable, ToolFailure.NOT_ON_PATH)\n"
        "            return CheckedFile(package_json, MARKER_POLICY)",
        "_LOG.tool_failed(path, ToolTask.UPDATE, executable, ToolFailure.NOT_ON_PATH)",
    )
    def test_a_missing_manager_is_reported_once_and_the_checks_still_run(self):
        """Test that a missing npm is reported in one line naming the file, and that the checks still run."""
        self.leave_off_the_path("npm")
        self.serve_clipboard(STALE_DATE)
        package_json = self.write_package_json(self.clipboard_contents())
        _update_package_jsons()
        self.assert_tool_not_on_path_logged(package_json, "npm")
        self.mock_run.assert_not_called()
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))
