"""Unit tests for the package.json updater running npm."""

import json
import posixpath
import subprocess  # nosec
from pathlib import Path
from typing import Final
from unittest.mock import ANY, Mock, patch

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.marker import Scope
from update_time.domain.yank import Yank
from update_time.io.filesystem import matching_paths
from update_time.io.log import FileContent, Logger, NotRunCause
from update_time.io.process import parsed_output
from update_time.manifests.package_json import PackageJson, is_workspace_member
from update_time.package_managers.manager_settings import ConfigKeys, ExemptionsKey
from update_time.package_managers.moved_versions import log_moved_version
from update_time.package_managers.node import npm
from update_time.package_managers.node.list_output import listed_dependencies
from update_time.package_managers.node.marker_policy import CheckedFile
from update_time.package_managers.node.package_manager import _Workspace
from update_time.package_managers.node.project_update import _log_range_rewrites
from update_time.package_managers.node.young_pins import Exemption, _young_pins
from update_time.primitives.command import Command
from update_time.primitives.location import Location
from update_time.updaters.update_package_json import _update_package_jsons, _versions_to_check

from tests.environment import patch_environ
from tests.http_mocks import patch_get, requested_urls
from tests.process_mocks import executed_commands
from tests.update_time.fixtures import FRESH_DATE, PAST_COOLDOWN_DATE, SCAN_ROOT
from tests.update_time.io.log_fields import not_run
from tests.update_time.sources.npm_answers import npm_registry
from tests.update_time.updaters.scanning import PACKAGE_JSON

from .package_json_test_cases import (
    GIT_DEPENDENCY,
    MINIMATCH_REWRITE,
    PACKAGE_RANGE,
    PACKAGE_REWRITE,
    PUBLISHED_1_1,
    UNREADABLE,
    UNREADABLE_ERROR,
    WORKSPACE_ROOT_WITHOUT_DEPENDENCIES,
    YOUNG_PIN,
    UpdatedPackageJsonTestCase,
    assert_manager_called,
    declared_twice,
    exempting_update,
    listed_update,
    npm_runs,
    npm_unmoved,
    package_lookup_responses,
    range_rewrite_fields,
    registry_publishing_a_young_version,
    registry_publishing_version_1_1,
)

_NPM_COOLDOWN_OPTION: Final[str] = (
    f"--min-release-age={COOLDOWN.default}"  # the cooldown npm option Update-time adds by default
)
_NPM_LIST: Final[Command] = Command(
    "npm", "list", "--json", "--depth=0", "--include=dev", "--silent", "--package-lock-only"
)

# Workspace members by case: each package's name and its directory relative to the workspace root.
_MEMBERS: Final[frozendict[str, tuple[str, ...]]] = frozendict(
    {"unscoped": ("a", "packages/a"), "scoped": ("@scope/b", "packages/b")}
)

# A workspace root's package.json, declaring its members under `packages/` and a dependency of its own.
_WORKSPACE_ROOT_WITH_A_DEPENDENCY: Final[str] = (
    '{\n  "workspaces": ["packages/*"],\n  "dependencies": {\n    "is-number": "^7.0.0"\n  }\n}\n'
)

# A package.json declaring minimatch with the range ^3.1.2, on line 3.
_MINIMATCH_RANGE: Final[str] = '{\n  "dependencies": {\n    "minimatch": "^3.1.2"\n  }\n}\n'

# The error reading a package.json raises whose JSON is not an object, such as `[]`.
_NOT_AN_OBJECT_ERROR: Final[ValueError] = ValueError("the JSON is not an object")


class UpdateNpmPackageJsonTest(UpdatedPackageJsonTestCase):
    """Unit tests for updating an npm-managed package.json."""

    lock_file_name = "package-lock.json"
    exemption_option = "--min-release-age-exclude="

    def test_npm_runs_for_peer_dependencies_alone(self):
        """Test that npm runs for a package.json that declares peer dependencies alone."""
        self.create_package_json('{"peerDependencies": {"is-number": "^7.0.0"}}')
        self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}"))
        _update_package_jsons()
        self.assert_npm_called()

    def create_package_json(self, contents: str = json.dumps(GIT_DEPENDENCY)) -> Path:
        """Create a package.json in the root directory."""
        return self.write_package_json(contents)

    def assert_npm_called(self, *, cooldown: bool = True, directory: Path = SCAN_ROOT) -> None:
        """Assert npm list, update, and list were called in the directory (with the cooldown option when expected)."""
        cooldown_option = [_NPM_COOLDOWN_OPTION] if cooldown else []
        assert_manager_called(
            self.mock_run,
            _NPM_LIST,
            Command("npm", "update", "--save", "--include=dev", "--silent", *cooldown_option),
            directory,
        )

    @kills.replace(npm, "(PACKAGE_LOCK, SHRINKWRAP)", "(PACKAGE_LOCK,)")
    def test_npm_runs_for_a_project_locked_by_a_shrinkwrap_file(self):
        """Test that npm runs for a project whose workspace root holds an npm-shrinkwrap.json as its lock file."""
        self.files.replace_all({SCAN_ROOT / "npm-shrinkwrap.json": ""})
        self.create_package_json()
        self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}"))
        _update_package_jsons()
        self.assert_npm_called()

    def test_nearest_directory_naming_a_manager_decides(self):
        """Test that a package.json naming npm, or one in a directory between, wins over a pnpm workspace above."""
        npm_project = json.dumps({"packageManager": "npm@11.0.0", **GIT_DEPENDENCY})
        for case, files in {
            "the package.json's own field": {SCAN_ROOT / "a/b/package.json": npm_project},
            "a package.json in a directory between": {
                SCAN_ROOT / "a/package.json": npm_project,
                SCAN_ROOT / "a/b/package.json": json.dumps(GIT_DEPENDENCY),
            },
        }.items():
            with self.subTest(case):
                # Without a lock in a/b, the walk up has to reach the field that names npm:
                self.files.replace_all({SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - a/b\n", **files})
                self.mock_glob.return_value = [package_json := SCAN_ROOT / "a/b/package.json"]
                self.mock_run.side_effect = []
                _update_package_jsons()
                self.assert_logged_among_others(
                    Logger.manager_not_run,
                    location=Location(package_json),
                    **not_run("npm", NotRunCause.NO_LOCK_FILE, SCAN_ROOT / "a/b/package-lock.json"),
                )

    def test_npm_lock_beside_the_package_json_wins_over_a_pnpm_workspace_above(self):
        """Test that npm runs for a package.json beside an npm lock, below a pnpm workspace that would include it."""
        workspace_file = {SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - a/b\n"}
        self.files.replace_all({**workspace_file, **self.lock_file(SCAN_ROOT / "a/b")})
        self.write_package_json(json.dumps(GIT_DEPENDENCY), SCAN_ROOT / "a/b")
        self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}"))
        _update_package_jsons()
        self.assert_npm_called(directory=SCAN_ROOT / "a/b")

    def test_invalid_package_json_above_is_warned_about_and_passed_over(self):
        """Test that a package.json above that does not parse is warned about, and passed over."""
        cases = {"invalid JSON": (UNREADABLE, UNREADABLE_ERROR), "not an object": ("[]", _NOT_AN_OBJECT_ERROR)}
        for case, (contents, error) in cases.items():
            with self.subTest(case):
                self.run_below_package_json(contents)
                self.assert_unreadable_file_logged(PACKAGE_JSON, FileContent.PACKAGE_MANAGER, error)

    def run_below_package_json(self, contents: str) -> None:
        """Run on a project in /a without a lock, below a /package.json holding the contents, and assert npm is chosen.

        A lock in /a would name the manager there, so the walk up would not reach the package.json above.
        """
        self.files.replace_all({PACKAGE_JSON: contents})
        package_json = self.write_package_json(json.dumps(GIT_DEPENDENCY), SCAN_ROOT / "a")
        self.mock_run.side_effect = [Mock(stdout="/a\n")]
        _update_package_jsons()
        self.assert_logged_among_others(
            Logger.manager_not_run,
            location=Location(package_json),
            **not_run("npm", NotRunCause.NO_LOCK_FILE, SCAN_ROOT / "a/package-lock.json"),
        )

    @kills.swap(
        _update_package_jsons,
        "_LOG.path(package_json)",
        "\n        ",
        "if (file := PackageJson.readable(package_json, _UNREADABLE_PACKAGE_JSON)) is None:\n            continue",
    )
    def test_package_json_that_does_not_parse_is_warned_about_and_passed_over(self):
        """Test that a package.json that does not parse is logged as checked and warned about, and the others update."""
        self.write_package_json(json.dumps(GIT_DEPENDENCY))
        fixture = self.write_package_json(UNREADABLE, SCAN_ROOT / "fixtures")
        self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}"))
        _update_package_jsons()
        self.assert_npm_called()
        self.assert_unreadable_package_json_warned(fixture, UNREADABLE_ERROR)
        self.assert_path_logged_first(fixture)

    def test_package_json_above_naming_no_manager_string_is_passed_over(self):
        """Test that a package.json above whose `packageManager` is a number is passed over silently."""
        self.run_below_package_json('{"packageManager": 9}')
        self.assert_no_warnings_logged()

    @patch_get(package_lookup_responses())
    def test_update(self):
        """Test that a version the update moved in the lock file is logged, and package.json is kept as npm saved it."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        _update_package_jsons()
        self.assertEqual(self.files[package_json], json.dumps(GIT_DEPENDENCY))
        self.assert_npm_called()
        self.assert_path_logged(package_json)
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json), changes="Changelog")
        self.assert_no_warnings_logged()

    @kills.replace(
        matching_paths, "Path(pattern) == Path()", "not pattern", raises=ValueError, case="a dot and a slash"
    )
    @kills.replace(
        matching_paths, "Path(pattern) == Path()", 'pattern[:1] == "."', raises=ValueError, case="an empty string"
    )
    @kills.delete(
        matching_paths,
        " if not Path(pattern).is_absolute()",
        raises=NotImplementedError,
        case="an absolute pattern",
    )
    def test_a_workspace_root_with_a_pattern_that_names_the_root_or_is_absolute_is_updated(self):
        """Test that npm runs at a workspace root where a pattern names the root itself, or is absolute."""
        patterns = {"a dot and a slash": "./", "an empty string": "", "an absolute pattern": "/packages/*"}
        for case, pattern in patterns.items():
            with self.subTest(case):
                package_json = self.create_package_json(json.dumps({"workspaces": [pattern], **GIT_DEPENDENCY}))
                self.mock_run.reset_mock()
                self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}"))
                _update_package_jsons()
                self.assert_npm_called()
                self.assert_path_logged(package_json)

    def test_an_alias_is_reported_at_its_line_as_the_package_it_aliases(self):
        """Test that an alias's moved version is logged at its line for the package it aliases, looked up as that."""
        package_json = self.create_package_json('{\n  "dependencies": {\n    "baz": "npm:package@^1.0.0"\n  }\n}\n')
        self.mock_run.side_effect = npm_runs(*listed_update(_npm_lock(baz="1.0"), _npm_lock(baz="1.1")))
        with patch_get(package_lookup_responses()) as get:
            _update_package_jsons()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")
        urls = requested_urls(get)
        self.assertIn("https://registry.npmjs.org/package", urls)
        self.assertEqual([url for url in urls if "baz" in url], [])

    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.1": "broken"})))
    def test_a_range_is_checked_for_a_deprecation_at_the_version_npm_locks(self):
        """Test that a range is warned about where npm locks it, after the update, at a version npm deprecates."""
        package_json = self.create_package_json(PACKAGE_RANGE)
        self.mock_run.side_effect = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        _update_package_jsons()
        deprecation = Yank(yanked=True, reason="broken")
        self.assert_yanked_dependency_logged("package", "1.1", Location(package_json, 3), deprecation)

    @kills.replace(CheckedFile.locked_at, "self.policy.policy_checking_versions(versions_to_check)", "self.policy")
    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.1": "broken"})))
    def test_a_yank_directive_on_a_range_silences_the_deprecation_of_the_version_npm_locks(self):
        """Test that an `ignore[yanked]` on a range silences the deprecation of the version npm locks, and is needed."""
        marker = '"update-time": {"dependencies": {"package": "ignore[yanked]"}}'
        package_json = self.create_package_json(
            f'{{\n  "dependencies": {{\n    "package": "^1.0.0"\n  }},\n  {marker}\n}}\n'
        )
        self.mock_run.side_effect = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        _update_package_jsons()
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(Scope.YANKED, "package", Location(package_json, 3), "ignore[yanked]")

    @kills.replace(_versions_to_check, "if not declaration.current_version\n        and ", "if ")
    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.0.0": "broken"})))
    def test_an_exact_pin_is_checked_at_its_pin_alone(self):
        """Test that an exact pin on a version npm deprecates is warned about once, not again at the locked version."""
        package_json = self.create_package_json('{\n  "dependencies": {\n    "package": "1.0.0"\n  }\n}\n')
        self.mock_run.side_effect = npm_unmoved(_npm_lock(package="1.0.0"))
        _update_package_jsons()
        deprecation = Yank(yanked=True, reason="broken")
        self.assert_yanked_dependency_logged("package", "1.0.0", Location(package_json, 3), deprecation)

    @patch_get(package_lookup_responses())
    def test_new_version_alone_is_logged_at_the_line_declaring_the_dependency(self):
        """Test that the new version alone is logged at the line declaring the dependency, whose range npm rewrote."""
        package_json = self.create_package_json(PACKAGE_RANGE)
        runs = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        self.mock_run.side_effect = self.update_stub(package_json, PACKAGE_RANGE.replace("^1.0.0", "^1.1.0"), runs)
        _update_package_jsons()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")

    @kills.replace(
        parsed_output,
        "ValueError",
        "OSError",
        case="output that is not JSON",
        raises=(
            "json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
        ),
    )
    @kills.replace(
        listed_dependencies, "raise ValueError(not_objects)", "return {}", case="dependencies that are not an object"
    )
    def test_an_unreadable_listing_is_warned_about_and_the_update_reports_no_version(self):
        """Test that unreadable npm list output is warned about, and that npm updates without a version logged."""
        not_objects = "its dependencies are not objects"
        for case, (listing, error) in {
            "output that is not JSON": (UNREADABLE, str(UNREADABLE_ERROR)),
            "dependencies that are not an object": ('{"dependencies": []}', not_objects),
        }.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                package_json = self.create_package_json(PACKAGE_RANGE)
                runs = npm_runs(*listed_update(Mock(stdout=listing), _npm_lock(package="1.1")))
                saved = PACKAGE_RANGE.replace("^1.0.0", "^1.1.0")
                self.mock_run.side_effect = self.update_stub(package_json, saved, runs)
                _update_package_jsons()
                self.assert_logged(Logger.command_output_unreadable, command=_NPM_LIST, error=error)
                self.assert_npm_called()
                self.assert_no_new_version_logged()

    @kills.replace(
        log_moved_version,
        "log.version_moved_back(manager, reference, new_version)",
        "log.version_moved_back(manager, references[0], new_version)",
    )
    def test_version_moved_back_is_logged_as_moved_back_at_each_line_declaring_the_dependency(self):
        """Test that a locked version npm moved back is logged as moved back, without a changelog or a range rewrite."""
        original = declared_twice("package", "^1.1.0")
        package_json = self.create_package_json(original)
        runs = npm_runs(*listed_update(_npm_lock(package="1.1"), _npm_lock(package="1.0")))
        self.mock_run.side_effect = self.update_stub(package_json, original.replace("^1.1.0", "^1.0.0"), runs)
        _update_package_jsons()
        self.assert_moved_back_logged(
            "npm", "package", "1.1", "1.0", Location(package_json, 3), Location(package_json, 6)
        )

    @patch_get(package_lookup_responses())
    def test_version_moved_back_from_a_pre_release_is_logged_as_moved_back(self):
        """Test that npm moving a pre-release back to an older release is logged as moved back, ordered as semver."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = npm_runs(
            *listed_update(_npm_lock(package="15.0.0-canary.5"), _npm_lock(package="14.2.3"))
        )
        _update_package_jsons()
        self.assert_moved_back_logged("npm", "package", "15.0.0-canary.5", "14.2.3", Location(package_json))

    @patch_get(package_lookup_responses())
    def test_new_version_is_logged_at_each_line_declaring_the_dependency(self):
        """Test that a dependency two sections declare has its new version logged at each of those lines."""
        package_json = self.create_package_json(declared_twice("package", "^1.0.0"))
        self.mock_run.side_effect = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        _update_package_jsons()
        self.assert_new_version_logged_among_others("package", PUBLISHED_1_1, Location(package_json, 3), changes=ANY)
        self.assert_new_version_logged_among_others("package", PUBLISHED_1_1, Location(package_json, 6), ANY)

    @patch_get(package_lookup_responses())
    def test_new_version_of_a_dependency_the_manifest_declares_without_a_registry_spec(self):
        """Test that a new version for a dependency that resolves to no registry release is logged at the file."""
        contents = '{\n  "dependencies": {\n    "package": "git+https://github.com/org/package.git"\n  }\n}\n'
        package_json = self.create_package_json(contents)
        self.mock_run.side_effect = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        _update_package_jsons()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json), changes="Changelog")

    def test_manifest_kept_as_npm_saved_it_when_no_version_moved(self):
        """Test that the specs npm saved, such as a git URL in the github: shorthand, are kept and not logged."""
        original = '{\n  "devDependencies": {\n    "bats": "git+https://github.com/calj/bats.git"\n  }\n}\n'
        package_json = self.create_package_json(original)
        saved = original.replace("git+https://github.com/calj/bats.git", "github:calj/bats")
        self.mock_run.side_effect = self.update_stub(package_json, saved, npm_unmoved(_npm_lock(bats="1.0.0")))
        _update_package_jsons()
        self.assertEqual(self.files[package_json], saved)
        self.assert_npm_called()
        self.assert_path_logged(package_json)
        self.assert_no_new_version_logged()
        self.assert_no_range_rewrite_logged()
        self.assert_no_warnings_logged()

    def test_range_rewrite_is_logged_at_each_line_declaring_the_dependency(self):
        """Test that a dependency two sections declare has the rewrite of its range logged at each of those lines."""
        original = declared_twice("minimatch", "^3.1.2")
        package_json = self.create_package_json(original)
        locked = _npm_lock(minimatch="3.1.5")
        saved = original.replace("^3.1.2", "^3.1.5")
        self.mock_run.side_effect = self.update_stub(package_json, saved, npm_unmoved(locked))
        _update_package_jsons()
        fields = range_rewrite_fields(manager="npm", **MINIMATCH_REWRITE)
        self.assert_logged_among_others(Logger.range_rewrite, location=Location(package_json, 3), **fields)
        self.assert_logged_among_others(Logger.range_rewrite, location=Location(package_json, 6), **fields)

    @kills.replace(
        _log_range_rewrites,
        "range_before.current_version == range_after.current_version",
        "range_before == range_after",
    )
    def test_range_npm_only_moved_by_sorting_the_keys_is_not_logged(self):
        """Test that a range npm moved to another line by sorting the keys is not logged, beside one it rewrote."""
        original = '{\n  "dependencies": {\n    "minimatch": "^3.1.2",\n    "ansi-regex": "^5.0.1"\n  }\n}\n'
        package_json = self.create_package_json(original)
        locked = _npm_lock(minimatch="3.1.5", **{"ansi-regex": "5.0.1"})
        saved = '{\n  "dependencies": {\n    "ansi-regex": "^5.0.1",\n    "minimatch": "^3.1.5"\n  }\n}\n'
        self.mock_run.side_effect = self.update_stub(package_json, saved, npm_unmoved(locked))
        _update_package_jsons()
        self.assert_range_rewrite_logged(manager="npm", location=Location(package_json, 4), **MINIMATCH_REWRITE)

    def test_range_rewrite_says_the_lock_file_did_not_record_a_version_before(self):
        """Test that a range npm rewrote says so, where the lock file did not record a version before the update."""
        original = '{\n  "dependencies": {\n    "minimatch": "^3.0.0"\n  }\n}\n'
        package_json = self.create_package_json(original)
        runs = npm_runs(*listed_update(_npm_lock(), _npm_lock(minimatch="3.1.5")))
        self.mock_run.side_effect = self.update_stub(package_json, original.replace("^3.0.0", "^3.1.5"), runs)
        _update_package_jsons()
        self.assert_range_rewrite_logged(
            manager="npm",
            dependency="minimatch",
            location=Location(package_json, 3),
            range="^3.0.0",
            new_range="^3.1.5",
        )

    def test_range_rewrite_not_logged_when_the_listing_after_the_update_fails(self):
        """Test that a rewritten range is not logged when npm fails to list the lock file after the update."""
        package_json = self.create_package_json(_MINIMATCH_RANGE)
        saved = _MINIMATCH_RANGE.replace("^3.1.2", "^3.1.5")
        failed_listing = subprocess.CalledProcessError(cmd="", returncode=1, output="", stderr="npm error EJSONPARSE")
        runs = npm_runs(*listed_update(_npm_lock(minimatch="3.1.5"), failed_listing))
        self.mock_run.side_effect = self.update_stub(package_json, saved, runs)
        _update_package_jsons()
        self.assertEqual(self.files[package_json], saved)
        self.assert_command_stderr_logged(stderr="npm error EJSONPARSE")
        self.assert_no_range_rewrite_logged()

    def test_package_json_unreadable_after_the_update_is_warned_about_and_logs_no_range(self):
        """Test that a package.json npm left unreadable is warned about, and that its ranges are not logged."""
        package_json = self.create_package_json(_MINIMATCH_RANGE)
        self.mock_run.side_effect = self.update_stub(
            package_json, UNREADABLE, npm_unmoved(_npm_lock(minimatch="3.1.5"))
        )
        _update_package_jsons()
        self.assert_unreadable_package_json_warned(package_json)
        self.assert_no_range_rewrite_logged()

    @patch_get(registry_publishing_version_1_1())
    def test_package_json_unreadable_after_the_update_is_warned_about_once_while_a_version_moved(self):
        """Test that a package.json npm left unreadable is warned about once, and its new version logged at the file."""
        package_json = self.create_package_json(PACKAGE_RANGE)
        runs = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        self.mock_run.side_effect = self.update_stub(package_json, UNREADABLE, runs)
        _update_package_jsons()
        self.assert_unreadable_package_json_warned(package_json)
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json))

    @kills.replace(_Workspace.update, "return ManagedPackageJson(package_json, {", "ManagedPackageJson(package_json, {")
    @kills.replace(_Workspace.update, "{project.path: project.locked for project in projects}", "{}")
    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.0": "broken"})))
    def test_failed_update_logs_its_failure_and_no_new_version(self):
        """Test that a failed update is logged, and that the run neither lists the lock again nor logs a new version.

        The range is checked at the version the lock still holds.
        """
        package_json = self.create_package_json(PACKAGE_RANGE)
        self.mock_run.side_effect = npm_runs(
            _npm_lock(package="1.0"),
            subprocess.CalledProcessError(cmd="", returncode=1, output="", stderr="npm error network"),
            _npm_lock(package="1.0"),
        )
        _update_package_jsons()
        self.assertEqual(executed_commands(self.mock_run).count(_NPM_LIST), 1)
        self.assertEqual(self.files[package_json], PACKAGE_RANGE)
        self.assert_logged_among_others(Logger.command_stderr, command=ANY, stderr="npm error network")
        self.assert_dependencies_not_updated_logged(package_json, "npm")
        deprecation = Yank(yanked=True, reason="broken")
        self.assert_yanked_dependency_logged(
            "package", "1.0", Location(package_json, 3), deprecation, among_others=True
        )

    @kills.replace(ConfigKeys.setting, "return key", "return self.keys[0]")
    @kills.delete(_Workspace.update, " if cooldown.options else []", raises=StopIteration)
    @patch_get(registry_publishing_a_young_version())
    def test_cooldown_already_set_respected_and_named(self):
        """Test that npm runs without a cooldown or an exemption where its config sets `before`, which is named."""
        package_json = self.create_package_json(YOUNG_PIN)
        probes = (Mock(stdout="null\n"), Mock(stdout="2026-11-01\n"))  # min-release-age is unset, before is set
        self.mock_run.side_effect = npm_runs(*listed_update(Mock(stdout="{}")), probes=probes)
        _update_package_jsons()
        self.assert_npm_called(cooldown=False)
        self.assert_cooldown_already_set_logged(package_json, "npm before")
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    @kills.delete(_young_pins, " if declaration.current_version")
    @kills.force_true(_young_pins, "within_cooldown(get_publication_datetime(pin), days)")
    def test_a_package_with_an_exact_pin_younger_than_the_cooldown_is_exempt_from_it(self):
        """Test that npm exempts a package with a young exact pin, and not one with an older pin or with a range.

        The registry is not asked about a dependency that comes from elsewhere.
        """
        published = {"1.0.0": PAST_COOLDOWN_DATE.isoformat(), "1.1.0": FRESH_DATE.isoformat()}
        dependencies = {"young": "1.1.0", "older": "1.0.0", "ranged": "^1.1.0", **GIT_DEPENDENCY["devDependencies"]}
        self.create_package_json(json.dumps({"dependencies": dependencies}))
        self.mock_run.side_effect = npm_runs(*exempting_update(Mock(stdout="\n")))
        with patch_get(Mock(return_value=npm_registry(published))) as mock_get:
            _update_package_jsons()
        self.assertEqual(self.exemptions(), ["young"])
        self.assertIn("https://registry.npmjs.org/young", requested_urls(mock_get))
        self.assertNotIn("https://registry.npmjs.org/bats", requested_urls(mock_get))

    @kills.delete(Exemption._exempt_pins, " if pin.name not in ranged", case="a range")
    @kills.delete(Exemption._exempt_pins, "each.names_a_release and ", case="a git URL")
    @patch_get(registry_publishing_a_young_version())
    def test_a_package_pinned_young_is_not_exempt_from_the_cooldown_where_another_declaration_gives_a_range(self):
        """Test that npm does not exempt a package with a range beside its young pin, but does beside a git URL."""
        for case, (spec, exemptions) in {
            "a range": ("^1.0.0", []),
            "a git URL": ("git+https://github.com/org/young.git", ["young"]),
        }.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.create_package_json(declared_twice("young", "1.1.0", spec))
                self.mock_run.side_effect = npm_runs(*exempting_update(Mock(stdout="\n")))
                _update_package_jsons()
                self.assertEqual(self.exemptions(), exemptions)

    @kills.delete(_Workspace._exemption_options, ", *package_json.peer_pins()", case="an exact peer pin")
    @kills.delete(PackageJson.peer_pins, " if each.current_version", case="a peer range beside a pin")
    @patch_get(registry_publishing_a_young_version())
    def test_a_young_exact_peer_pin_is_exempt_from_the_cooldown_and_a_peer_range_does_not_prevent_an_exemption(self):
        """Test that npm exempts a package with a young exact peer pin, or with a peer range beside a young pin."""
        for case, contents in {
            "an exact peer pin": {"peerDependencies": {"young": "1.1.0"}},
            "a peer range beside a pin": {
                "devDependencies": {"young": "1.1.0"},
                "peerDependencies": {"young": "^1.0.0"},
            },
        }.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.create_package_json(json.dumps(contents))
                self.mock_run.side_effect = npm_runs(*exempting_update(Mock(stdout="\n")))
                _update_package_jsons()
                self.assertEqual(self.exemptions(), ["young"])

    @kills.replace(ExemptionsKey.exemptions, "dict.fromkeys", "list")
    @patch_get(registry_publishing_a_young_version())
    def test_a_package_that_members_missing_from_the_lock_pin_young_is_exempt_from_the_cooldown_once(self):
        """Test that npm exempts a package once where two members missing from the lock pin it young."""
        self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        for _name, directory in _MEMBERS.values():
            self.write_package_json(YOUNG_PIN, SCAN_ROOT / directory)
        listing = _npm_workspace_lock({name: {"missing": True} for name, _directory in _MEMBERS.values()})
        self.mock_run.side_effect = npm_runs(*exempting_update(Mock(stdout="\n"), listing))
        _update_package_jsons()
        self.assertEqual(self.exemptions(), ["young"])

    @kills.delete_statement(is_workspace_member, 'if "node_modules" in member.parts:\n        return False')
    @patch_get(registry_publishing_a_young_version())
    def test_a_package_installed_under_a_member_is_not_a_member(self):
        """Test that npm exempts what a member pins young, and not what a package in its `node_modules` pins young."""
        self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES.replace("packages/*", "packages/**"))
        self.write_package_json(YOUNG_PIN, SCAN_ROOT / "packages/a")
        self.files[SCAN_ROOT / "packages/a/node_modules/b/package.json"] = YOUNG_PIN.replace("young", "nested")
        self.mock_run.side_effect = npm_runs(*exempting_update(Mock(stdout="\n")))
        _update_package_jsons()
        self.assertEqual(self.exemptions(), ["young"])

    @kills.delete(_Workspace._links_a_member, "versions.get(pin.declared_name) != pin.current_version or ")
    @patch_get(registry_publishing_a_young_version())
    def test_a_young_pin_on_another_version_of_a_member_is_exempt_from_the_cooldown(self):
        """Test that npm exempts a package that a member pins young, though the lock links its name to a member."""
        packages = {"node_modules/young": {"resolved": "packages/a", "link": True}}
        self.files[SCAN_ROOT / self.lock_file_name] = json.dumps({"packages": packages})
        self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        self.write_package_json('{"name": "young", "version": "2.0.0"}', SCAN_ROOT / "packages/a")
        self.write_package_json(YOUNG_PIN, SCAN_ROOT / "packages/b")
        self.mock_run.side_effect = npm_runs(*exempting_update(Mock(stdout="\n")))
        _update_package_jsons()
        self.assertEqual(self.exemptions(), ["young"])

    @kills.replace(npm, '"min-release-age-exclude", ', '"min-release-age", ')
    @patch_get(registry_publishing_a_young_version())
    def test_the_packages_npms_settings_exempt_stay_exempt_beside_a_young_exact_pin(self):
        """Test that npm keeps the exemptions its settings hold, of a package and of a scope."""
        self.create_package_json(YOUNG_PIN)
        self.mock_run.side_effect = npm_runs(*exempting_update(Mock(stdout="foo,@bar/*\n")))
        _update_package_jsons()
        self.assertEqual(self.exemptions(), ["foo", "@bar/*", "young"])
        self.assertIn(Command("npm", "config", "get", "min-release-age-exclude"), executed_commands(self.mock_run))

    @kills.delete(_young_pins, "days and ")
    @patch_environ({COOLDOWN.name: "0"})
    def test_a_pin_is_not_dated_without_a_cooldown(self):
        """Test that npm updates a project with a peer pin, whose date the registry is not asked for."""
        self.create_package_json('{"peerDependencies": {"young": "1.1.0"}}')
        self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}"))
        with patch_get(registry_publishing_a_young_version()) as mock_get:
            _update_package_jsons()
        self.assertEqual(self.exemptions(), [])
        self.assertNotIn("https://registry.npmjs.org/young", requested_urls(mock_get))

    @kills.force_none(ConfigKeys.setting, "UnreadableSettings(key, result)")
    def test_unreadable_settings_are_warned_about_and_the_cooldown_applied(self):
        """Test that settings `npm config get` does not report are warned about, and that the cooldown is applied."""
        self.create_package_json()
        failed = subprocess.CalledProcessError(cmd="", returncode=1, output="", stderr="npm error code EACCES\n")
        self.mock_run.side_effect = npm_runs(*listed_update(Mock(stdout="{}")), probes=(failed,))
        _update_package_jsons()
        self.assert_npm_called()
        self.assert_logged(
            Logger.settings_unreadable,
            location=Location(PACKAGE_JSON),
            tool="npm",
            setting="min-release-age",
            reason="npm error code EACCES",
        )

    @patch_get(registry_publishing_version_1_1())
    @patch("pathlib.Path.resolve", autospec=True, side_effect=lambda path: Path(str(path).replace("/link", "/real")))
    def test_new_version_logged_for_a_package_json_in_a_symlinked_directory(self, _resolve: Mock):
        """Test that a package.json in a symlinked directory has its version logged."""
        self.files.replace_all(self.lock_file(SCAN_ROOT / "link/app"))
        package_json = self.write_package_json(PACKAGE_RANGE, SCAN_ROOT / "link/app")
        self.mock_run.side_effect = npm_runs(*listed_update(_npm_lock(package="1.0"), _npm_lock(package="1.1")))
        _update_package_jsons()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json, 3))

    @patch_get(registry_publishing_version_1_1())
    def test_new_version_of_each_member_dependency_the_root_updated_is_logged_at_the_member(self):
        """Test that the new version of each member's dependency that npm moved when updating the root is logged."""
        for case, contents in {
            "root with dependencies": _WORKSPACE_ROOT_WITH_A_DEPENDENCY,
            "root without dependencies": WORKSPACE_ROOT_WITHOUT_DEPENDENCIES,
        }.items():
            with self.subTest(case):
                root = self.write_package_json(contents)
                members = [
                    self.write_package_json(_member_contents(name), SCAN_ROOT / directory)
                    for name, directory in _MEMBERS.values()
                ]
                before = _npm_workspace_lock(*(_npm_member(*member, package="1.0") for member in _MEMBERS.values()))
                after = _npm_workspace_lock(*(_npm_member(*member, package="1.1") for member in _MEMBERS.values()))
                self.mock_run.side_effect = npm_runs(*listed_update(before, after))
                _update_package_jsons()
                new_version = Logger.new_version
                fields = {"dependency": "package", "version": PUBLISHED_1_1}
                reports = [self.records_of(new_version, **fields, location=Location(member, 4)) for member in members]
                self.assertEqual([len(member_reports) for member_reports in reports], [1, 1])
                self.assertEqual(len(self.new_version_records()), len(members))
                self.assert_none_logged(Logger.manager_not_run, "skipped package manager", location=Location(root))

    @kills.replace(_Workspace.update, "for update in updates}", "for update in updates[:1]}")
    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.1": "broken"})))
    def test_a_members_range_is_checked_for_a_deprecation_at_the_version_the_roots_update_locks(self):
        """Test that a member's range is warned about where npm, updating the root, locks it at a deprecated version."""
        self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        name, directory = _MEMBERS["unscoped"]
        member = self.write_package_json(_member_contents(name), SCAN_ROOT / directory)
        before = _npm_workspace_lock(_npm_member(name, directory, package="1.0"))
        after = _npm_workspace_lock(_npm_member(name, directory, package="1.1"))
        self.mock_run.side_effect = npm_runs(*listed_update(before, after))
        _update_package_jsons()
        self.assert_yanked_dependency_logged("package", "1.1", Location(member, 4), Yank(yanked=True, reason="broken"))

    def test_member_is_left_to_the_run_of_its_workspace_root(self):
        """Test that npm updates a workspace root, and not again for a member, which the root's run updates."""
        root = self.write_package_json(_WORKSPACE_ROOT_WITH_A_DEPENDENCY)
        member = self.write_package_json(_member_contents("a"), SCAN_ROOT / "packages/a")
        self.mock_glob.return_value = [member, root]
        self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}"))
        _update_package_jsons()
        updated_directories = [
            kwargs["cwd"] for command, kwargs in self.mock_run.call_args_list if command[0][:2] == ("npm", "update")
        ]
        self.assertEqual(updated_directories, [SCAN_ROOT])
        self.assert_updated_by_the_workspace_root_logged(member, "npm", root)

    def test_range_of_a_workspace_member_the_root_rewrote_is_logged_at_the_member(self):
        """Test that a member's range npm rewrote when updating the root is logged at the member's package.json."""
        root = self.write_package_json(_WORKSPACE_ROOT_WITH_A_DEPENDENCY)
        name, directory = _MEMBERS["unscoped"]
        original = _member_contents(name)
        member = self.write_package_json(original, SCAN_ROOT / directory)
        self.mock_glob.return_value = [root]
        locked = _npm_workspace_lock(_npm_member(name, directory, package="1.1"))
        self.mock_run.side_effect = self.update_stub(member, original.replace("^1.0.0", "^1.1.0"), npm_unmoved(locked))
        _update_package_jsons()
        self.assert_range_rewrite_logged(manager="npm", location=Location(member, 4), **PACKAGE_REWRITE)

    @patch_get(registry_publishing_version_1_1())
    def test_new_version_of_a_member_whose_package_json_cannot_be_read_is_logged_at_the_file(self):
        """Test that an unreadable member package.json is warned about, and its new versions logged at the file."""
        root, member = PACKAGE_JSON, SCAN_ROOT / "packages/a/package.json"
        cases: dict[str, tuple[dict[Path, str], Exception]] = {
            "missing": ({}, FileNotFoundError(2, "No such file or directory", str(member))),
            "invalid JSON": ({member: UNREADABLE}, UNREADABLE_ERROR),
        }
        for case, (member_files, error) in cases.items():
            with self.subTest(case):
                self.mock_glob.return_value = [root]
                self.mock_run.side_effect = npm_runs(
                    *listed_update(
                        _npm_workspace_lock(_npm_member("a", "packages/a", package="1.0")),
                        _npm_workspace_lock(_npm_member("a", "packages/a", package="1.1")),
                    ),
                )
                self.files.replace_all(
                    {root: _WORKSPACE_ROOT_WITH_A_DEPENDENCY, **self.lock_file(SCAN_ROOT), **member_files}
                )
                _update_package_jsons()
                self.assert_unreadable_package_json_warned(member, error)
                self.assert_new_version_logged("package", PUBLISHED_1_1, Location(member))

    def test_unmoved_versions_of_workspace_members_not_logged(self):
        """Test that members without dependencies, new to the lock, or with an unreadable package.json log nothing."""
        self.write_package_json(_WORKSPACE_ROOT_WITH_A_DEPENDENCY)
        without_dependencies = _npm_member("a", "packages/a")
        unreadable = _npm_member("c", "packages/c", package="1.0")
        new = _npm_member("d", "packages/d", package="1.1")
        self.mock_run.side_effect = npm_runs(
            *listed_update(
                _npm_workspace_lock(without_dependencies, unreadable),
                _npm_workspace_lock(without_dependencies, unreadable, new),
            ),
        )
        _update_package_jsons()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()


def _npm_lock(**versions: str) -> Mock:
    """Return what `npm list` prints for a lock file holding the versions."""
    return Mock(stdout=json.dumps({"dependencies": {name: {"version": version} for name, version in versions.items()}}))


def _npm_workspace_lock(*members: dict) -> Mock:
    """Return what `npm list` prints in a workspace for a lock file holding the members' entries."""
    return Mock(stdout=json.dumps({"name": "root", "dependencies": {**member for member in members}}))


def _member_contents(name: str) -> str:
    """Return a member's package.json, named after its package, declaring the dependency `package` on line 4."""
    return f'{{\n  "name": "{name}",\n  "dependencies": {{\n    "package": "^1.0.0"\n  }}\n}}\n'


def _npm_member(name: str, directory: str, **versions: str) -> dict:
    """Return the entry npm lists for the workspace member in the directory, with its dependencies' versions.

    npm resolves the member relative to the folder holding its link, such as `node_modules/@scope` for `@scope/b`,
    and leaves the dependencies out of the entry of a member that has none.
    """
    resolved = posixpath.relpath(directory, posixpath.dirname(f"node_modules/{name}"))
    entry: dict = {"version": "1.0.0", "resolved": f"file:{resolved}"}
    if versions:
        entry["dependencies"] = {package: {"version": version} for package, version in versions.items()}
    return {name: entry}
