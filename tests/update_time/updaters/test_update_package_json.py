"""Unit tests for the package.json updater (discovery and orchestration of the node package managers)."""

import json
import os
import posixpath
import subprocess  # nosec
import unittest
from datetime import datetime
from logging import WARNING
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, cast, override
from unittest.mock import ANY, Mock, call, patch
from urllib.parse import urlparse

from mutation_time.mutation import kills
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.marker import Marker, Scope, Threshold
from update_time.domain.redundancy import Cause, bound_decides_nothing
from update_time.domain.yank import Yank
from update_time.formats.yaml import parse_last
from update_time.io.log import (
    FileContent,
    Logger,
    NotRunCause,
    ToolFailure,
    ToolTask,
    _binary_lock_reason,
    _locked_version,
    _node_managers_reason,
    _old_yarn_reason,
)
from update_time.io.process import json_output, tool_version
from update_time.lock_files.bun_lock import BunLock
from update_time.lock_files.locked_versions import yaml_lock
from update_time.lock_files.package_lock_json import PackageLock
from update_time.lock_files.pnpm_lock_yaml import PnpmLock
from update_time.lock_files.yarn_lock import _ClassicYarnLock, _is_classic, _YarnLock
from update_time.manifests.catalogs_yaml import CatalogsYaml
from update_time.manifests.npm_declaration import declaration
from update_time.manifests.package_json import PackageJson, _marker
from update_time.package_managers.node import marker_policy, npm, package_manager, yarn
from update_time.package_managers.node.bun import (
    _bun_locked_versions,
    _bunfig_sets_a_cooldown,
    _global_bunfig_sets_a_cooldown,
)
from update_time.package_managers.node.list_output import listed_dependencies
from update_time.package_managers.node.manager_choice import manager_choice
from update_time.package_managers.node.package_manager import (
    ConfiguredCooldown,
    PackageManager,
    _binary_lock_policy,
    _matches,
    _Workspace,
)
from update_time.package_managers.node.pnpm import _pnpm_projects
from update_time.package_managers.node.pnpm_workspace import _catalog_policy, update_pnpm_workspace
from update_time.package_managers.node.project_update import ProjectUpdate, _log_range_rewrites, log_updates
from update_time.primitives.command import Command
from update_time.primitives.location import Location
from update_time.primitives.timestamp import MINUTES_PER_DAY, SECONDS_PER_DAY
from update_time.updaters.update_package_json import (
    _checked_workspace_files,
    _report_undeclared_references,
    _update_package_jsons,
)

from tests.environment import patch_environ
from tests.file_mocks import FakeFiles, mock_path
from tests.http_mocks import mock_response, patch_get
from tests.process_mocks import SUBPROCESS_RUN_OPTIONS, RunAnswer
from tests.update_time.base_test_cases import ExecutablesOnPathTestCase, LoggingTestCase
from tests.update_time.fixtures import FRESH_DATE, SCAN_ROOT, STALE_DATE
from tests.update_time.io.log_fields import not_run, published_version
from tests.update_time.io.log_messages import message_of
from tests.update_time.lock_files.lock_file_contents import bun_lock_contents
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.github_answers import github_release_json
from tests.update_time.sources.npm_answers import npm_registry
from tests.update_time.sources.osv_answers import assert_osv_asked_about, no_vulnerabilities, osv

from .fixtures import ADVISORY, VULNERABILITY

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from unittest.mock import _Call  # simplint: ignore[private-import-path] # no public call type

    from update_time.formats.json import JSON
    from update_time.io.log import (
        _Fields,  # simplint: ignore[private-import-path] # annotates with it
        _FieldValue,  # simplint: ignore[private-import-path] # annotates with it
        _LogMessage,  # simplint: ignore[private-import-path] # annotates with it
    )

    from tests.process_mocks import RunStub

_NPM_COOLDOWN_OPTION: Final[str] = (
    f"--min-release-age={COOLDOWN.default}"  # the cooldown npm option Update-time adds by default
)
_PNPM_COOLDOWN_OPTION: Final[str] = f"--config.minimumReleaseAge={COOLDOWN.default * MINUTES_PER_DAY}"  # pnpm's
_BUN_COOLDOWN_OPTION: Final[str] = f"--minimum-release-age={COOLDOWN.default * SECONDS_PER_DAY}"  # bun's
_NPM_LIST: Final[Command] = Command(
    "npm", "list", "--json", "--depth=0", "--include=dev", "--silent", "--package-lock-only"
)
_PNPM_LIST: Final[Command] = Command("pnpm", "list", "--json", "--depth=0", "--lockfile-only")
_NPM_COOLDOWN_PROBE: Final[Command] = Command("npm", "config", "get", "min-release-age")


# When the registry fixture below says version 1.1 was published.
_PUBLICATION_TIME: Final[str] = "20260530T10:26:45.543Z"
_PUBLISHED_1_1: Final[str] = published_version("1.1", _PUBLICATION_TIME)


def _package_lookup_responses() -> Mock:
    """Return a `Session.get` mock for the npmjs/GitHub lookups that describe an update to version 1.1.

    After a manager reports a package updated to 1.1, Update-time resolves its changelog and push date: the npm
    registry's version document names the repository, GitHub serves its releases, and the npm registry's package
    document dates the version. Each request is answered by the URL it names, so the answers do not depend on how
    many of them the lookups' caches already hold.
    """

    def serve(url: str, **_kwargs: object) -> Mock:
        parsed = urlparse(url)
        if parsed.hostname == "registry.npmjs.org":
            if parsed.path.count("/") > 1:
                return mock_response({"repository": {"url": "https://github.com/package/1.1"}})
            return mock_response({"time": {"1.1": _PUBLICATION_TIME}})
        if parsed.path.endswith("/releases"):
            return mock_response([github_release_json("v1.1", body="Changelog")])
        unexpected = f"No answer for a request for {url}"
        raise AssertionError(unexpected)

    return Mock(side_effect=serve)


# Workspace members by case: each package's name and its directory relative to the workspace root.
_MEMBERS: Final[MappingProxyType[str, tuple[str, ...]]] = MappingProxyType(
    {"unscoped": ("a", "packages/a"), "scoped": ("@scope/b", "packages/b")}
)


# A workspace root's package.json, declaring its members under `packages/` and a dependency of its own.
_WORKSPACE_ROOT_WITH_A_DEPENDENCY: Final[str] = (
    '{\n  "workspaces": ["packages/*"],\n  "dependencies": {\n    "is-number": "^7.0.0"\n  }\n}\n'
)

# A workspace root's package.json that declares its members under `packages/`, but does not declare a dependency.
_WORKSPACE_ROOT_WITHOUT_DEPENDENCIES: Final[str] = '{\n  "workspaces": ["packages/*"]\n}\n'


_YARN_INFO: Final[Command] = Command("yarn", "info", "--all", "--json")
# The update that yarn runs for a lock recording the package `package`.
_YARN_UP: Final[Command] = Command("yarn", "up", "-R", "--mode=update-lockfile", "package")
_YARN_CONFIG: Final[Command] = Command("yarn", "config", "--json")
_YARN_VERSION: Final[Command] = Command("yarn", "--version")
# The variable that sets yarn's cooldown, at the run's default cooldown.
_YARN_GATE: Final[MappingProxyType[str, str]] = MappingProxyType(
    {"YARN_NPM_MINIMAL_AGE_GATE": str(COOLDOWN.default * MINUTES_PER_DAY)}
)
# The variables Update-time adds to the environment of every yarn command.
_YARN_ENVIRONMENT: Final[MappingProxyType[str, str]] = MappingProxyType({"NO_COLOR": "1"})


# What `yarn --version` prints where modern yarn runs.
_MODERN_YARN_VERSION: Final[Mock] = Mock(stdout="4.18.1\n")


def _registry_without_deprecations() -> Mock:
    """Return a `Session.get` mock answering the npm registry with a document that does not deprecate any version."""
    return Mock(return_value=npm_registry({}))


def _registry_publishing_version_1_1() -> Mock:
    """Return a `Session.get` mock answering every request with an npm registry document publishing version 1.1."""
    return Mock(return_value=npm_registry({"1.1": _PUBLICATION_TIME}))


# A package.json section declaring a git dependency: the package manager runs for it, and the checks pass it over.
_GIT_DEPENDENCY: Final[dict[str, dict[str, str]]] = {
    "devDependencies": {"bats": "git+https://github.com/calj/bats.git"}
}

# A package.json pinning left-pad to version 1.3.0, on line 4.
_LEFT_PAD_PINNED: Final[str] = '{\n  "name": "app",\n  "dependencies": {\n    "left-pad": "1.3.0"\n  }\n}\n'

# A package.json naming pnpm as its package manager, and declaring clipboard with the range ^2.0.11, on line 4.
_PNPM_CLIPBOARD: Final[str] = (
    '{\n  "packageManager": "pnpm@9.15.0",\n  "dependencies": {\n    "clipboard": "^2.0.11"\n  }\n}\n'
)

# A package.json declaring package with the range ^1.0.0, on line 3.
_PACKAGE_RANGE: Final[str] = '{\n  "dependencies": {\n    "package": "^1.0.0"\n  }\n}\n'

# A package.json declaring minimatch with the range ^3.1.2, on line 3.
_MINIMATCH_RANGE: Final[str] = '{\n  "dependencies": {\n    "minimatch": "^3.1.2"\n  }\n}\n'

# The fields npm's rewrite of minimatch's range to ^3.1.5 is logged with, where the lock file held 3.1.5 already.
_MINIMATCH_REWRITE: Final[dict[str, str]] = {
    "dependency": "minimatch",
    "range": "^3.1.2",
    "new_range": "^3.1.5",
    "version": "3.1.5",
}

# What a package.json holds that cannot be read, and the error reading it raises.
_UNREADABLE: Final[str] = "{"
_UNREADABLE_ERROR: Final[json.JSONDecodeError] = json.JSONDecodeError(
    "Expecting property name enclosed in double quotes", _UNREADABLE, 1
)
# The error reading a package.json raises whose JSON is not an object, such as `[]`.
_NOT_AN_OBJECT_ERROR: Final[ValueError] = ValueError("the JSON is not an object")


class _PatchedScanTestCase(unittest.TestCase):
    """Base for the tests that scan package.json files, with the walk of the scan and the commands it runs patched."""

    working_directory: ClassVar[Path] = SCAN_ROOT
    run_side_effect: ClassVar[type[Exception] | None] = None

    @override
    def setUp(self) -> None:
        """Start each test with the walk of the scan from the working directory, and the commands, patched."""
        super().setUp()
        self.enterContext(patch("pathlib.Path.cwd", Mock(return_value=self.working_directory)))
        self.mock_glob = self.enterContext(patch("pathlib.Path.rglob", new_callable=_package_json_walk))
        self.mock_run = self.enterContext(patch("subprocess.run", side_effect=self.run_side_effect))


def _package_json_walk() -> Mock:
    """Return a walk that finds the paths its return value holds where it looks for package.json files, else none."""
    walk = Mock(return_value=[])
    walk.side_effect = lambda pattern, **_kwargs: walk.return_value if pattern == "package.json" else []
    return walk


class _CheckedPackageJsonTestCase(_PatchedScanTestCase):
    """Base for the tests that check the dependencies the scan finds, against registry answers the test sets."""

    @override
    def setUp(self) -> None:
        """Start each test with the registry patched, and OSV answering without an advisory."""
        super().setUp()
        self.enterContext(no_vulnerabilities())
        self.get = self.enterContext(patch_get())


class PackageLookupResponsesTest(unittest.TestCase):
    """Unit tests for the registry and GitHub answers the tests that log a new version are given."""

    def test_each_lookup_gets_the_answer_for_the_url_it_names(self):
        """Test that each lookup gets the answer for its URL, whichever lookups a cache spared before it."""
        get = _package_lookup_responses()
        urls = [
            "https://registry.npmjs.org/package/1.1",
            "https://api.github.com/repos/package/1.1/releases",
            "https://registry.npmjs.org/package",
        ]
        in_order = [get(url).json() for url in urls]
        self.assertEqual([get(url).json() for url in reversed(urls)], in_order[::-1])
        self.assertEqual(len({json.dumps(answer) for answer in in_order}), len(urls))

    def test_a_lookup_without_an_answer_fails_the_test(self):
        """Test that a request for a URL the lookups make none of fails, rather than getting another URL's answer."""
        with self.assertRaises(AssertionError):
            _package_lookup_responses()("https://api.github.com/repos/package/1.1/commits")


class _PackageJsonFilesTestCase(ExecutablesOnPathTestCase):
    """Base for the tests that read and write package.json files in a file system in memory."""

    lock_file_name: ClassVar[str]

    @override
    def setUp(self) -> None:
        """Start each test with a file system in memory holding the lock file of a project in the root directory."""
        super().setUp()
        self.files = FakeFiles(self.lock_file(SCAN_ROOT))
        self.enterContext(self.files.patched())

    def lock_file(self, directory: Path) -> dict[Path, str]:
        """Return the lock file of the package manager under test in the directory, as a file system holds it."""
        return {directory / self.lock_file_name: ""}

    def write_package_json(self, contents: str, directory: Path = SCAN_ROOT) -> Path:
        """Write a package.json with the contents in the directory, where the walk finds it, and return its path."""
        path = directory / "package.json"
        self.files[path] = contents
        if path not in (walked := cast("Mock", Path.rglob).return_value):
            walked.append(path)
        return path

    def assert_range_rewrite_logged(self, **fields: _FieldValue) -> None:
        """Assert that the rewrite of a range was the only record logged at its level, with the given fields."""
        self.assert_logged(message_of(Logger.range_rewrite), **_range_rewrite(**fields))

    def assert_unreadable_package_json_warned(self, path: Path, error: Exception = _UNREADABLE_ERROR) -> None:
        """Assert that a warning about the unreadable package.json was the only one logged, with the error."""
        self.assert_unreadable_file_logged(path, FileContent.DEPENDENCY_LINES, error)

    def assert_no_range_rewrite_logged(self) -> None:
        """Assert that no rewrite of a range was logged."""
        self.assert_none_logged(message_of(Logger.range_rewrite), "range rewrite")

    def update_stub(self, path: Path, saved: str, results: list) -> RunStub:
        """Return a `subprocess.run` stub that answers with the results and saves the file on an update."""
        answers = iter(results)

        def run(command: Command, **_kwargs: object) -> Mock:
            """Answer the next run, raising an error as the run's answer, and save the file on an update."""
            if command[1] == "update":
                self.files[path] = saved
            if isinstance(answer := next(answers), BaseException):
                raise answer
            return answer

        return run


def _range_rewrite(**fields: _FieldValue) -> _Fields:
    """Return the fields of the report that a range was rewritten, wording the version the lock file held as it does."""
    version = cast("str", fields.pop("version", ""))  # Popped first, so the fields below no longer hold it
    return {**fields, "locked": _locked_version(version)}


class _UpdatedPackageJsonTestCase(_PatchedScanTestCase, _PackageJsonFilesTestCase):
    """Base for the tests of a package manager updating the package.json files that the walk of the scan finds."""

    @override
    def setUp(self) -> None:
        """Start each test with the staleness check switched off: it makes registry requests of its own.

        `StaleDependencyTest` covers the staleness check.
        """
        super().setUp()
        self.enterContext(staleness_disabled())


class UpdateNpmPackageJsonTest(_UpdatedPackageJsonTestCase):
    """Unit tests for updating an npm-managed package.json."""

    lock_file_name = "package-lock.json"

    def test_npm_runs_for_peer_dependencies_alone(self):
        """Test that npm runs for a package.json that declares peer dependencies alone."""
        self.create_package_json('{"peerDependencies": {"is-number": "^7.0.0"}}')
        self.mock_run.side_effect = _npm_runs(*_npm_no_update())
        _update_package_jsons()
        self.assert_npm_called()

    def create_package_json(self, contents: str = json.dumps(_GIT_DEPENDENCY)) -> Path:
        """Create a package.json in the root directory."""
        return self.write_package_json(contents)

    def assert_npm_called(self, *, cooldown: bool = True, directory: Path = SCAN_ROOT) -> None:
        """Assert npm list, update, and list were called in the directory (with the cooldown option when expected)."""
        cooldown_option = [_NPM_COOLDOWN_OPTION] if cooldown else []
        _assert_manager_called(
            self.mock_run,
            _NPM_LIST,
            Command("npm", "update", "--save", "--include=dev", "--silent", *cooldown_option),
            directory,
        )

    @kills.replace(
        npm,
        "(PACKAGE_LOCK, SHRINKWRAP)",
        "(PACKAGE_LOCK,)",
        "a project that an npm-shrinkwrap.json locks is left as it is, as if it did not have a lock file",
    )
    def test_npm_runs_for_a_project_locked_by_a_shrinkwrap_file(self):
        """Test that npm runs for a project whose workspace root holds an npm-shrinkwrap.json as its lock file."""
        self.files.replace_all({SCAN_ROOT / "npm-shrinkwrap.json": ""})
        self.create_package_json()
        self.mock_run.side_effect = _npm_runs(*_npm_no_update())
        _update_package_jsons()
        self.assert_npm_called()

    def test_nearest_directory_naming_a_manager_decides(self):
        """Test that a package.json naming npm, or one in a directory between, wins over a pnpm workspace above."""
        npm_project = json.dumps({"packageManager": "npm@11.0.0", **_GIT_DEPENDENCY})
        cases = {
            "the package.json's own field": {SCAN_ROOT / "a/b/package.json": npm_project},
            "a package.json in a directory between": {
                SCAN_ROOT / "a/package.json": npm_project,
                SCAN_ROOT / "a/b/package.json": json.dumps(_GIT_DEPENDENCY),
            },
        }
        for case, files in cases.items():
            with self.subTest(case):
                # Without a lock in a/b, the walk up has to reach the field that names npm:
                self.files.replace_all({SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - a/b\n", **files})
                self.mock_glob.return_value = [package_json := SCAN_ROOT / "a/b/package.json"]
                self.mock_run.side_effect = []
                _update_package_jsons()
                self.assert_logged_among_others(
                    message_of(Logger.manager_not_run),
                    location=Location(package_json),
                    **not_run("npm", NotRunCause.NO_LOCK_FILE, SCAN_ROOT / "a/b/package-lock.json"),
                )

    def test_npm_lock_beside_the_package_json_wins_over_a_pnpm_workspace_above(self):
        """Test that npm runs for a package.json beside an npm lock, below a pnpm workspace that would include it."""
        workspace_file = {SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - a/b\n"}
        self.files.replace_all({**workspace_file, **self.lock_file(SCAN_ROOT / "a/b")})
        self.write_package_json(json.dumps(_GIT_DEPENDENCY), SCAN_ROOT / "a/b")
        self.mock_run.side_effect = _npm_runs(*_npm_no_update())
        _update_package_jsons()
        self.assert_npm_called(directory=SCAN_ROOT / "a/b")

    def test_invalid_package_json_above_is_warned_about_and_passed_over(self):
        """Test that a package.json above that does not parse is warned about, and passed over."""
        cases = {"invalid JSON": (_UNREADABLE, _UNREADABLE_ERROR), "not an object": ("[]", _NOT_AN_OBJECT_ERROR)}
        for case, (contents, error) in cases.items():
            with self.subTest(case):
                self.run_below_package_json(contents)
                self.assert_unreadable_file_logged(SCAN_ROOT / "package.json", FileContent.PACKAGE_MANAGER, error)

    def run_below_package_json(self, contents: str) -> None:
        """Run on a project in /a without a lock, below a /package.json holding the contents, and assert npm is chosen.

        A lock in /a would name the manager there, so the walk up would not reach the package.json above.
        """
        self.files.replace_all({SCAN_ROOT / "package.json": contents})
        package_json = self.write_package_json(json.dumps(_GIT_DEPENDENCY), SCAN_ROOT / "a")
        self.mock_run.side_effect = [Mock(stdout="/a\n")]
        _update_package_jsons()
        self.assert_logged_among_others(
            message_of(Logger.manager_not_run),
            location=Location(package_json),
            **not_run("npm", NotRunCause.NO_LOCK_FILE, SCAN_ROOT / "a/package-lock.json"),
        )

    @kills.replace(
        _update_package_jsons,
        "_LOG.path(package_json)\n"
        "        if (file := PackageJson.readable(package_json, _UNREADABLE_PACKAGE_JSON)) is None:\n"
        "            continue",
        "if (file := PackageJson.readable(package_json, _UNREADABLE_PACKAGE_JSON)) is None:\n"
        "            continue\n"
        "        _LOG.path(package_json)",
        "a package.json that does not parse is warned about without being logged as checked first",
    )
    def test_package_json_that_does_not_parse_is_warned_about_and_passed_over(self):
        """Test that a package.json that does not parse is logged as checked and warned about, and the others update."""
        self.write_package_json(json.dumps(_GIT_DEPENDENCY))
        fixture = self.write_package_json(_UNREADABLE, SCAN_ROOT / "fixtures")
        self.mock_run.side_effect = _npm_runs(*_npm_no_update())
        _update_package_jsons()
        self.assert_npm_called()
        self.assert_unreadable_package_json_warned(fixture, _UNREADABLE_ERROR)
        self.assert_path_logged_first(fixture)

    def test_package_json_above_naming_no_manager_string_is_passed_over(self):
        """Test that a package.json above whose `packageManager` is a number is passed over silently."""
        self.run_below_package_json('{"packageManager": 9}')
        self.assert_no_warnings_logged()

    @patch_get(_package_lookup_responses())
    def test_update(self):
        """Test that a version the update moved in the lock file is logged, and package.json is kept as npm saved it."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = _npm_runs(_npm_lock(package="1.0"), Mock(stdout=""), _npm_lock(package="1.1"))
        _update_package_jsons()
        self.assertEqual(self.files[package_json], json.dumps(_GIT_DEPENDENCY))
        self.assert_npm_called()
        self.assert_path_logged(package_json)
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json), changes="Changelog")
        self.assert_no_warnings_logged()

    @kills.replace(
        ProjectUpdate.log_moved_versions,
        "SOURCE.dependency_version(name, new_version)",
        "SOURCE.dependency_version(package, new_version)",
        "Update-time looks up an alias's changelog and date under the alias, which the registry does not serve",
    )
    def test_an_alias_is_reported_at_its_line_as_the_package_it_aliases(self):
        """Test that an alias's moved version is logged at its line for the package it aliases, looked up as that."""
        package_json = self.create_package_json('{\n  "dependencies": {\n    "baz": "npm:package@^1.0.0"\n  }\n}\n')
        self.mock_run.side_effect = _npm_runs(_npm_lock(baz="1.0"), Mock(stdout=""), _npm_lock(baz="1.1"))
        with patch_get(_package_lookup_responses()) as get:
            _update_package_jsons()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")
        urls = [each.args[0] for each in get.call_args_list]
        self.assertIn("https://registry.npmjs.org/package/1.1", urls)
        self.assertEqual([url for url in urls if "baz" in url], [])

    @patch_get(_package_lookup_responses())
    def test_new_version_alone_is_logged_at_the_line_declaring_the_dependency(self):
        """Test that the new version alone is logged at the line declaring the dependency, whose range npm rewrote."""
        package_json = self.create_package_json(_PACKAGE_RANGE)
        runs = _npm_runs(_npm_lock(package="1.0"), Mock(stdout=""), _npm_lock(package="1.1"))
        self.mock_run.side_effect = self.update_stub(package_json, _PACKAGE_RANGE.replace("^1.0.0", "^1.1.0"), runs)
        _update_package_jsons()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")

    @kills.replace(
        json_output,
        "except ValueError as error:",
        "except OSError as error:",
        "a command printing output that is not JSON stops the run",
        case="output that is not JSON",
        raises=(
            "json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
        ),
    )
    @kills.replace(
        listed_dependencies,
        "raise ValueError(not_objects)",
        "return {}",
        "an npm list output whose dependencies are not objects reads as one without dependencies",
        case="dependencies that are not an object",
    )
    def test_an_unreadable_listing_is_warned_about_and_the_update_reports_no_version(self):
        """Test that unreadable npm list output is warned about, and that npm updates without a version logged."""
        not_objects = "its dependencies are not objects"
        cases = {
            "output that is not JSON": (_UNREADABLE, str(_UNREADABLE_ERROR)),
            "dependencies that are not an object": ('{"dependencies": []}', not_objects),
        }
        for case, (listing, error) in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                package_json = self.create_package_json(_PACKAGE_RANGE)
                runs = _npm_runs(Mock(stdout=listing), Mock(stdout=""), _npm_lock(package="1.1"))
                saved = _PACKAGE_RANGE.replace("^1.0.0", "^1.1.0")
                self.mock_run.side_effect = self.update_stub(package_json, saved, runs)
                _update_package_jsons()
                self.assert_logged(message_of(Logger.command_output_unreadable), command=_NPM_LIST, error=error)
                self.assert_npm_called()
                self.assert_no_new_version_logged()

    @kills.replace(
        ProjectUpdate.log_moved_versions,
        "_LOG.version_moved_back(manager, reference, new_version)",
        "_LOG.version_moved_back(manager, moved[0], new_version)",
        "a version moved back is reported at the first line declaring it alone",
    )
    @patch_get()
    def test_version_moved_back_is_logged_as_moved_back_at_each_line_declaring_the_dependency(self, get: Mock):
        """Test that a locked version npm moved back is logged as moved back, without a changelog or a range rewrite."""
        original = _declared_twice("package", "^1.1.0")
        package_json = self.create_package_json(original)
        runs = _npm_runs(_npm_lock(package="1.1"), Mock(stdout=""), _npm_lock(package="1.0"))
        self.mock_run.side_effect = self.update_stub(package_json, original.replace("^1.1.0", "^1.0.0"), runs)
        _update_package_jsons()
        self.assert_moved_back_logged(
            "npm", "package", "1.1", "1.0", Location(package_json, 3), Location(package_json, 6)
        )
        get.assert_not_called()

    @patch_get(_package_lookup_responses())
    def test_version_moved_back_from_a_pre_release_is_logged_as_moved_back(self):
        """Test that npm moving a pre-release back to an older release is logged as moved back, ordered as semver."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = _npm_runs(
            _npm_lock(package="15.0.0-canary.5"), Mock(stdout=""), _npm_lock(package="14.2.3")
        )
        _update_package_jsons()
        self.assert_moved_back_logged("npm", "package", "15.0.0-canary.5", "14.2.3", Location(package_json))

    @patch_get(_package_lookup_responses())
    def test_new_version_is_logged_at_each_line_declaring_the_dependency(self):
        """Test that a dependency two sections declare has its new version logged at each of those lines."""
        package_json = self.create_package_json(_declared_twice("package", "^1.0.0"))
        self.mock_run.side_effect = _npm_runs(_npm_lock(package="1.0"), Mock(stdout=""), _npm_lock(package="1.1"))
        _update_package_jsons()
        self.assert_new_version_logged_among_others("package", _PUBLISHED_1_1, Location(package_json, 3), changes=ANY)
        self.assert_new_version_logged_among_others("package", _PUBLISHED_1_1, Location(package_json, 6), ANY)

    @patch_get(_package_lookup_responses())
    def test_new_version_of_a_dependency_the_manifest_declares_without_a_registry_spec(self):
        """Test that a new version for a dependency that resolves to no registry release is logged at the file."""
        contents = '{\n  "dependencies": {\n    "package": "git+https://github.com/org/package.git"\n  }\n}\n'
        package_json = self.create_package_json(contents)
        self.mock_run.side_effect = _npm_runs(_npm_lock(package="1.0"), Mock(stdout=""), _npm_lock(package="1.1"))
        _update_package_jsons()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json), changes="Changelog")

    def test_manifest_kept_as_npm_saved_it_when_no_version_moved(self):
        """Test that the specs npm saved, such as a git URL in the github: shorthand, are kept and not logged."""
        original = '{\n  "devDependencies": {\n    "bats": "git+https://github.com/calj/bats.git"\n  }\n}\n'
        package_json = self.create_package_json(original)
        saved = original.replace("git+https://github.com/calj/bats.git", "github:calj/bats")
        self.mock_run.side_effect = self.update_stub(package_json, saved, _npm_unmoved(_npm_lock(bats="1.0.0")))
        _update_package_jsons()
        self.assertEqual(self.files[package_json], saved)
        self.assert_npm_called()
        self.assert_path_logged(package_json)
        self.assert_no_new_version_logged()
        self.assert_no_range_rewrite_logged()
        self.assert_no_warnings_logged()

    def test_range_rewrite_is_logged_at_each_line_declaring_the_dependency(self):
        """Test that a dependency two sections declare has the rewrite of its range logged at each of those lines."""
        original = _declared_twice("minimatch", "^3.1.2")
        package_json = self.create_package_json(original)
        locked = _npm_lock(minimatch="3.1.5")
        saved = original.replace("^3.1.2", "^3.1.5")
        self.mock_run.side_effect = self.update_stub(package_json, saved, _npm_unmoved(locked))
        _update_package_jsons()
        fields = _range_rewrite(manager="npm", **_MINIMATCH_REWRITE)
        message = message_of(Logger.range_rewrite)
        self.assert_logged_among_others(message, location=Location(package_json, 3), **fields)
        self.assert_logged_among_others(message, location=Location(package_json, 6), **fields)

    @kills.replace(
        _log_range_rewrites,
        "range_before.current_version == range_after.current_version",
        "range_before == range_after",
        "a range npm only moved to another line by sorting the keys is logged as rewritten",
    )
    def test_range_npm_only_moved_by_sorting_the_keys_is_not_logged(self):
        """Test that a range npm moved to another line by sorting the keys is not logged, beside one it rewrote."""
        original = '{\n  "dependencies": {\n    "minimatch": "^3.1.2",\n    "ansi-regex": "^5.0.1"\n  }\n}\n'
        package_json = self.create_package_json(original)
        locked = _npm_lock(minimatch="3.1.5", **{"ansi-regex": "5.0.1"})
        saved = '{\n  "dependencies": {\n    "ansi-regex": "^5.0.1",\n    "minimatch": "^3.1.5"\n  }\n}\n'
        self.mock_run.side_effect = self.update_stub(package_json, saved, _npm_unmoved(locked))
        _update_package_jsons()
        self.assert_range_rewrite_logged(manager="npm", location=Location(package_json, 4), **_MINIMATCH_REWRITE)

    def test_range_rewrite_says_the_lock_file_did_not_record_a_version_before(self):
        """Test that a range npm rewrote says so, where the lock file did not record a version before the update."""
        original = '{\n  "dependencies": {\n    "minimatch": "^3.0.0"\n  }\n}\n'
        package_json = self.create_package_json(original)
        runs = _npm_runs(_npm_lock(), Mock(stdout=""), _npm_lock(minimatch="3.1.5"))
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
        runs = _npm_runs(_npm_lock(minimatch="3.1.5"), Mock(stdout=""), failed_listing)
        self.mock_run.side_effect = self.update_stub(package_json, saved, runs)
        _update_package_jsons()
        self.assertEqual(self.files[package_json], saved)
        self.assert_command_stderr_logged(stderr="npm error EJSONPARSE")
        self.assert_no_range_rewrite_logged()

    def test_package_json_unreadable_after_the_update_is_warned_about_and_logs_no_range(self):
        """Test that a package.json npm left unreadable is warned about, and that its ranges are not logged."""
        package_json = self.create_package_json(_MINIMATCH_RANGE)
        self.mock_run.side_effect = self.update_stub(
            package_json, _UNREADABLE, _npm_unmoved(_npm_lock(minimatch="3.1.5"))
        )
        _update_package_jsons()
        self.assert_unreadable_package_json_warned(package_json)
        self.assert_no_range_rewrite_logged()

    @patch_get(_registry_publishing_version_1_1())
    def test_package_json_unreadable_after_the_update_is_warned_about_once_while_a_version_moved(self):
        """Test that a package.json npm left unreadable is warned about once, and its new version logged at the file."""
        package_json = self.create_package_json(_PACKAGE_RANGE)
        runs = _npm_runs(_npm_lock(package="1.0"), Mock(stdout=""), _npm_lock(package="1.1"))
        self.mock_run.side_effect = self.update_stub(package_json, _UNREADABLE, runs)
        _update_package_jsons()
        self.assert_unreadable_package_json_warned(package_json)
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json))

    @kills.replace(
        _Workspace.update,
        "ToolFailure.FAILED)\n            return package_json",
        "ToolFailure.FAILED)",
        "a failed update lists the lock again, a run that can only show what the first listing showed",
    )
    def test_failed_update_logs_its_failure_and_no_new_version(self):
        """Test that a failed update is logged, and that the run neither lists the lock again nor logs a new version."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = _npm_runs(
            _npm_lock(package="1.0"),
            subprocess.CalledProcessError(cmd="", returncode=1, output="", stderr="npm error network"),
            _npm_lock(package="1.0"),
        )
        _update_package_jsons()
        self.assertEqual([run.args[0] for run in self.mock_run.call_args_list].count(_NPM_LIST), 1)
        self.assertEqual(self.files[package_json], json.dumps(_GIT_DEPENDENCY))
        self.assert_command_stderr_logged(stderr="npm error network")
        self.assert_dependencies_not_updated_logged(package_json, "npm")

    @kills.replace(
        ConfiguredCooldown.setting,
        "return key",
        "return self.keys[0]",
        "a project whose npm config sets before is said to set min-release-age",
    )
    def test_project_cooldown_respected_and_named(self):
        """Test that no cooldown option is added where the project's npm config sets `before`, and that it is named."""
        package_json = self.create_package_json()
        probes = [Mock(stdout="null\n"), Mock(stdout="2026-11-01\n")]  # min-release-age is unset, before is set
        self.mock_run.side_effect = [*probes, *_npm_no_update()]
        _update_package_jsons()
        self.assert_npm_called(cooldown=False)
        self.assert_project_cooldown_logged(package_json, "npm before")
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    def test_cooldown_applied_when_npm_config_get_fails(self):
        """Test that the cooldown option is added when `npm config get` fails, as it does inside a workspace member."""
        self.create_package_json()
        failed = subprocess.CalledProcessError(cmd="", returncode=1, output="", stderr="npm error code ENOWORKSPACES")
        self.mock_run.side_effect = [failed, failed, *_npm_no_update()]
        _update_package_jsons()
        self.assert_npm_called()

    @patch_get(_registry_publishing_version_1_1())
    @patch("pathlib.Path.resolve", autospec=True, side_effect=lambda path: Path(str(path).replace("/link", "/real")))
    def test_new_version_logged_for_a_package_json_in_a_symlinked_directory(self, _resolve: Mock):
        """Test that a package.json in a symlinked directory has its version logged."""
        self.files.replace_all(self.lock_file(SCAN_ROOT / "link/app"))
        package_json = self.write_package_json(_PACKAGE_RANGE, SCAN_ROOT / "link/app")
        self.mock_run.side_effect = _npm_runs(_npm_lock(package="1.0"), Mock(stdout=""), _npm_lock(package="1.1"))
        _update_package_jsons()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json, 3))

    @patch_get(_registry_publishing_version_1_1())
    def test_new_version_of_each_member_dependency_the_root_updated_is_logged_at_the_member(self):
        """Test that the new version of each member's dependency that npm moved when updating the root is logged."""
        roots = {
            "root with dependencies": _WORKSPACE_ROOT_WITH_A_DEPENDENCY,
            "root without dependencies": _WORKSPACE_ROOT_WITHOUT_DEPENDENCIES,
        }
        for case, contents in roots.items():
            with self.subTest(case):
                self.write_package_json(contents)
                members = [
                    self.write_package_json(_member_contents(name), SCAN_ROOT / directory)
                    for name, directory in _MEMBERS.values()
                ]
                before = _npm_workspace_lock(*(_npm_member(*member, package="1.0") for member in _MEMBERS.values()))
                after = _npm_workspace_lock(*(_npm_member(*member, package="1.1") for member in _MEMBERS.values()))
                self.mock_run.side_effect = _npm_runs(before, Mock(stdout=""), after)
                _update_package_jsons()
                new_version = message_of(Logger.new_version)
                fields = {"dependency": "package", "version": _PUBLISHED_1_1}
                reports = [self.records_of(new_version, **fields, location=Location(member, 4)) for member in members]
                self.assertEqual([len(member_reports) for member_reports in reports], [1, 1])
                self.assertEqual(len(self.new_version_records()), len(members))
                self.assert_none_logged(message_of(Logger.manager_not_run), "skipped package manager")

    def test_member_is_left_to_the_run_of_its_workspace_root(self):
        """Test that npm updates a workspace root, and not again for a member, which the root's run updates."""
        root = self.write_package_json(_WORKSPACE_ROOT_WITH_A_DEPENDENCY)
        member = self.write_package_json(_member_contents("a"), SCAN_ROOT / "packages/a")
        self.mock_glob.return_value = [member, root]
        self.mock_run.side_effect = _npm_runs(*_npm_no_update())
        _update_package_jsons()
        updated_directories = [
            kwargs["cwd"] for command, kwargs in self.mock_run.call_args_list if command[0][:2] == ("npm", "update")
        ]
        self.assertEqual(updated_directories, [SCAN_ROOT])
        self.assert_logged_among_others(
            message_of(Logger.updated_by_the_workspace_root),
            location=Location(member),
            manager="npm",
            root=Location(root),
        )

    def test_range_of_a_workspace_member_the_root_rewrote_is_logged_at_the_member(self):
        """Test that a member's range npm rewrote when updating the root is logged at the member's package.json."""
        root = self.write_package_json(_WORKSPACE_ROOT_WITH_A_DEPENDENCY)
        name, directory = _MEMBERS["unscoped"]
        original = _member_contents(name)
        member = self.write_package_json(original, SCAN_ROOT / directory)
        self.mock_glob.return_value = [root]
        locked = _npm_workspace_lock(_npm_member(name, directory, package="1.1"))
        self.mock_run.side_effect = self.update_stub(member, original.replace("^1.0.0", "^1.1.0"), _npm_unmoved(locked))
        _update_package_jsons()
        self.assert_range_rewrite_logged(
            manager="npm",
            dependency="package",
            location=Location(member, 4),
            range="^1.0.0",
            new_range="^1.1.0",
            version="1.1",
        )

    @patch_get(_registry_publishing_version_1_1())
    def test_new_version_of_a_member_whose_package_json_cannot_be_read_is_logged_at_the_file(self):
        """Test that an unreadable member package.json is warned about, and its new versions logged at the file."""
        root, member = SCAN_ROOT / "package.json", SCAN_ROOT / "packages/a/package.json"
        cases: dict[str, tuple[dict[Path, str], Exception]] = {
            "missing": ({}, FileNotFoundError(2, "No such file or directory", str(member))),
            "invalid JSON": ({member: _UNREADABLE}, _UNREADABLE_ERROR),
        }
        for case, (member_files, error) in cases.items():
            with self.subTest(case):
                self.mock_glob.return_value = [root]
                self.mock_run.side_effect = _npm_runs(
                    _npm_workspace_lock(_npm_member("a", "packages/a", package="1.0")),
                    Mock(stdout=""),
                    _npm_workspace_lock(_npm_member("a", "packages/a", package="1.1")),
                )
                self.files.replace_all(
                    {root: _WORKSPACE_ROOT_WITH_A_DEPENDENCY, **self.lock_file(SCAN_ROOT), **member_files}
                )
                _update_package_jsons()
                self.assert_unreadable_package_json_warned(member, error)
                self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(member))

    def test_unmoved_versions_of_workspace_members_not_logged(self):
        """Test that members without dependencies, new to the lock, or with an unreadable package.json log nothing."""
        self.write_package_json(_WORKSPACE_ROOT_WITH_A_DEPENDENCY)
        without_dependencies = _npm_member("a", "packages/a")
        unreadable = _npm_member("c", "packages/c", package="1.0")
        new = _npm_member("d", "packages/d", package="1.1")
        self.mock_run.side_effect = _npm_runs(
            _npm_workspace_lock(without_dependencies, unreadable),
            Mock(stdout=""),
            _npm_workspace_lock(without_dependencies, unreadable, new),
        )
        _update_package_jsons()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()


def _npm_runs(*results: RunAnswer) -> list[RunAnswer]:
    """Prepend the two `npm config get` cooldown probes (both unset) to the npm command results."""
    unset = Mock(stdout="null\n")  # what `npm config get <cooldown key>` prints when the key is not set
    return [unset, unset, *results]


def _npm_no_update() -> list:
    """Return what npm prints when the update moves nothing: an empty listing, the update, and the listing again."""
    return [Mock(stdout="{}"), Mock(stdout=""), Mock(stdout="{}")]


def _assert_manager_called(mock_run: Mock, locked: Command, update: Command, directory: Path) -> None:
    """Assert the manager listed the locked versions, updated, and listed them again, each in the directory."""
    run_kwargs = {**SUBPROCESS_RUN_OPTIONS, "cwd": directory}
    mock_run.assert_has_calls((call(locked, **run_kwargs), call(update, **run_kwargs), call(locked, **run_kwargs)))


def _npm_lock(**versions: str) -> Mock:
    """Return what `npm list` prints for a lock file holding the versions."""
    return Mock(stdout=json.dumps({"dependencies": {name: {"version": version} for name, version in versions.items()}}))


def _declared_twice(name: str, spec: str, dev_spec: str | None = None) -> str:
    """Return a package.json declaring the dependency under both `dependencies` and `devDependencies`."""
    return f"{json.dumps({'dependencies': {name: spec}, 'devDependencies': {name: dev_spec or spec}}, indent=2)}\n"


def _npm_unmoved(locked: Mock) -> list:
    """Return the npm runs of an update that leaves the lock file's versions as the listing holds them."""
    return _npm_runs(locked, Mock(stdout=""), locked)


def _member_contents(name: str) -> str:
    """Return a member's package.json, named after its package, declaring the dependency `package` on line 4."""
    return f'{{\n  "name": "{name}",\n  "dependencies": {{\n    "package": "^1.0.0"\n  }}\n}}\n'


def _npm_workspace_lock(*members: dict) -> Mock:
    """Return what `npm list` prints in a workspace for a lock file holding the members' entries."""
    entries = {name: entry for member in members for name, entry in member.items()}
    return Mock(stdout=json.dumps({"name": "root", "dependencies": entries}))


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


class UpdatePnpmPackageJsonTest(_UpdatedPackageJsonTestCase):
    """Unit tests for updating a pnpm-managed package.json (detected via the corepack `packageManager` field)."""

    lock_file_name = "pnpm-lock.yaml"

    @patch_get(_package_lookup_responses())
    def test_update(self):
        """Test that a dev dependency the update moved in the lock file is logged, using pnpm's list JSON shape."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = _pnpm_runs(
            _pnpm_lock("devDependencies", package="1.0"), Mock(stdout=""), _pnpm_lock("devDependencies", package="1.1")
        )
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_path_logged(package_json)
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json), changes="Changelog")
        self.assert_no_warnings_logged()

    def create_package_json(
        self, contents: str = json.dumps({"packageManager": "pnpm@9.15.0", **_GIT_DEPENDENCY})
    ) -> Path:
        """Create a package.json in the root directory, declaring pnpm as its package manager."""
        return self.write_package_json(contents)

    def assert_pnpm_called(self, *, cooldown: bool = True, directory: Path = SCAN_ROOT) -> None:
        """Assert pnpm list, update, and list were called in the directory (with the cooldown option when expected)."""
        cooldown_option = [_PNPM_COOLDOWN_OPTION] if cooldown else []
        _assert_manager_called(
            self.mock_run,
            _PNPM_LIST,
            Command("pnpm", "update", "-r", *cooldown_option),
            directory,
        )

    @kills.replace(
        _pnpm_projects,
        "raise ValueError(not_objects)",
        "pass",
        "a pnpm list output with a project that is not an object reads as one without that project",
    )
    def test_a_listing_with_a_project_that_is_not_an_object_is_warned_about_and_reports_no_version(self):
        """Test that a pnpm list output holding a project that is not an object is warned about, and pnpm updates."""
        self.create_package_json()
        after = _pnpm_lock("devDependencies", package="1.1")
        self.mock_run.side_effect = _pnpm_runs(Mock(stdout="[1]"), Mock(stdout=""), after)
        _update_package_jsons()
        error = "its projects are not objects"
        self.assert_logged(message_of(Logger.command_output_unreadable), command=_PNPM_LIST, error=error)
        self.assert_pnpm_called()
        self.assert_no_new_version_logged()

    @patch_get(_package_lookup_responses())
    def test_a_workspace_root_without_dependencies_updates_its_members(self):
        """Test that pnpm runs at a root holding a pnpm-workspace.yaml, though its package.json declares nothing."""
        member = self.write_pnpm_workspace(_PACKAGE_RANGE)
        before = _pnpm_workspace_listing("1.0")
        self.mock_run.side_effect = _pnpm_runs(before, Mock(stdout=""), _pnpm_workspace_listing("1.1"))
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(member, 3), changes="Changelog")

    def write_pnpm_workspace(self, member: str, catalogs: str = "", root: str | None = '{"name": "root"}') -> Path:
        """Write a locked workspace for the scan to find, and return the path of its member's package.json."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        self.files.replace_all(
            {workspace_file: f"packages:\n  - a\n{catalogs}", SCAN_ROOT / "pnpm-lock.yaml": "lockfileVersion: '9.0'\n"}
        )
        package_jsons = [] if root is None else [self.write_package_json(root)]
        package_jsons.append(path := self.write_package_json(member, SCAN_ROOT / "a"))
        scanned = {"package.json": package_jsons, "pnpm-workspace.yaml": [workspace_file]}
        self.mock_glob.side_effect = lambda pattern, **_kwargs: scanned.get(pattern, [])
        return path

    @kills.force_none(
        update_pnpm_workspace,
        "workspace.update(None)",
        "the members of a workspace whose root lacks a package.json are left as they are",
    )
    @patch_get(_package_lookup_responses())
    def test_a_workspace_root_without_a_package_json_updates_its_members(self):
        """Test that pnpm runs at a workspace root that does not hold a package.json, and updates the members."""
        member = self.write_pnpm_workspace(_PACKAGE_RANGE, root=None)
        self.mock_run.side_effect = _pnpm_runs(
            _pnpm_workspace_listing("1.0"), Mock(stdout=""), _pnpm_workspace_listing("1.1")
        )
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(member, 3), changes="Changelog")
        self.assert_logged_among_others(
            message_of(Logger.updated_by_the_workspace_root),
            location=Location(member),
            manager="pnpm",
            root=Location(SCAN_ROOT / "pnpm-workspace.yaml"),
        )

    @kills.force_true(
        update_pnpm_workspace,
        "is_installed(PNPM.update.executable)",
        "a missing pnpm is run anyway at a workspace root without a package.json, failing once per command",
    )
    def test_a_missing_pnpm_is_reported_once_at_a_member_of_a_root_without_a_package_json(self):
        """Test that pnpm, not on the path, is reported at the member alone, and not run at the root."""
        self.leave_off_the_path("pnpm")
        self.mock_run.side_effect = FileNotFoundError
        member = self.write_pnpm_workspace(_PACKAGE_RANGE, root=None)
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.assert_tool_not_on_path_logged(member, "pnpm")

    @kills.replace(
        log_updates,
        "update.log_moved_versions(manager, ",
        'update.log_moved_versions("npm", ',
        "a version pnpm moved back is reported as moved back by npm",
    )
    @patch_get(_package_lookup_responses())
    def test_version_moved_back_is_logged_naming_pnpm(self):
        """Test that a locked version pnpm moved back is logged as moved back by pnpm."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = _pnpm_runs(_pnpm_lock(package="1.1"), Mock(stdout=""), _pnpm_lock(package="1.0"))
        _update_package_jsons()
        self.assert_moved_back_logged("pnpm", "package", "1.1", "1.0", Location(package_json))

    def test_unmoved_version_not_logged(self):
        """Test that a package is not logged when pnpm update did not move its locked version."""
        package_json = self.create_package_json()
        # The lock file does not record a version of "untracked":
        untracked = Mock(
            stdout='[{"name": "root", "dependencies": {"held": {"version": "1.0"}}, '
            '"devDependencies": {"untracked": {"from": "untracked"}}}]'
        )
        self.mock_run.side_effect = _pnpm_runs(untracked, Mock(stdout=""), untracked)
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_path_logged(package_json)
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    def test_range_pnpm_rewrote_is_logged_where_the_lock_file_did_not_move(self):
        """Test that a range pnpm rewrote is logged at its line, naming pnpm, where the lock file did not move."""
        original = '{\n  "packageManager": "pnpm@9.15.0",\n  "dependencies": {\n    "minimatch": "^3.1.2"\n  }\n}\n'
        package_json = self.create_package_json(original)
        locked = _pnpm_lock(minimatch="3.1.5")
        saved = original.replace("^3.1.2", "^3.1.5")
        self.mock_run.side_effect = self.update_stub(package_json, saved, _pnpm_runs(locked, Mock(stdout=""), locked))
        _update_package_jsons()
        self.assert_range_rewrite_logged(manager="pnpm", location=Location(package_json, 4), **_MINIMATCH_REWRITE)

    def test_pnpm_detected_via_lockfile(self):
        """Test that a package.json with a sibling pnpm-lock.yaml (and no packageManager field) uses pnpm."""
        # No packageManager field; detection falls to the lockfile:
        self.create_package_json(json.dumps(_GIT_DEPENDENCY))
        self.mock_run.side_effect = _pnpm_runs(Mock(stdout="{}"), Mock(stdout=""), Mock(stdout="[]"))
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    def test_pnpm_detected_above_a_workspace_member(self):
        """Test that a package.json without a signal of its own uses pnpm when a directory above signals pnpm."""
        # No case holds a lock file at the workspace root, so the line saying why pnpm does not run names the manager:
        cases = {
            "a pnpm-workspace.yaml": ({SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - a\n"}, SCAN_ROOT),
            "a pnpm-lock.yaml": ({SCAN_ROOT / "pnpm-lock.yaml": "lockfileVersion: '9.0'\n"}, SCAN_ROOT / "a"),
            "a packageManager field": (
                {SCAN_ROOT / "package.json": '{"packageManager": "pnpm@9.15.0"}'},
                SCAN_ROOT / "a",
            ),
        }
        contents = json.dumps(_GIT_DEPENDENCY)
        for case, (files, lock_root) in cases.items():
            with self.subTest(case):
                self.files.replace_all(files)
                member = self.write_package_json(contents, SCAN_ROOT / "a")
                _update_package_jsons()
                self.mock_run.assert_not_called()
                self.assert_debug_logged_after_path(
                    member,
                    message_of(Logger.manager_not_run),
                    **not_run("pnpm", NotRunCause.NO_LOCK_FILE, lock_root / "pnpm-lock.yaml"),
                )

    @kills.replace(
        CatalogsYaml.catalogs,
        "CatalogEntry(name, entry.key)",
        'CatalogEntry("", entry.key)',
        "the version pnpm moved for a `catalog:testing` dependency is reported at the member",
    )
    @patch_get(_package_lookup_responses())
    def test_new_version_of_a_catalog_dependency_is_logged_at_the_catalog(self):
        """Test that the version pnpm moved for a `catalog:testing` dependency is logged at the catalog's line."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        catalogs = "catalogs:\n  testing:\n    package: ^1.0.0\n"
        self.write_pnpm_workspace('{"dependencies": {"package": "catalog:testing"}}', catalogs)
        self.mock_run.side_effect = _pnpm_runs(
            _pnpm_workspace_listing("1.0"), Mock(stdout=""), _pnpm_workspace_listing("1.1")
        )
        _update_package_jsons()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(workspace_file, 5), changes="Changelog")

    def test_range_pnpm_rewrote_in_a_catalog_is_logged_at_the_catalog(self):
        """Test that a catalog's range pnpm rewrote, with the version the member locks unmoved, is logged there."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        self.write_pnpm_workspace('{"dependencies": {"package": "catalog:"}}', "catalog:\n  package: ^1.0.0\n")
        original = self.files[workspace_file]
        listing = _pnpm_workspace_listing("1.1")
        locked = _pnpm_runs(listing, Mock(stdout=""), listing)
        self.mock_run.side_effect = self.update_stub(workspace_file, original.replace("^1.0.0", "^1.1.0"), locked)
        _update_package_jsons()
        fields = {
            "manager": "pnpm",
            "dependency": "package",
            "range": "^1.0.0",
            "new_range": "^1.1.0",
            "version": "1.1",
        }
        self.assert_range_rewrite_logged(location=Location(workspace_file, 4), **fields)

    def test_project_cooldown_respected_and_named(self):
        """Test that no cooldown option is added where the project's pnpm config sets one, and the setting is named."""
        package_json = self.create_package_json()
        # The cooldown probe returns a value, so Update-time adds no cooldown of its own:
        self.mock_run.side_effect = [Mock(stdout="4320\n"), Mock(stdout="{}"), Mock(stdout=""), Mock(stdout="[]")]
        _update_package_jsons()
        self.assert_pnpm_called(cooldown=False)
        self.assert_project_cooldown_logged(package_json, "pnpm minimumReleaseAge")
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()


def _pnpm_runs(*results: object) -> list:
    """Prepend the `pnpm config get minimumReleaseAge` cooldown probe (unset) to the given command results."""
    unset = Mock(stdout="undefined\n")  # what `pnpm config get minimumReleaseAge` prints when the key is not set
    return [unset, *results]


def _pnpm_lock(section: str = "dependencies", **versions: str) -> Mock:
    """Return what `pnpm list` prints for a lock file holding the versions in the section."""
    project = {"name": "root", section: {name: {"version": version} for name, version in versions.items()}}
    return Mock(stdout=json.dumps([project]))


def _pnpm_workspace_listing(version: str) -> Mock:
    """Return what `pnpm list` prints at the root of a workspace whose member `a` locks `package` at the version."""
    member = {"name": "a", "path": str(SCAN_ROOT / "a"), "dependencies": {"package": {"version": version}}}
    return Mock(stdout=json.dumps([member]))


class UpdateBunPackageJsonTest(_UpdatedPackageJsonTestCase):
    """Unit tests for updating a bun-managed package.json (detected via its bun.lock)."""

    lock_file_name = "bun.lock"

    @patch_get(_package_lookup_responses())
    def test_update(self):
        """Test that bun updates every workspace under the cooldown, and each version it moved in bun.lock is logged."""
        lock = SCAN_ROOT / self.lock_file_name
        package_json = self.write_package_json(_PACKAGE_RANGE)
        self.files[lock] = _bun_lock(package="1.0")
        self.mock_run.side_effect = self.update_stub(lock, _bun_lock(package="1.1"), [Mock(stdout="")])
        _update_package_jsons()
        self.assert_bun_updated()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")
        self.assert_no_warnings_logged()

    def assert_bun_updated(self, *, cooldown: bool = True, directory: Path = SCAN_ROOT) -> None:
        """Assert that bun updated every workspace once, from the directory (with the cooldown option when expected)."""
        update = Command("bun", "update", "-r", *([_BUN_COOLDOWN_OPTION] if cooldown else []))
        self.mock_run.assert_called_once_with(update, **SUBPROCESS_RUN_OPTIONS, cwd=directory)

    @patch_get(_package_lookup_responses())
    def test_root_run_logs_the_new_version_of_a_member_at_the_member(self):
        """Test that the root's run logs the version bun moved for a member at the member's package.json, alone."""
        lock = SCAN_ROOT / self.lock_file_name
        workspaces = {"": {}, "packages/a": {"name": "a", "dependencies": {"package": "^1.0.0"}}}
        self.files[lock] = bun_lock_contents(workspaces, {"package": "package@1.0"})
        root = self.write_package_json(_WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        member = self.write_package_json(_PACKAGE_RANGE, SCAN_ROOT / "packages/a")
        after = bun_lock_contents(workspaces, {"package": "package@1.1"})
        self.mock_run.side_effect = self.update_stub(lock, after, [Mock(stdout=""), Mock(stdout="")])
        _update_package_jsons()
        self.assert_bun_updated()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(member, 3), changes="Changelog")
        self.assert_logged_among_others(
            message_of(Logger.updated_by_the_workspace_root),
            location=Location(member),
            manager="bun",
            root=Location(root),
        )

    @kills.replace(
        _matches,
        "_without_braces(pattern)",
        "[pattern]",
        "a member that a brace pattern of the root's workspaces names is taken for a project without a lock",
        case="braces",
    )
    @kills.replace(
        package_manager,
        "(?P<choices>[^{}]*)",
        "(?P<choices>[^}]*)",
        "the outer braces of a nested pattern are expanded first, so a choice of the inner braces is mangled",
        case="nested braces",
    )
    @patch_get(_package_lookup_responses())
    def test_a_member_a_brace_pattern_names_is_updated_by_the_root(self):
        """Test that bun runs at the root alone for a member that a brace pattern of the root's workspaces names."""
        lock = SCAN_ROOT / self.lock_file_name
        workspaces = {"": {}, "packages/a": {"name": "a", "dependencies": {"package": "^1.0.0"}}}
        for case, pattern in {"braces": "packages/{a,b}", "nested braces": "packages/{b,{c,a}}"}.items():
            with self.subTest(case):
                self.files[lock] = bun_lock_contents(workspaces, {"package": "package@1.0"})
                root = self.write_package_json(_WORKSPACE_ROOT_WITHOUT_DEPENDENCIES.replace("packages/*", pattern))
                member = self.write_package_json(_PACKAGE_RANGE, SCAN_ROOT / "packages/a")
                self.mock_run.reset_mock()
                self.mock_run.side_effect = self.update_stub(lock, self.files[lock], [Mock(stdout=""), Mock(stdout="")])
                _update_package_jsons()
                self.assert_bun_updated()
                self.assert_logged_among_others(
                    message_of(Logger.updated_by_the_workspace_root),
                    location=Location(member),
                    manager="bun",
                    root=Location(root),
                )

    @kills.delete(
        ProjectUpdate.log_moved_versions,
        " if each.location not in reported",
        "the version bun moved for a catalog's entry is reported once for each member taking it",
    )
    @patch_get(_package_lookup_responses())
    def test_new_version_of_a_catalog_dependency_is_logged_once_at_the_catalog(self):
        """Test that the version bun moved for a `catalog:testing` dependency is logged once, at the catalog."""
        catalogs: dict[str, JSON] = {"catalogs": {"testing": {"package": "^1.0.0"}}}
        root, workspaces = self.write_catalog_workspace("catalog:testing", catalogs, "1.0")
        after = bun_lock_contents(workspaces, {"package": "package@1.1"})
        lock = SCAN_ROOT / self.lock_file_name
        self.mock_run.side_effect = self.update_stub(lock, after, [Mock(stdout=""), Mock(stdout="")])
        _update_package_jsons()
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(root, 8), changes="Changelog")

    def write_catalog_workspace(
        self, spec: str, catalogs: dict[str, JSON], version: str
    ) -> tuple[Path, dict[str, JSON]]:
        """Write a root holding the catalogs, two members declaring `package` as the spec, and a lock at the version.

        Return the root's package.json, and the workspaces the lock records.
        """
        members: dict[str, JSON] = {
            f"packages/{name}": {"name": name, "dependencies": {"package": spec}} for name in "ab"
        }
        workspaces: dict[str, JSON] = {"": {}, **members}
        self.files.replace_all(
            {SCAN_ROOT / self.lock_file_name: bun_lock_contents(workspaces, {"package": f"package@{version}"})}
        )
        root = self.write_package_json(json.dumps({"workspaces": {"packages": ["packages/*"]} | catalogs}, indent=2))
        member_contents = json.dumps({"dependencies": {"package": spec}}, indent=2)
        for member in members:
            self.write_package_json(member_contents, SCAN_ROOT / member)
        return root, workspaces

    @patch_get(_package_lookup_responses())
    def test_range_bun_rewrote_in_a_catalog_is_logged_once_at_the_catalog(self):
        """Test that a catalog's range bun rewrote, with the version it locks unmoved, is logged at the catalog once."""
        root, _workspaces = self.write_catalog_workspace("catalog:", {"catalog": {"package": "^1.0.0"}}, "1.1")
        rewritten = self.files[root].replace("^1.0.0", "^1.1.0")
        self.mock_run.side_effect = self.update_stub(root, rewritten, [Mock(stdout=""), Mock(stdout="")])
        _update_package_jsons()
        fields = {"manager": "bun", "dependency": "package", "range": "^1.0.0", "new_range": "^1.1.0", "version": "1.1"}
        self.assert_range_rewrite_logged(location=Location(root, 7), **fields)

    @kills.replace(
        _bun_locked_versions,
        "_LOG.unreadable_file(lock, error, FileContent.LOCKED_VERSIONS)",
        "del error",
        "Update-time passes over a bun.lock it cannot read without a warning",
        case="unreadable after the update",
    )
    @kills.replace(
        _bun_locked_versions,
        "except (OSError, ValueError) as error:",
        "except OSError as error:",
        "a bun.lock that does not hold JSON stops the run",
        raises="ValueError: it does not hold the JSON bun writes",
        case="not JSON before the update",
    )
    @kills.replace(
        _bun_locked_versions,
        "except (OSError, ValueError) as error:",
        "except ValueError as error:",
        "a bun.lock that Update-time is not allowed to read stops the run",
        raises="PermissionError: [Errno 13] Permission denied: '/bun.lock'",
        case="unreadable after the update",
    )
    def test_unreadable_lock_is_warned_about_and_no_version_logged(self):
        """Test that a bun.lock that Update-time cannot read is warned about, and the run does not log a version."""
        lock = SCAN_ROOT / self.lock_file_name
        denied = PermissionError(13, "Permission denied", str(lock))
        not_json = "it does not hold the JSON bun writes"
        cases: dict[str, tuple[str, str, dict[Path, Exception], str]] = {
            "not JSON before the update": ("{", _bun_lock(package="1.1"), {}, not_json),
            "unreadable after the update": (_bun_lock(package="1.0"), "", {lock: denied}, str(denied)),
        }
        for case, (lock_before, lock_after, read_errors_after, error) in cases.items():
            with self.subTest(case):
                self.run_with_lock_rewritten(lock_before, lock_after, read_errors_after)
                self.assert_unreadable_file_logged(lock, FileContent.LOCKED_VERSIONS, error)
                self.assert_no_new_version_logged()

    def run_with_lock_rewritten(
        self,
        lock_before: str,
        lock_after: str,
        read_errors_after: dict[Path, Exception],
    ) -> None:
        """Run the update of a package.json whose bun.lock holds the text before, and the update leaves after."""
        lock = SCAN_ROOT / self.lock_file_name
        self.files.replace_all({lock: lock_before})
        self.files.read_errors = {}

        def update(_command: Command, **_kwargs: object) -> Mock:
            """Rewrite the lock, and make it unreadable where the case says so."""
            self.files[lock] = lock_after
            self.files.read_errors = read_errors_after
            return Mock(stdout="")

        self.mock_run.reset_mock()
        self.mock_run.side_effect = update
        self.write_package_json(_PACKAGE_RANGE)
        _update_package_jsons()

    @kills.replace(
        _bunfig_sets_a_cooldown,
        "_BUNFIG_COOLDOWN in install",
        "bool(install)",
        "a bunfig.toml with any [install] setting is taken to set a cooldown, so the run applies none",
        case="the project's, setting something else",
    )
    @kills.delete(
        _global_bunfig_sets_a_cooldown,
        "xdg_config_home if xdg_config_home.is_absolute() else ",
        "Update-time reads the global bunfig.toml in the home directory, and bun the one in XDG_CONFIG_HOME",
        case="the one in XDG_CONFIG_HOME",
    )
    @kills.replace(
        _global_bunfig_sets_a_cooldown,
        "xdg_config_home.is_absolute()",
        "xdg_config_home != Path()",
        "Update-time reads the global bunfig.toml in a relative XDG_CONFIG_HOME, which bun ignores for the home's",
        case="the home directory's, while XDG_CONFIG_HOME is a relative path",
    )
    def test_cooldown_a_bunfig_sets_respected(self):
        """Test that no cooldown option is added where a bunfig.toml that bun reads sets one, and that it is logged."""
        own_cooldown, other_setting = "[install]\nminimumReleaseAge = 2592000\n", "[install]\nexact = true\n"
        home_set = {"HOME": "/home"}
        xdg_config_home_set = {"HOME": "/home", "XDG_CONFIG_HOME": "/xdg"}
        cases = {
            "the project's, setting something else": (SCAN_ROOT / "bunfig.toml", other_setting, home_set, True),
            "the one in XDG_CONFIG_HOME": (Path("/xdg/.bunfig.toml"), own_cooldown, xdg_config_home_set, False),
            "the home directory's, while XDG_CONFIG_HOME is a relative path": (
                Path("/home/.bunfig.toml"),
                own_cooldown,
                {"HOME": "/home", "XDG_CONFIG_HOME": "config"},
                False,
            ),
        }
        for case, (bunfig, contents, environment, cooldown) in cases.items():
            with self.subTest(case):
                self.run_beside_bunfig(bunfig, contents, environment)
                self.assert_bun_updated(cooldown=cooldown)
                if cooldown:
                    self.assert_none_logged(message_of(Logger.project_cooldown), "project cooldown")
                else:
                    self.assert_project_cooldown_logged(SCAN_ROOT / "package.json", "bun minimumReleaseAge")

    def run_beside_bunfig(self, bunfig: Path, contents: str, environment: dict[str, str]) -> None:
        """Run the update of a package.json beside a bun.lock and the bunfig.toml, in the environment given.

        The environment is the test run's without XDG_CONFIG_HOME, plus the variables given.
        """
        without_xdg_config_home = {name: value for name, value in os.environ.items() if name != "XDG_CONFIG_HOME"}
        with patch_environ(without_xdg_config_home | environment, clear=True):
            self.mock_run.reset_mock()
            self.files.replace_all({bunfig: contents, SCAN_ROOT / self.lock_file_name: _bun_lock(package="1.0")})
            self.write_package_json(_PACKAGE_RANGE)
            self.mock_run.return_value = Mock(stdout="")
            _update_package_jsons()

    @kills.uncache(
        _global_bunfig_sets_a_cooldown,
        "every bun project reads the global bunfig.toml again, and repeats the warning about it",
    )
    def test_unreadable_global_bunfig_is_warned_about_once(self):
        """Test that a global bunfig.toml that Update-time cannot read is warned about once, however many projects."""
        global_bunfig = Path("/home/.bunfig.toml")
        projects = [SCAN_ROOT / "a", SCAN_ROOT / "b"]
        without_xdg_config_home = {name: value for name, value in os.environ.items() if name != "XDG_CONFIG_HOME"}
        with patch_environ(without_xdg_config_home | {"HOME": "/home"}, clear=True):
            self.files.replace_all(
                {global_bunfig: "[install\n"} | {project / self.lock_file_name: _bun_lock() for project in projects}
            )
            self.mock_glob.return_value = [self.write_package_json(_PACKAGE_RANGE, project) for project in projects]
            self.mock_run.return_value = Mock(stdout="")
            _update_package_jsons()
        self.assertEqual(len(self.mock_run.call_args_list), len(projects))
        unclosed_error = "Expected ']' at the end of a table declaration (at line 1, column 9)"
        self.assert_unreadable_file_logged(global_bunfig, FileContent.BUN_COOLDOWN, unclosed_error)

    @kills.force_false(
        _bunfig_sets_a_cooldown,
        "not isinstance(install, dict)",
        "a bunfig.toml whose install is not a table stops the run",
        raises="TypeError: argument of type 'int' is not a container or iterable",
        case="the project's, whose install is not a table",
    )
    @kills.replace(
        _bunfig_sets_a_cooldown,
        "except (OSError, ValueError) as error:",
        "except ValueError as error:",
        "a bunfig.toml that Update-time is not allowed to read stops the run",
        raises="PermissionError: [Errno 13] Permission denied: '/bunfig.toml'",
        case="the project's, unreadable",
    )
    def test_unreadable_bunfig_is_warned_about_and_the_cooldown_applied(self):
        """Test that a bunfig.toml that Update-time cannot read is warned about, and the run applies the cooldown."""
        project_bunfig = SCAN_ROOT / "bunfig.toml"
        denied = PermissionError(13, "Permission denied", str(project_bunfig))
        cases: dict[str, tuple[Path, str, dict[Path, Exception], str]] = {
            "the project's, unreadable": (project_bunfig, "", {project_bunfig: denied}, str(denied)),
            "the project's, whose install is not a table": (
                project_bunfig,
                "install = 5\n",
                {},
                "its install is not a table",
            ),
        }
        for case, (bunfig, contents, read_errors, error) in cases.items():
            with self.subTest(case):
                self.files.read_errors = read_errors
                self.run_beside_bunfig(bunfig, contents, {"HOME": "/home"})
                self.assert_bun_updated()
                self.assert_unreadable_file_logged(bunfig, FileContent.BUN_COOLDOWN, error)


def _bun_lock(**versions: str) -> str:
    """Return a bun.lock whose root declares the packages as ^1.0.0 dependencies, locked at the versions."""
    root = {"dependencies": dict.fromkeys(versions, "^1.0.0")}
    return bun_lock_contents({"": root}, {name: f"{name}@{version}" for name, version in versions.items()})


class UpdateYarnPackageJsonTest(_UpdatedPackageJsonTestCase):
    """Unit tests for updating a package.json that yarn manages (detected via its yarn.lock)."""

    lock_file_name = "yarn.lock"

    @kills.delete(
        yarn, ' "-R",', "yarn moves each package to its latest version, across the range its package.json declares"
    )
    @patch_get(_package_lookup_responses())
    def test_update(self):
        """Test that yarn updates each dependency its lock records under the cooldown, and each moved one is logged."""
        package_json = self.write_package_json(_PACKAGE_RANGE)
        self.mock_run.side_effect = _yarn_runs(_yarn_info(package="1.0"), Mock(stdout=""), _yarn_info(package="1.1"))
        _update_package_jsons()
        update = _YARN_UP
        versioned, configured, listed = _yarn_call(_YARN_VERSION), _yarn_call(_YARN_CONFIG), _yarn_call(_YARN_INFO)
        updated = _yarn_call(update, _YARN_GATE)
        self.assertEqual(self.mock_run.call_args_list, [versioned, configured, listed, updated, listed])
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")
        self.assert_no_warnings_logged()

    @kills.replace(
        yarn._yarn_locked_versions,
        '_declared_name(each["descriptor"])',
        '_declared_name(each["locator"])',
        "an alias is updated under the name of the package it aliases, which leaves the alias where it is",
    )
    @kills.replace(
        yarn,
        're.compile(r"[@#]npm:',
        're.compile(r"@npm:',
        "a dependency with peer dependencies, which yarn resolves to a virtual locator, is never updated",
    )
    @kills.delete(
        yarn._registry_version,
        " or _BUILTIN_PATCH_VERSION.search(locator)",
        "a package yarn patches itself, such as typescript, is never updated",
    )
    @patch_get(_registry_publishing_version_1_1())
    def test_an_alias_a_dependency_with_peers_and_a_patched_one_are_updated(self):
        """Test that the update names an alias, a virtual and a built-in patch locator's package, and logs each."""
        dependencies = {"baz": "npm:react-is@^1.0.0", "react-dom": "^1.0.0", "typescript": "^1.0.0"}
        package_json = self.write_package_json(json.dumps({"dependencies": dependencies}, indent=2))

        def listing(version: str) -> Mock:
            """Return what `yarn info` prints where the lock resolves each of the three at the version."""
            patched = f"typescript@npm%3A{version}#optional!builtin<compat/typescript>"
            resolved = [
                {"descriptor": "baz@npm:react-is@^1.0.0", "locator": f"react-is@npm:{version}"},
                {"descriptor": "react-dom@virtual:1ec4#npm:^1.0.0", "locator": f"react-dom@virtual:1ec4#npm:{version}"},
                {
                    "descriptor": "typescript@patch:…",
                    "locator": f"typescript@patch:{patched}::version={version}&hash=5a",
                },
            ]
            root = {"value": "root@workspace:.", "children": {"Version": "0.0.0", "Dependencies": resolved}}
            return Mock(stdout=f"{json.dumps(root)}\n")

        self.mock_run.side_effect = _yarn_runs(listing("1.0"), Mock(stdout=""), listing("1.1"))
        _update_package_jsons()
        update = Command("yarn", "up", "-R", "--mode=update-lockfile", "baz", "react-dom", "typescript")
        self.assertIn(update, [each.args[0] for each in self.mock_run.call_args_list])
        self.assert_new_version_logged_among_others("react-is", _PUBLISHED_1_1, Location(package_json, 3))
        self.assert_new_version_logged_among_others("react-dom", _PUBLISHED_1_1, Location(package_json, 4))
        self.assert_new_version_logged_among_others("typescript", _PUBLISHED_1_1, Location(package_json, 5))

    @kills.delete(
        yarn._yarn_locked_versions,
        " if version is not None",
        "yarn is asked to update a workspace, a file, or a project's own patch, which the registry does not serve",
    )
    def test_only_the_packages_the_registry_serves_are_updated(self):
        """Test that the update names the registry packages alone, not a workspace, a patch, or a file dependency."""
        self.write_package_json(_PACKAGE_RANGE)
        resolved = [
            {"descriptor": "a@workspace:*", "locator": "a@workspace:packages/a"},
            {"descriptor": "package@npm:^1.0.0", "locator": "package@npm:1.0"},
            {
                "descriptor": "left-pad@patch:…",
                "locator": "left-pad@patch:left-pad@npm%3A1.3.0#~/lp.patch::version=1.3.0",
            },
            {"descriptor": "local@file:../local", "locator": "local@file:../local#../local::hash=cb25a5"},
        ]
        root = {"value": "root@workspace:.", "children": {"Version": "0.0.0", "Dependencies": resolved}}
        self.mock_run.side_effect = _yarn_unmoved(Mock(stdout=f"{json.dumps(root)}\n"))
        _update_package_jsons()
        update = _YARN_UP
        commands = [each.args[0] for each in self.mock_run.call_args_list]
        self.assertEqual(commands, [_YARN_VERSION, _YARN_CONFIG, _YARN_INFO, update, _YARN_INFO])
        self.assert_no_new_version_logged()

    @kills.replace(
        yarn._yarn_locked_versions,
        "projects[Path(path)]",
        "projects[Path()]",
        "the versions yarn locks for a member are taken for the root's, and logged at the root",
    )
    @patch_get(_package_lookup_responses())
    def test_root_run_logs_the_new_version_of_a_member_at_the_member(self):
        """Test that yarn updates the members' packages from the root alone, and logs a member's at the member."""
        root = self.write_package_json(_WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        member = self.write_package_json(_PACKAGE_RANGE, SCAN_ROOT / "packages/a")
        before = _yarn_workspaces_info({".": {}, "packages/a": {"package": "1.0"}})
        after = _yarn_workspaces_info({".": {}, "packages/a": {"package": "1.1"}})
        self.mock_run.side_effect = _yarn_runs(before, Mock(stdout=""), after)
        _update_package_jsons()
        update = _YARN_UP
        commands = [each.args[0] for each in self.mock_run.call_args_list]
        self.assertEqual(commands, [_YARN_VERSION, _YARN_CONFIG, _YARN_INFO, update, _YARN_INFO])
        self.assert_new_version_logged("package", _PUBLISHED_1_1, Location(member, 3), changes="Changelog")
        self.assert_logged_among_others(
            message_of(Logger.updated_by_the_workspace_root),
            location=Location(member),
            manager="yarn",
            root=Location(root),
        )

    def test_a_failed_yarn_command_is_reported_with_what_yarn_printed(self):
        """Test that a yarn command that fails is reported with the output yarn printed, and the run goes on."""
        package_json = self.write_package_json(_PACKAGE_RANGE)
        error = "➤ YN0001: │ RequestError: getaddrinfo ENOTFOUND registry.yarnpkg.com\n➤ YN0000: · Failed with errors\n"
        failure = subprocess.CalledProcessError(1, "", output=error, stderr="")
        listing = _yarn_info(package="1.0")
        not_updated: tuple[_LogMessage, _Fields] = (
            message_of(Logger.tool_failed),
            {
                "location": Location(package_json),
                "task": ToolTask.UPDATE,
                "tool": "yarn",
                "failure": ToolFailure.FAILED,
            },
        )
        # Each case names the runs, the command that fails, and the errors logged after yarn's own
        cases: dict[str, tuple[list, Command, tuple[tuple[_LogMessage, _Fields], ...]]] = {
            "yarn up": (_yarn_runs(listing, failure, listing), _YARN_UP, (not_updated,)),
            "yarn info": (_yarn_runs(failure, Mock(stdout=""), listing), _YARN_INFO, ()),
        }
        for case, (runs, command, further_errors) in cases.items():
            with self.subTest(case):
                self.mock_run.side_effect = runs
                _update_package_jsons()
                command_failed: tuple[_LogMessage, _Fields] = (
                    message_of(Logger.command_failed),
                    {"command": command, "output": error},
                )
                self.assert_errors_logged(command_failed, *further_errors)
                self.assert_no_new_version_logged()

    @kills.replace(
        yarn._yarn_version_policy,
        ">= _FIRST_YARN_WITH_A_COOLDOWN",
        "> _FIRST_YARN_WITH_A_COOLDOWN",
        "yarn 4.10, the first yarn that applies a cooldown, is taken for one that cannot",
    )
    def test_yarn_runs_from_the_first_version_that_applies_a_cooldown(self):
        """Test that yarn 4.10, the first yarn that applies a cooldown, updates the project."""
        self.write_package_json(_PACKAGE_RANGE)
        self.mock_run.side_effect = _yarn_unmoved(_yarn_info(package="1.0"), version=Mock(stdout="4.10.1\n"))
        _update_package_jsons()
        self.assertIn(_yarn_call(_YARN_UP, _YARN_GATE), self.mock_run.call_args_list)

    @kills.delete(
        yarn._run_yarn,
        " and result.stdout",
        "a yarn command that fails without printing to stdout is reported as failed, with nothing to show",
    )
    def test_a_yarn_command_failing_without_output_is_reported_by_its_stderr_alone(self):
        """Test that a yarn command failing with an empty stdout gets its stderr warning, without a report of stdout."""
        package_json = self.write_package_json(_PACKAGE_RANGE)
        crash = subprocess.CalledProcessError(1, "", output="", stderr="Segmentation fault")
        listing = _yarn_info(package="1.0")
        self.mock_run.side_effect = _yarn_runs(listing, crash, listing)
        _update_package_jsons()
        self.assert_command_stderr_logged(_YARN_UP, "Segmentation fault")
        self.assert_none_logged(message_of(Logger.command_failed), "failed command")
        self.assert_dependencies_not_updated_logged(package_json, "yarn")

    @kills.replace(
        _Workspace.update,
        "is None:\n            return package_json",
        "is None:\n            packages = ()",
        "yarn runs an update and lists again where it has no package to name, repeating a failed listing's error",
    )
    @kills.delete(
        yarn._every_locked_package,
        " or None",
        "yarn's empty list of packages is taken to mean every package, and an update that names none runs",
    )
    def test_yarn_neither_updates_nor_lists_again_without_a_package_to_name(self):
        """Test that yarn stops after its listing where that failed, and that the listing's error is logged once."""
        self.write_package_json(_PACKAGE_RANGE)
        error = (
            "➤ YN0001: │ Error: The lockfile would have been modified by this install, which is explicitly forbidden.\n"
        )
        self.mock_run.side_effect = _yarn_unmoved(subprocess.CalledProcessError(1, "", output=error, stderr=""))
        _update_package_jsons()
        self.assertEqual(
            [each.args[0] for each in self.mock_run.call_args_list], [_YARN_VERSION, _YARN_CONFIG, _YARN_INFO]
        )
        self.assert_errors_logged((message_of(Logger.command_failed), {"command": _YARN_INFO, "output": error}))

    @kills.delete(
        yarn._yarn_cooldown_setting,
        " if sources.get(_YARN_COOLDOWN, _UNSET) == _UNSET else _YARN_COOLDOWN",
        "Update-time's cooldown overrides the one a .yarnrc.yml or the environment sets for yarn",
    )
    def test_cooldown_the_project_sets_is_respected(self):
        """Test that the update leaves yarn's cooldown to a .yarnrc.yml that sets it, and logs that."""
        self.assertEqual(self.update_environment(_yarn_config("/.yarnrc.yml")), os.environ | _YARN_ENVIRONMENT)
        self.assert_project_cooldown_logged(SCAN_ROOT / "package.json", "yarn npmMinimalAgeGate")

    def update_environment(self, settings: RunAnswer) -> Mapping[str, str]:
        """Run an update where `yarn config` gives the answer, and return the environment the update runs in."""
        self.mock_run.reset_mock()
        self.write_package_json(_PACKAGE_RANGE)
        self.mock_run.side_effect = _yarn_unmoved(_yarn_info(package="1.0"), config=settings)
        _update_package_jsons()
        self.assertEqual(self.mock_run.call_args_list[1], _yarn_call(_YARN_CONFIG))
        (update,) = [each for each in self.mock_run.call_args_list if each.args[0][:2] == ("yarn", "up")]
        return update.kwargs["env"]

    @kills.delete(
        yarn._yarn_cooldown_setting,
        '_LOG.settings_unreadable(directory / "package.json", "yarn", _YARN_COOLDOWN, str(error))',
        "Update-time applies its cooldown over yarn's settings without saying it could not read them",
        case="yarn reports an error",
    )
    @kills.replace(
        yarn._yarn_cooldown_setting,
        "except ValueError as error:",
        "except KeyError as error:",
        "yarn settings that Update-time cannot read stop the run",
        raises="ValueError: Usage Error: Parse error when loading /.yarnrc.yml; please check it's proper Yaml",
        case="yarn reports an error",
    )
    @kills.delete(
        yarn._setting_sources,
        "config.error or ",
        "the warning about yarn's settings does not quote the error yarn reports",
        case="yarn reports an error",
    )
    @kills.delete(
        yarn._setting_sources,
        ' or "yarn failed without saying why"',
        "the warning about yarn's settings leaves the reason out where yarn fails without saying why",
        case="yarn fails without saying why",
    )
    def test_unreadable_settings_are_warned_about_and_the_cooldown_applied(self):
        """Test that settings yarn does not report are warned about, and that the update takes the run's cooldown."""
        parse_error = "Usage Error: Parse error when loading /.yarnrc.yml; please check it's proper Yaml"
        reported = f"{parse_error}\n\n━━━ Yarn Package Manager - 4.18.1 ━━━\n"
        cases: dict[str, tuple[RunAnswer, str]] = {
            "yarn reports an error": (subprocess.CalledProcessError(1, "", output=reported, stderr=""), parse_error),
            "yarn fails without saying why": (
                subprocess.CalledProcessError(1, "", output="", stderr=""),
                "yarn failed without saying why",
            ),
        }
        for case, (answer, reason) in cases.items():
            with self.subTest(case):
                self.assertEqual(self.update_environment(answer), os.environ | _YARN_ENVIRONMENT | _YARN_GATE)
                self.assert_logged(
                    message_of(Logger.settings_unreadable),
                    location=Location(SCAN_ROOT / "package.json"),
                    tool="yarn",
                    setting="npmMinimalAgeGate",
                    reason=reason,
                )


def _yarn_runs(
    *results: RunAnswer, version: RunAnswer = _MODERN_YARN_VERSION, config: RunAnswer | None = None
) -> list[RunAnswer]:
    """Prepend the answers of `yarn --version` and of `yarn config`, by default modern yarn and its default cooldown."""
    return [version, _yarn_config() if config is None else config, *results]


def _yarn_info(**versions: str) -> Mock:
    """Return what `yarn info` prints for a lock whose root workspace declares packages as ^1.0.0, at the versions."""
    return _yarn_workspaces_info({".": versions})


def _yarn_call(command: Command, variables: Mapping[str, str] | None = None) -> _Call:
    """Return the call running the yarn command in the scan root without colour, with the variables added."""
    environment = {**os.environ, **_YARN_ENVIRONMENT, **(variables or {})}
    return call(command, **(SUBPROCESS_RUN_OPTIONS | {"env": environment}), cwd=SCAN_ROOT)


def _yarn_unmoved(listing: RunAnswer, **answers: RunAnswer) -> list[RunAnswer]:
    """Return the yarn runs of an update that leaves the lock's versions as the listing holds them."""
    return _yarn_runs(listing, Mock(stdout=""), listing, **answers)


def _yarn_workspaces_info(workspaces: dict[str, dict[str, str]]) -> Mock:
    """Return what `yarn info` prints for a lock whose workspaces, by path, declare packages as ^1.0.0, at the versions.

    yarn prints a line per package, sorted by name, so a package line can follow a workspace's. A workspace's line
    names the range of each dependency, and what the lock resolves it to. It leaves the dependencies out of a workspace
    that declares none.
    """
    lines: list[dict] = []
    for path, versions in workspaces.items():
        children: dict = {"Version": "0.0.0"}
        if versions:
            children["Dependencies"] = [
                {"descriptor": f"{name}@npm:^1.0.0", "locator": f"{name}@npm:{version}"}
                for name, version in versions.items()
            ]
        name = "root" if path == "." else posixpath.basename(path)
        lines.append({"value": f"{name}@workspace:{path}", "children": children})
        lines.extend(
            {"value": f"{name}@npm:{version}", "children": {"Version": version}} for name, version in versions.items()
        )
    return Mock(stdout="".join(f"{json.dumps(line)}\n" for line in lines))


def _yarn_config(source: str = "<default>") -> Mock:
    """Return what `yarn config` prints where its cooldown setting comes from the source, as a line per setting."""
    settings = [
        {"key": "enableTelemetry", "effective": True, "source": "<default>"},
        {"key": "npmMinimalAgeGate", "effective": 1440, "source": source},
    ]
    return Mock(stdout="".join(f"{json.dumps(setting)}\n" for setting in settings))


class SkipUnsupportedPackageManagerTest(_PatchedScanTestCase, LoggingTestCase):
    """Unit tests for skipping package.json files whose `packageManager` field names an unsupported package manager."""

    def test_skip_unsupported_package_manager(self):
        """Test that a package.json with an unsupported `packageManager` field is skipped without running anything."""
        mock_package_json = _discover_package_json(self.mock_glob, '{"packageManager": "deno@2.5.0"}')
        _update_package_jsons()
        self.mock_run.assert_not_called()
        mock_package_json.write_text.assert_not_called()
        self.assert_unsupported_package_manager_logged(mock_package_json, "deno", "npm, pnpm, yarn, and bun")
        self.assert_no_new_version_logged()


def _discover_package_json(glob: Mock, contents: str) -> Mock:
    """Return a mock package.json holding the contents, as the only one the glob finds."""
    package_json = mock_path(contents, parent=SCAN_ROOT)
    glob.return_value = [package_json]
    return package_json


class SkipPackageJsonWithoutDependenciesTest(_PatchedScanTestCase, ExecutablesOnPathTestCase):
    """Unit tests for a package.json that declares nothing for its package manager to update."""

    @kills.replace(
        PackageJson.declares_workspaces,
        "bool(self.workspace_patterns())",
        '"workspaces" in self.contents',
        "npm runs for a package.json whose workspaces do not name a member, and writes a lock beside it",
        case="empty workspaces",
    )
    @kills.replace(
        PackageJson.declares_a_dependency,
        "self.contents.get(section)",
        "section in self.contents",
        "npm runs for a package.json whose dependency sections are empty, and writes a lock beside it",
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
                mock_package_json = _discover_package_json(self.mock_glob, contents)
                _update_package_jsons()
                self.mock_run.assert_not_called()
                mock_package_json.write_text.assert_not_called()
                self.assert_debug_logged_after_path(
                    mock_package_json,
                    message_of(Logger.manager_not_run),
                    **not_run("npm", NotRunCause.NO_DEPENDENCIES_TO_INSTALL),
                )


class NoUpdateTestCase(_CheckedPackageJsonTestCase, ExecutablesOnPathTestCase):
    """Base for the tests of the checks over the dependencies a package.json declares, run while none is updated."""

    @staticmethod
    def clipboard_contents(marker: str = "", spec: str = "^2.0.11") -> str:
        """Return a package.json depending on `clipboard`, whose entry sits on line 4."""
        field = f',\n  "update-time": {{"dependencies": {{"clipboard": "{marker}"}}}}' if marker else ""
        return f'{{\n  "name": "app",\n  "dependencies": {{\n    "clipboard": "{spec}"\n  }}{field}\n}}\n'

    def run_on_package_json(self, contents: str, published: datetime = FRESH_DATE) -> Mock:
        """Run Update-time on the only package.json, holding the contents, its newest release published then."""
        self.fail_on_any_command()
        self.get.return_value = self.registry_doc("2.0.11", published.isoformat())
        package_json = _discover_package_json(self.mock_glob, contents)
        _update_package_jsons()
        return package_json

    def fail_on_any_command(self) -> None:
        """Fail the run on any command, since npm runs none for a project without a lock file."""
        self.mock_run.side_effect = []

    @staticmethod
    def registry_doc(version: str, published: str) -> Mock:
        """Mock the npm registry document dating the version it names."""
        return mock_response({"time": {version: published}})


@patch_get(_registry_without_deprecations())
@staleness_disabled()
class VulnerableDependencyTest(NoUpdateTestCase):
    """Unit tests for the package.json vulnerability check, which looks up each dependency pinned to a version."""

    def test_each_pin_of_a_name_warned_at_its_line(self):
        """Test that each pin of a name two sections declare is warned about at its own line."""
        self.fail_on_any_command()
        package_json = _discover_package_json(self.mock_glob, _declared_twice("left-pad", "1.3.0", "1.2.0"))
        with osv(ADVISORY):
            _update_package_jsons()
        self.assert_vulnerable_dependency_logged(
            "left-pad", "1.3.0", VULNERABILITY, Location(package_json, 3), among_others=True
        )
        self.assert_vulnerable_dependency_logged(
            "left-pad", "1.2.0", VULNERABILITY, Location(package_json, 6), among_others=True
        )

    @kills.replace(
        _checked_workspace_files,
        "_LOG.path(path)",
        "str(path)",
        "the log at DEBUG does not show that Update-time checked a pnpm-workspace.yaml",
    )
    def test_vulnerable_pin_in_a_pnpm_catalog_warned(self):
        """Test that a pnpm-workspace.yaml is logged as checked, and its vulnerable catalog entry warned about."""
        workspace = mock_path("catalog:\n  left-pad: 1.3.0\n", parent=SCAN_ROOT, name="pnpm-workspace.yaml")
        _find_workspace_files(self.mock_glob, workspace)
        with osv(ADVISORY):
            _update_package_jsons()
        self.assert_path_logged_first(workspace)
        self.assert_vulnerable_dependency_logged("left-pad", "1.3.0", VULNERABILITY, Location(workspace, 2))

    @kills.delete(
        _checked_workspace_files,
        ", _UNREADABLE_CATALOGS",
        "Update-time passes over a pnpm-workspace.yaml it cannot read without a warning",
    )
    def test_a_pnpm_workspace_file_that_cannot_be_read_is_warned_about_and_passed_over(self):
        """Test that a pnpm-workspace.yaml that cannot be read is warned about, and the one after it still checked."""
        undecodable = mock_path("", parent=SCAN_ROOT / "binary", name="pnpm-workspace.yaml")
        undecodable.read_text.side_effect = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        invalid = mock_path("catalog: [\n", parent=SCAN_ROOT / "broken", name="pnpm-workspace.yaml")
        workspace = mock_path("catalog:\n  left-pad: 1.3.0\n", parent=SCAN_ROOT, name="pnpm-workspace.yaml")
        _find_workspace_files(self.mock_glob, undecodable, invalid, workspace)
        with osv(ADVISORY):
            _update_package_jsons()
        message = message_of(Logger.unreadable_file)
        error = "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"
        self.assert_logged_among_others(
            message, content=FileContent.CATALOGS, location=Location(undecodable), error=error
        )
        self.assert_logged_among_others(
            message, content=FileContent.CATALOGS, location=Location(invalid), error="it is not valid YAML"
        )
        location = Location(workspace, 2)
        self.assert_vulnerable_dependency_logged("left-pad", "1.3.0", VULNERABILITY, location, among_others=True)

    @kills.delete(
        declaration,
        'aliased["range"] or ',
        "an alias pinned to a version is checked for neither a yank nor a vulnerability",
    )
    def test_osv_is_asked_about_the_exact_pins_alone(self):
        """Test that OSV is asked about each exact pin, an alias's as the package it aliases, and not about a range."""
        self.fail_on_any_command()
        dependencies = '{"left-pad": "1.3.0", "react": "^17.0.2", "baz": "npm:react-is@18.0.0"}'
        _discover_package_json(self.mock_glob, f'{{"dependencies": {dependencies}}}')
        with osv() as mock_post:
            _update_package_jsons()
        assert_osv_asked_about(mock_post, ("left-pad", "1.3.0"), ("react-is", "18.0.0"), ecosystem="npm")

    def test_pnpm_project_checked(self):
        """Test that a dependency a pnpm project pins to a version is looked up, as an npm project's is."""
        _discover_package_json(
            self.mock_glob, '{"packageManager": "pnpm@9.15.0", "dependencies": {"left-pad": "1.3.0"}}'
        )
        with osv() as mock_post:
            _update_package_jsons()
        assert_osv_asked_about(mock_post, ("left-pad", "1.3.0"), ecosystem="npm")


def _find_workspace_files(walk: Mock, *workspace_files: Path | Mock) -> None:
    """Make the walk find the files holding catalogs given, each by its name, as the only files of the scan."""
    walk.side_effect = lambda pattern, **_kwargs: [file for file in workspace_files if file.parts[-1] == pattern]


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
        package_json = _discover_package_json(self.mock_glob, contents)
        _update_package_jsons()
        deprecation = Yank(yanked=True, reason="use 2.0 instead")
        self.assert_yanked_dependency_logged("left-pad", "1.3.0", Location(package_json, 4), deprecation)

    def test_unreachable_registry_reported_without_a_yank(self):
        """Test that a registry the yank check cannot reach is reported, and leaves the pin unreported as yanked."""
        self.fail_on_any_command()
        url = "https://registry.npmjs.org/left-pad"
        self.get.return_value = mock_response(ok=False, status_code=503, reason="Service Unavailable", url=url)
        _discover_package_json(self.mock_glob, _LEFT_PAD_PINNED)
        _update_package_jsons()
        self.assert_could_not_fetch_logged(url, status=503, reason="Service Unavailable")


class StaleDependencyTest(NoUpdateTestCase):
    """Unit tests for the package.json staleness check, which makes its own npm registry pass over the deps."""

    def test_dependency_declared_in_two_sections(self):
        """Test that a dependency two sections declare is warned about at each of the lines declaring it."""
        package_json = self.run_on_package_json(_declared_twice("clipboard", "^2.0.11"), STALE_DATE)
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
        _discover_package_json(self.mock_glob, self.clipboard_contents())
        _update_package_jsons()
        self.assert_no_warnings_logged()

    @staleness_disabled()
    def test_disabled_makes_no_registry_request(self):
        """Test that `--stale-after 0` skips the staleness pass entirely, so it makes no npm registry request."""
        self.fail_on_any_command()
        _discover_package_json(self.mock_glob, self.clipboard_contents())
        _update_package_jsons()
        self.get.assert_not_called()
        self.assert_no_warnings_logged()


class MissingPackageManagerTest(_PackageJsonFilesTestCase, NoUpdateTestCase):
    """Unit tests for a package.json whose package manager is not on the path, beside the lock it would update."""

    lock_file_name = "package-lock.json"
    run_side_effect = FileNotFoundError

    @kills.replace(
        PackageManager.update_package_json,
        "_LOG.tool_failed(path, ToolTask.UPDATE, executable, ToolFailure.NOT_ON_PATH)\n"
        "            return CheckedFile(package_json, MARKER_POLICY)",
        "_LOG.tool_failed(path, ToolTask.UPDATE, executable, ToolFailure.NOT_ON_PATH)",
        "a missing package manager is reported, and then run anyway, failing once per command",
    )
    def test_a_missing_manager_is_reported_once_and_the_checks_still_run(self):
        """Test that a missing npm is reported in one line naming the file, and that the checks still run."""
        self.leave_off_the_path("npm")
        self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
        package_json = self.write_package_json(self.clipboard_contents())
        _update_package_jsons()
        self.assert_tool_not_on_path_logged(package_json, "npm")
        self.mock_run.assert_not_called()
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))


# The tests below update a package.json in this member of a workspace, whose root sits in the directory above it.
_MEMBER: Final[Path] = SCAN_ROOT / "ws/a"


class _ProjectLeftAsItIsTestCase(_PackageJsonFilesTestCase, NoUpdateTestCase):
    """Base for the tests of a package.json its package manager does not update, while its dependency is checked."""

    lock_file_name = "package-lock.json"

    def assert_left_as_it_is(
        self,
        *,
        files: dict[Path, str],
        contents: str,
        message: _LogMessage,
        **fields: _FieldValue,
    ) -> None:
        """Assert that the run leaves the member's package.json as it is, running nothing, and checks its dependency."""
        self.files.replace_all(files)
        package_json = self.write_package_json(contents, _MEMBER)
        self.mock_run.reset_mock()
        self.mock_run.side_effect = []
        self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.assert_debug_logged_after_path(package_json, message, **fields)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))


class ProjectWithoutALockFileTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose workspace root does not hold a lock file that Update-time reads."""

    def test_npm_not_run(self):
        """Test that npm does not update a project whose workspace root does not hold a lock, and the checks run."""
        cases = {
            "no lock file": ({}, _MEMBER),
            "a lock file beside a workspace member alone": (
                {**self.lock_file(_MEMBER), _MEMBER.parent / "package.json": '{"workspaces": ["a"]}'},
                _MEMBER.parent,
            ),
        }
        for case, (files, workspace_root) in cases.items():
            with self.subTest(case):
                self.assert_left_as_it_is(
                    files=files,
                    contents=self.clipboard_contents(),
                    message=message_of(Logger.manager_not_run),
                    **not_run("npm", NotRunCause.NO_LOCK_FILE, workspace_root / "package-lock.json"),
                )

    @kills.delete(
        _matches,
        "not excluded and ",
        "Update-time ignores a negated pattern of the root's workspaces, and runs bun against the root's lock",
        raises="StopIteration",
        case="excluded by a negated pattern of the root's workspaces",
    )
    @kills.replace(
        _matches,
        'any(member.full_match(pattern) for pattern in patterns if not pattern.startswith("!"))',
        "bool(patterns)",
        "a workspace root declaring any member is taken to declare every directory below it",
        raises="StopIteration",
        case="left out of the root's workspaces",
    )
    def test_bun_not_run(self):
        """Test that bun does not update a project whose workspace root does not hold a lock, and the checks run."""
        root = _MEMBER.parent
        cases = {
            "excluded by a negated pattern of the root's workspaces": (
                {root / "package.json": '{"workspaces": ["*", "!a"]}', root / "bun.lock": ""},
                _MEMBER,
            ),
            "left out of the root's workspaces": (
                {root / "package.json": '{"workspaces": ["b"]}', root / "bun.lock": ""},
                _MEMBER,
            ),
        }
        for case, (files, workspace_root) in cases.items():
            with self.subTest(case):
                self.assert_left_as_it_is(
                    files=files,
                    contents=self.clipboard_contents(),
                    message=message_of(Logger.manager_not_run),
                    **not_run("bun", NotRunCause.NO_LOCK_FILE, workspace_root / "bun.lock"),
                )

    @kills.replace(
        _binary_lock_policy,
        "_LOG.binary_lock(workspace.root_file(), binary_lock, workspace.root / workspace.manager.lock.files[0])",
        "del binary_lock",
        "Update-time passes over a project locked in a binary bun.lockb without saying how to convert the lock",
    )
    @kills.replace(
        _Workspace.policy_for_a_project_left_as_it_is,
        "(binary_lock := self.root / manager.lock.binary)",
        "(binary_lock := path.parent / manager.lock.binary)",
        "a member whose workspace root holds a binary bun.lockb is said to lack a lock",
    )
    @kills.uncache(
        _binary_lock_policy,
        "a workspace locked in a binary bun.lockb is warned about again for each package.json it holds",
    )
    def test_bun_not_run_for_a_binary_lock(self):
        """Test that bun does not update a member of a workspace locked in a binary bun.lockb, warned about once."""
        root = _MEMBER.parent
        self.files.replace_all({root / "bun.lockb": "", root / "package.json": '{"workspaces": ["a"]}'})
        package_json = self.write_package_json(self.clipboard_contents(), _MEMBER)
        self.mock_glob.return_value = [path for path in self.files if path.name == "package.json"]
        self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.assertEqual(len(self.records_of(message_of(Logger.manager_cannot_run))), 1)
        self.assert_logged_among_others(
            message_of(Logger.manager_cannot_run),
            location=Location(root / "package.json"),
            manager="bun",
            reason=_binary_lock_reason(root / "bun.lockb", root / "bun.lock"),
        )
        left_with_the_root = not_run("bun", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root / "package.json")
        pointers = self.records_of(
            message_of(Logger.manager_not_run), location=Location(package_json), **left_with_the_root
        )
        self.assertEqual(len(pointers), 1)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    def test_pnpm_not_run(self):
        """Test that pnpm does not update a project whose workspace root does not hold a lock, and the checks run."""
        cases = {
            "no lock file": ({}, _MEMBER),
            "a lock file beside a workspace member alone": (
                {_MEMBER.parent / "pnpm-workspace.yaml": "packages:\n  - a\n", _MEMBER / "pnpm-lock.yaml": ""},
                _MEMBER.parent,
            ),
        }
        for case, (files, workspace_root) in cases.items():
            with self.subTest(case):
                self.assert_left_as_it_is(
                    files=files,
                    contents=_PNPM_CLIPBOARD,
                    message=message_of(Logger.manager_not_run),
                    **not_run("pnpm", NotRunCause.NO_LOCK_FILE, workspace_root / "pnpm-lock.yaml"),
                )


class FilesOfMoreThanOneManagerTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose directory holds the files of more than one package manager."""

    @kills.force_false(
        _update_package_jsons,
        "choice.names_more_than_one_manager()",
        "the manager whose file comes first runs, and may update a lock the project no longer uses",
        case="npm's shrinkwrap file and pnpm's lock",
    )
    @kills.replace(
        npm,
        "(PACKAGE_LOCK, SHRINKWRAP)",
        "(PACKAGE_LOCK,)",
        "an npm-shrinkwrap.json does not name npm, so the manager of the other file runs",
        case="npm's shrinkwrap file and pnpm's lock",
    )
    @kills.replace(
        manager_choice,
        "choice_in_directory(ancestor):\n            return choice",
        "choice_in_directory(ancestor):\n            return _ManagerChoice(name=choice.name)",
        "the files of a workspace root naming two managers are forgotten, so the first of them runs for a member",
        case="pnpm's and bun's locks at the workspace root",
    )
    def test_no_manager_runs(self):
        """Test that no manager runs where the files of the package.json's project name two, which are warned about."""
        cases = {
            "npm's shrinkwrap file and pnpm's lock": (_MEMBER, ("npm-shrinkwrap.json", "pnpm-lock.yaml")),
            "pnpm's and bun's locks at the workspace root": (_MEMBER.parent, ("pnpm-lock.yaml", "bun.lock")),
        }
        for case, (directory, names) in cases.items():
            with self.subTest(case):
                self.files.replace_all(dict.fromkeys((directory / name for name in names), ""))
                package_json = self.write_package_json(self.clipboard_contents(), _MEMBER)
                self.mock_run.reset_mock()
                self.mock_run.return_value = Mock(stdout="", stderr="")
                self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
                _update_package_jsons()
                self.mock_run.assert_not_called()
                self.assert_logged_among_others(
                    message_of(Logger.manager_cannot_run),
                    location=Location(package_json),
                    manager="a package manager",
                    reason=_node_managers_reason([directory / name for name in names]),
                )
                self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    def test_a_package_json_without_dependencies_is_not_warned_about(self):
        """Test that a package.json beside two managers' locks gets the usual debug line where it declares nothing."""
        self.files.replace_all({_MEMBER / "pnpm-lock.yaml": "", _MEMBER / "bun.lockb": ""})
        package_json = self.write_package_json('{"name": "fixture"}', _MEMBER)
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.get.assert_not_called()
        self.assert_logged_among_others(
            message_of(Logger.manager_not_run),
            location=Location(package_json),
            **not_run("pnpm", NotRunCause.NO_DEPENDENCIES_TO_INSTALL),
        )
        self.assert_no_warnings_logged()

    def test_the_manager_runs_where_one_is_named(self):
        """Test that bun runs without a warning where a packageManager field or the files beside it name bun alone."""
        cases = {
            "a packageManager field beside pnpm's lock": (
                '"name": "app", "packageManager": "bun@1.4.4"',
                {_MEMBER / "pnpm-lock.yaml": "", _MEMBER / "bun.lock": _bun_lock()},
            ),
            "bun's text and binary locks": (
                '"name": "app"',
                {_MEMBER / "bun.lock": _bun_lock(), _MEMBER / "bun.lockb": ""},
            ),
        }
        for case, (name_field, files) in cases.items():
            with self.subTest(case):
                self.files.replace_all(files)
                self.write_package_json(self.clipboard_contents().replace('"name": "app"', name_field), _MEMBER)
                self.mock_run.reset_mock()
                self.mock_run.return_value = Mock(stdout="")
                self.get.return_value = self.registry_doc("2.0.11", FRESH_DATE.isoformat())
                _update_package_jsons()
                update = Command("bun", "update", "-r", _BUN_COOLDOWN_OPTION)
                self.mock_run.assert_called_once_with(update, **SUBPROCESS_RUN_OPTIONS, cwd=_MEMBER)
                self.assert_no_warnings_logged()


class WorkspaceRootOutsideTheScanTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose workspace root lies outside the scan root."""

    working_directory = _MEMBER

    def test_npm_not_run(self):
        """Test that npm does not update a project whose workspace root lies outside the scan, and the checks run."""
        self.assert_left_as_it_is(
            files={**self.lock_file(_MEMBER.parent), _MEMBER.parent / "package.json": '{"workspaces": ["a"]}'},
            contents=self.clipboard_contents(),
            message=message_of(Logger.manager_not_run),
            **not_run("npm", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, _MEMBER.parent / "package.json"),
        )

    @kills.delete(
        _Workspace.policy_for_a_project_left_as_it_is,
        ".policy_for_a_workspace_root_outside_the_scan",
        "a marker in a member whose workspace root lies outside the scan is reported as one npm decides",
    )
    def test_an_ignore_update_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` in a member whose workspace root lies outside the scan is redundant."""
        workspace_root = _MEMBER.parent
        self.files.replace_all(
            {**self.lock_file(workspace_root), workspace_root / "package.json": '{"workspaces": ["a"]}'}
        )
        package_json = self.write_package_json(self.clipboard_contents("ignore[update]"), _MEMBER)
        self.mock_run.side_effect = []
        self.get.return_value = self.registry_doc("2.0.11", FRESH_DATE.isoformat())
        _update_package_jsons()
        self.assert_redundant_directive_logged(
            Cause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, "clipboard", Location(package_json, 4), "ignore[update]"
        )

    @kills.delete(
        PackageManager.checked_catalogs,
        " if is_scanned(workspace.root) else Catalogs()",
        "a dependency of a catalog outside the scan is said to be checked at the catalog",
    )
    def test_a_warning_scope_on_a_catalog_dependency_is_reported_where_the_catalog_lies_outside_the_scan(self):
        """Test that an `ignore[yanked]` on a `catalog:` dependency is reported where the scan misses its catalog."""
        workspace_root = _MEMBER.parent
        self.files.replace_all(
            {
                workspace_root / "bun.lock": "",
                workspace_root / "package.json": '{"workspaces": ["a"], "catalog": {"clipboard": "2.0.11"}}',
            }
        )
        package_json = self.write_package_json(self.clipboard_contents("ignore[yanked]", "catalog:"), _MEMBER)
        _update_package_jsons()
        location = Location(package_json, 4)
        self.assert_redundant_directive_logged(Cause.CATALOG_ENTRY_NOT_FOUND, "clipboard", location, "ignore[yanked]")

    def test_pnpm_not_run(self):
        """Test that pnpm does not update a project whose workspace root lies outside the scan, and the checks run."""
        workspace_file = _MEMBER.parent / "pnpm-workspace.yaml"
        self.assert_left_as_it_is(
            files={workspace_file: "packages:\n  - a\n", _MEMBER.parent / "pnpm-lock.yaml": ""},
            contents=_PNPM_CLIPBOARD,
            message=message_of(Logger.manager_not_run),
            **not_run("pnpm", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, workspace_file),
        )


class YarnVersionTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose workspace root runs a yarn that cannot update it, or does not say which."""

    lock_file_name = "yarn.lock"

    @kills.replace(
        yarn,
        "_FIRST_YARN_WITH_A_COOLDOWN: Final[tuple[int, ...]] = (4, 10)",
        "_FIRST_YARN_WITH_A_COOLDOWN: Final[tuple[int, ...]] = (2,)",
        "a yarn before 4.10 is run with a cooldown variable it refuses, and fails",
        raises="StopIteration",
    )
    def test_yarn_not_run(self):
        """Test that a yarn before 4.10 does not update the project, which is warned about, and checks run."""
        package_json = self.run_with_yarn_version(self.clipboard_contents(), Mock(stdout="4.9.0\n"))
        self.assert_logged_among_others(
            message_of(Logger.manager_cannot_run),
            location=Location(package_json),
            manager="yarn",
            reason=_old_yarn_reason(SCAN_ROOT, "4.9.0"),
        )
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    def run_with_yarn_version(self, contents: str, version: RunAnswer | None = None) -> Path:
        """Run the update of a package.json beside a yarn.lock, where `yarn --version` gives the answer."""
        package_json = self.write_package_json(contents)
        self.mock_run.reset_mock()
        self.mock_run.side_effect = [Mock(stdout="1.22.22\n") if version is None else version]
        self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
        _update_package_jsons()
        self.assertEqual(self.mock_run.call_args_list, [_yarn_call(_YARN_VERSION)])
        return package_json

    @kills.delete(
        tool_version,
        '_report_unrunnable(Command(executable, "--version"), outcome)',
        "Update-time passes over a yarn that the system cannot run without a word, and does not update it",
    )
    def test_a_yarn_the_system_cannot_run_is_reported_once(self):
        """Test that a yarn whose interpreter is missing is reported once for the root and member it would run for."""
        root_contents = self.clipboard_contents().replace('"name": "app"', '"name": "app", "workspaces": ["a"]')
        self.files.replace_all({SCAN_ROOT / "yarn.lock": ""})
        self.write_package_json(root_contents)
        self.write_package_json(self.clipboard_contents(), SCAN_ROOT / "a")
        self.mock_run.side_effect = [FileNotFoundError(2, "No such file or directory", "yarn")]
        self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
        _update_package_jsons()
        self.assertEqual(self.mock_run.call_args_list, [_yarn_call(_YARN_VERSION)])
        self.assert_error_logged(
            message_of(Logger.command_not_run), command=Command("yarn", "--version"), reason="is yarn installed?"
        )

    def test_a_workspace_is_warned_about_once_at_its_root(self):
        """Test that a workspace of a yarn without a cooldown is warned about at its root, which each member names."""
        self.files.replace_all({SCAN_ROOT / "yarn.lock": ""})
        root = self.write_package_json(self.clipboard_contents().replace('"name": "app"', '"workspaces": ["a"]'))
        member = self.write_package_json(self.clipboard_contents(), SCAN_ROOT / "a")
        self.mock_run.side_effect = [Mock(stdout="1.22.22\n")]
        self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
        _update_package_jsons()
        warning = message_of(Logger.manager_cannot_run)
        at_the_root = self.records_of(
            warning, location=Location(root), manager="yarn", reason=_old_yarn_reason(SCAN_ROOT, "1.22.22")
        )
        self.assertEqual(self.records_of(warning), at_the_root)
        self.assertEqual(len(at_the_root), 1)
        self.assert_logged_among_others(
            message_of(Logger.manager_not_run),
            location=Location(member),
            **not_run("yarn", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root),
        )

    @kills.replace(
        yarn._yarn_version_policy,
        "all(number.isdigit() for number in numbers)",
        "numbers",
        "a yarn that prints what is not a version stops the run",
        raises="ValueError: invalid literal for int() with base 10: 'yarn'",
    )
    @kills.delete(
        yarn._yarn_version_policy,
        '_LOG.tool_version_unknown("yarn", root, f"it printed {version}, which is not a version")',
        "Update-time passes over a project whose yarn prints what is not a version without saying why",
    )
    def test_yarn_not_run_where_it_prints_what_is_not_a_version(self):
        """Test that yarn does not run where it prints what is not a version, which is warned about."""
        package_json = self.run_with_yarn_version(self.clipboard_contents(), Mock(stdout="yarn\n"))
        self.assert_logged_among_others(
            message_of(Logger.tool_version_unknown),
            executable="yarn",
            directory=Location(SCAN_ROOT),
            reason="it printed yarn, which is not a version",
        )
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    @kills.replace(
        marker_policy,
        "Cause.YARN_WITHOUT_A_COOLDOWN",
        "Cause.BINARY_LOCK",
        "a marker in a project whose yarn cannot apply a cooldown is reported as redundant for another reason",
    )
    def test_an_ignore_update_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` in a project whose yarn cannot apply a cooldown is redundant."""
        location = Location(self.run_with_yarn_version(self.clipboard_contents("ignore[update]")), 4)
        self.assert_redundant_directive_logged(
            Cause.YARN_WITHOUT_A_COOLDOWN, "clipboard", location, "ignore[update]", among_others=True
        )


class WorkspaceMemberDependencyTest(_PackageJsonFilesTestCase, NoUpdateTestCase):
    """Unit tests for a dependency on a member of its own workspace, which the package manager links."""

    lock_file_name = "package-lock.json"

    def test_a_dependency_on_a_member_is_not_checked_against_the_registry(self):
        """Test that a pin the lock links to a member is looked up neither on the registry nor on OSV."""
        mock_post = self.run_checked_by_osv()
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(SCAN_ROOT / "packages/b/package.json", 4))
        urls = [each.args[0] for each in self.get.call_args_list]
        self.assertIn("https://registry.npmjs.org/clipboard", urls)
        self.assertNotIn("https://registry.npmjs.org/a", urls)
        assert_osv_asked_about(mock_post, ("clipboard", "2.0.11"), ecosystem="npm")

    def run_checked_by_osv(
        self,
        locks: Mapping[Path, str] | None = None,
        runs: list | None = None,
        *,
        dependent: str | None = None,
        member: str = "a",
    ) -> Mock:
        """Run Update-time on the workspace, by default with `b` pinning `a` and `clipboard`, and return OSV's mock."""
        with osv() as mock_post:
            self.run_in_workspace(_A_AND_CLIPBOARD if dependent is None else dependent, locks, runs, member=member)
        return mock_post

    def run_in_workspace(
        self,
        dependent: str,
        locks: Mapping[Path, str] | None = None,
        runs: list | None = None,
        dependents: tuple[str, ...] = ("b",),
        member: str = "a",
    ) -> Path:
        """Run Update-time on a workspace with a member at 0.1.0 in `packages/a`, and dependents holding the contents.

        The root holds the locks. The manager updates the workspace from its root without moving a version. The
        registry dates the newest release of every package as stale. Return the path of the first dependent.
        """
        self.files.replace_all(_npm_package_lock({}) if locks is None else locks)
        self.write_package_json(_WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        self.write_package_json(json.dumps({"name": member, "version": "0.1.0"}), SCAN_ROOT / "packages/a")
        package_json, *_others = [
            self.write_package_json(dependent, SCAN_ROOT / "packages" / folder) for folder in dependents
        ]
        self.mock_run.side_effect = _npm_runs(*_npm_no_update()) if runs is None else runs
        self.get.return_value = self.registry_doc("2.0.11", STALE_DATE.isoformat())
        _update_package_jsons()
        return package_json

    @kills.replace(
        PackageLock.links,
        "reversed((project, *project.parents))",
        "(project, *project.parents)",
        "the link at the workspace root wins over the registry copy the lock installs for the member",
    )
    def test_a_dependency_the_lock_fetches_from_the_registry_is_checked(self):
        """Test that a dependency on a member's name is looked up where the lock nests a registry copy under `b`."""
        locks = _npm_package_lock(_REGISTRY_COPY_OF_A)
        package_json = self.run_in_workspace('{\n  "dependencies": {\n    "a": "^3.0.0"\n  }\n}\n', locks)
        self.assert_stale_dependency_logged("a", "2.0.11", Location(package_json, 3))

    @kills.replace(
        package_manager._Workspace.links,
        "or (path := self.manager.lock.path(self.root)) is None",
        "or (path := self.manager.lock.path(self.root)) is False",
        "Update-time reads the lock of a workspace that does not hold one",
        raises="AttributeError: 'NoneType' object has no attribute 'read_text'",
    )
    def test_a_dependency_on_a_member_of_a_workspace_without_a_lock_is_checked(self):
        """Test that a dependency on a member's name is looked up where the workspace does not hold a lock."""
        package_json = self.run_in_workspace('{\n  "dependencies": {\n    "a": "*"\n  }\n}\n', locks={})
        self.assert_stale_dependency_logged("a", "2.0.11", Location(package_json, 3))

    @staleness_disabled()
    def test_a_dependency_on_a_member_the_scan_passes_over_is_not_checked_against_the_registry(self):
        """Test that a member the walk does not find, such as one under an excluded directory, still counts as one."""
        self.leave_out_of_the_walk(SCAN_ROOT / "packages/a/package.json")
        assert_osv_asked_about(self.run_checked_by_osv(), ("clipboard", "2.0.11"), ecosystem="npm")

    def leave_out_of_the_walk(self, package_json: Path) -> None:
        """Have the walk pass over the package.json, as it passes over one under an excluded directory."""
        walk = self.mock_glob.side_effect
        self.mock_glob.side_effect = lambda pattern, **options: [
            found for found in walk(pattern, **options) if found != package_json
        ]

    @kills.uncache(
        package_manager._linking_lock,
        "the lock of a workspace is read, and warned about, once for each member that depends on a member",
    )
    @staleness_disabled()
    def test_an_unreadable_lock_is_warned_about_once_however_many_members_depend_on_a_member(self):
        """Test that the lock is read once per workspace, so a lock that cannot be read is warned about once."""
        lock = SCAN_ROOT / "package-lock.json"
        self.run_in_workspace('{"dependencies": {"a": "0.1.0"}}', {lock: _UNREADABLE}, dependents=("b", "c"))
        self.assert_unreadable_file_logged(lock, FileContent.WORKSPACE_LINKS, _UNREADABLE_ERROR)

    @kills.replace(
        PackageLock.read,
        "raise ValueError(packages_not_objects)",
        "packages = {}",
        "a package-lock.json whose packages are not objects reads as a lock without packages",
    )
    @staleness_disabled()
    def test_an_unreadable_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a lock that cannot be read is warned about, and a pin on a member's name is looked up after all."""
        lock = SCAN_ROOT / "package-lock.json"
        mock_post = self.run_checked_by_osv({lock: '{"packages": []}'})
        self.assert_unreadable_file_logged(
            lock, FileContent.WORKSPACE_LINKS, ValueError("its packages are not objects")
        )
        assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(
        package_manager.ManagerLock.path,
        "reversed(self.files)",
        "self.files",
        "Update-time reads the package-lock.json, where npm reads the npm-shrinkwrap.json beside it",
    )
    def test_npm_reads_the_shrinkwrap_beside_a_package_lock(self):
        """Test that npm-shrinkwrap.json decides what is linked, beside a package-lock.json that fetches `a`."""
        locks = {**_npm_package_lock(_REGISTRY_COPY_OF_A), **_npm_package_lock({}, "npm-shrinkwrap.json")}
        package_json = self.run_in_workspace(_A_AND_CLIPBOARD, locks)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))

    @kills.replace(
        PnpmLock.links,
        '.startswith("link:")',
        '.startswith("file:")',
        "a dependency pnpm's lock links to a member is checked against the npm registry",
        case="link",
    )
    @kills.replace(
        PnpmLock.links,
        'if (importer[section][name]["version"].string() or "").startswith("link:")',
        "if importer[section][name]",
        "every dependency pnpm's lock records is taken for a link to a member",
        case="registry release",
    )
    @kills.replace(
        parse_last,
        "next(reversed(documents), Document())",
        "next(iter(documents), Document())",
        "the document pnpm 12 writes about its own installation is read as the lock",
        case="link after pnpm's env document",
    )
    @staleness_disabled()
    def test_pnpm_links_a_member_where_its_lock_says_so(self):
        """Test that a pin pnpm's lock links to a member is not looked up, while one it locks a release of is."""
        clipboard = ("clipboard", "2.0.11")
        # The document pnpm 12 writes ahead of the lock where the package.json names pnpm as its package manager.
        env = "---\nlockfileVersion: '9.0'\nimporters:\n  .:\n    configDependencies: {}\n---\n"
        cases = {
            "link": (_pnpm_lock_yaml("link:../a"), [clipboard]),
            "link after pnpm's env document": (env + _pnpm_lock_yaml("link:../a"), [clipboard]),
            "registry release": (_pnpm_lock_yaml("0.1.0"), [("a", "0.1.0"), clipboard]),
        }
        for case, (pnpm_lock, looked_up) in cases.items():
            with self.subTest(case):
                assert_osv_asked_about(self.run_in_pnpm_workspace(pnpm_lock), *looked_up, ecosystem="npm")

    def run_in_pnpm_workspace(self, pnpm_lock: str) -> Mock:
        """Run Update-time on a pnpm workspace whose lock holds the contents, and return the mock OSV was asked by."""
        workspace_file = {SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - packages/*\n"}
        listing = Mock(stdout="[]")
        locks = {**workspace_file, SCAN_ROOT / "pnpm-lock.yaml": pnpm_lock}
        return self.run_checked_by_osv(locks, _pnpm_runs(listing, Mock(stdout=""), listing))

    @kills.delete(
        package_manager._Workspace.links,
        " and is_scanned(self.root)",
        "Update-time reads the lock of a workspace root outside the scan",
    )
    @staleness_disabled()
    def test_a_dependency_on_a_member_is_checked_where_the_workspace_root_lies_outside_the_scan(self):
        """Test that the lock of a workspace root outside the scan is not read, so a pin on a member is looked up."""
        self.enterContext(patch("pathlib.Path.cwd", Mock(return_value=SCAN_ROOT / "packages")))
        self.leave_out_of_the_walk(SCAN_ROOT / "package.json")
        assert_osv_asked_about(self.run_checked_by_osv(), ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(
        BunLock.links,
        '.startswith(f"{dependency}@workspace:")',
        '.startswith(f"{dependency}@file:")',
        "a dependency bun's lock links to a member is checked against the npm registry",
        case="link",
    )
    @kills.replace(
        BunLock.links,
        '.startswith(f"{dependency}@workspace:")',
        '.startswith(f"{dependency}@")',
        "every dependency bun's lock resolves is taken for a link to a member",
        case="registry release",
    )
    @staleness_disabled()
    def test_bun_links_a_member_where_its_lock_says_so(self):
        """Test that a pin bun's lock links to a member is not looked up, while one it nests a release of is."""
        clipboard = ("clipboard", "2.0.11")
        member_link = {"a": "a@workspace:packages/a"}
        cases = {
            "link": (member_link, [clipboard]),
            "registry release": ({**member_link, "b/a": "a@0.1.0"}, [("a", "0.1.0"), clipboard]),
        }
        workspaces = {
            "": {"name": "root"},
            "packages/a": {"name": "a", "version": "0.1.0"},
            "packages/b": {"name": "b", "dependencies": {"a": "0.1.0", "clipboard": "2.0.11"}},
        }
        for case, (packages, looked_up) in cases.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "bun.lock": bun_lock_contents(workspaces, packages)}
                assert_osv_asked_about(self.run_checked_by_osv(locks, [Mock(stdout="")]), *looked_up, ecosystem="npm")

    @kills.replace(
        _is_classic,
        "except OSError, ValueError:",
        "except FileNotFoundError, ValueError:",
        "a yarn.lock that cannot be read stops the run",
        raises="PermissionError: [Errno 13] Permission denied: '/yarn.lock'",
        case="a yarn.lock without read permission",
    )
    @kills.replace(
        _is_classic,
        "except OSError, ValueError:",
        "except OSError:",
        "a yarn.lock that is not UTF-8 stops the run",
        raises="UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
        case="a yarn.lock that is not UTF-8",
    )
    @staleness_disabled()
    def test_an_unreadable_yarn_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a yarn lock that cannot be read is warned about, and a pin on a member's name is looked up."""
        lock = SCAN_ROOT / "yarn.lock"
        for case, error in {
            "a yarn.lock without read permission": PermissionError(13, "Permission denied", str(lock)),
            "a yarn.lock that is not UTF-8": UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        }.items():
            with self.subTest(case):
                self.files.read_errors[lock] = error
                mock_post = self.run_checked_by_osv({lock: ""}, _yarn_runs(Mock(stdout="")))
                self.assert_unreadable_file_logged(lock, FileContent.WORKSPACE_LINKS, error)
                assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(
        package_manager._Workspace.links,
        "WorkspaceLinks(lock.links(checked.file).names & members)",
        "lock.links(checked.file)",
        "Update-time takes each dependency missing from an outdated lock for a link, though it does not name a member",
        case="link",
    )
    @kills.replace(
        _ClassicYarnLock.read,
        "each.strip().strip('\"')",
        "each.strip()",
        "yarn 1 quotes a scoped name in its lock, and Update-time takes that name's range for missing",
        case="registry release",
    )
    @staleness_disabled()
    def test_classic_yarn_links_a_member_where_its_lock_lacks_the_range(self):
        """Test that a pin missing from yarn 1's lock is linked where it names a member, and looked up otherwise."""
        clipboard = ("clipboard", "2.0.11")
        # yarn 1 quotes a key that starts with a scope, as it writes `"@acme/a@0.1.0":`.
        fetched = '"@acme/a@0.1.0":\n  version "0.1.0"\n'
        cases = {"link": ("", [clipboard]), "registry release": (fetched, [("@acme/a", "0.1.0"), clipboard])}
        dependent = '{"dependencies": {"@acme/a": "0.1.0", "clipboard": "2.0.11"}}'
        for case, (entries, looked_up) in cases.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "yarn.lock": f"# yarn lockfile v1\n\n\n{entries}"}
                runs = [Mock(stdout="1.22.22\n")]
                mock_post = self.run_checked_by_osv(locks, runs, dependent=dependent, member="@acme/a")
                assert_osv_asked_about(mock_post, *looked_up, ecosystem="npm")
                self.assert_none_logged(message_of(Logger.unreadable_file), "unreadable lock")

    @kills.replace(
        _YarnLock.links,
        '.startswith(f"{name}@workspace:")',
        '.startswith(f"{name}@file:")',
        "a dependency yarn's lock links to a member is checked against the npm registry",
        case="link",
    )
    @kills.replace(
        _YarnLock._resolved,
        "if self._entry_resolution(key).endswith(locator_end)",
        "if self._entry_resolution(key)",
        "the dependencies of another entry than the project's workspace are taken for the project's",
        case="link",
    )
    @kills.replace(
        _YarnLock.links,
        '.startswith(f"{name}@workspace:")',
        '.startswith(f"{name}@")',
        "every dependency yarn's lock resolves is taken for a link to a member",
        case="registry release",
    )
    @staleness_disabled()
    def test_yarn_links_a_member_where_its_lock_says_so(self):
        """Test that a pin yarn's lock links to a member is not looked up, while one it locks a release of is."""
        clipboard = ("clipboard", "2.0.11")
        cases = {
            "link": ('"a@npm:0.1.0, a@workspace:packages/a"', "a@workspace:packages/a", [clipboard]),
            "registry release": ('"a@npm:0.1.0"', "a@npm:0.1.0", [("a", "0.1.0"), clipboard]),
        }
        for case, (key, resolution, looked_up) in cases.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "yarn.lock": _yarn_lock(key, resolution)}
                mock_post = self.run_checked_by_osv(locks, _yarn_runs(Mock(stdout="")))
                assert_osv_asked_about(mock_post, *looked_up, ecosystem="npm")

    @kills.replace(
        yaml_lock,
        "(document := parse_last(read_text(path))) is None",
        "(document := parse_last(read_text(path))) is False",
        "a pnpm-lock.yaml that does not parse stops the run",
        raises="TypeError: 'NoneType' object is not subscriptable",
    )
    @staleness_disabled()
    def test_an_unreadable_pnpm_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a pnpm lock that does not parse is warned about, and a pin on a member's name is looked up."""
        mock_post = self.run_in_pnpm_workspace("[")
        error = "it does not hold the YAML pnpm writes"
        self.assert_unreadable_file_logged(SCAN_ROOT / "pnpm-lock.yaml", FileContent.WORKSPACE_LINKS, error)
        assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(
        marker_policy.CheckedFile.linked_to,
        "links.holds,",
        "lambda _declaration: False,",
        "a warning scope on a dependency on a workspace member is judged as on a registry dependency",
    )
    def test_a_warning_scope_on_a_dependency_on_a_member_is_reported(self):
        """Test that a warning scope on a dependency the package manager links to a member is reported."""
        dependent = {"dependencies": {"a": "*"}, "update-time": {"dependencies": {"a": "ignore[yanked]"}}}
        package_json = self.run_in_workspace(json.dumps(dependent, indent=2))
        self.assert_redundant_directive_logged(Cause.WORKSPACE_MEMBER, "a", Location(package_json, 3), "ignore[yanked]")


def _npm_package_lock(registry_copies: dict[str, JSON], name: str = "package-lock.json") -> dict[Path, str]:
    """Return an npm lock at the workspace root, linking the member `a`, with the registry copies besides."""
    member_link = {"resolved": "packages/a", "link": True}
    packages = {"": {"workspaces": ["packages/*"]}, "node_modules/a": member_link, **registry_copies}
    return {SCAN_ROOT / name: json.dumps({"lockfileVersion": 3, "packages": packages})}


def _pnpm_lock_yaml(version_of_a: str) -> str:
    """Return a pnpm-lock.yaml locking `a` for the member `b` at the version."""
    importer = (
        f"  packages/b:\n    dependencies:\n      a:\n        specifier: 0.1.0\n        version: {version_of_a}\n"
    )
    return f"lockfileVersion: '9.0'\nimporters:\n{importer}"


def _yarn_lock(key_of_a: str, resolution_of_a: str) -> str:
    """Return a yarn.lock of modern yarn, in which `b` depends on `a`, and the entry under the key resolves `a`.

    yarn sorts the entries by key, so the entry of `a` comes before the workspace entry of `b`.
    """
    member = '"b@workspace:packages/b":\n  resolution: "b@workspace:packages/b"\n  dependencies:\n    a: "npm:0.1.0"\n'
    return f'__metadata:\n  version: 10\n\n{key_of_a}:\n  resolution: "{resolution_of_a}"\n\n{member}'


# A package.json pinning the member `a` on line 3, and the registry's `clipboard` on line 4.
_A_AND_CLIPBOARD: Final[str] = '{\n  "dependencies": {\n    "a": "0.1.0",\n    "clipboard": "2.0.11"\n  }\n}\n'

# The entry of an npm lock installing a registry release of `a` for the member `b`.
_REGISTRY_COPY_OF_A: Final[dict[str, JSON]] = {
    "packages/b/node_modules/a": {"version": "3.0.1", "resolved": "https://registry.npmjs.org/a/-/a-3.0.1.tgz"}
}


class UpdateMarkerTest(_PackageJsonFilesTestCase, NoUpdateTestCase):
    """Unit tests for the markers that steer the update of a package.json dependency."""

    lock_file_name = "package-lock.json"

    def test_a_directive_steering_the_update_is_reported_as_deciding_nothing(self):
        """Test that each directive steering the update is reported as redundant, saying why, with or without a lock."""
        locked = self.lock_file(SCAN_ROOT)
        cases = {
            "ignore[update] on a range": (locked, "^2.0.11", "ignore[update]", Cause.MANAGER_RESOLVES_THE_VERSION),
            "ignore[update] on an exact pin": (locked, "2.0.11", "ignore[update]", Cause.MANAGER_RESOLVES_THE_VERSION),
            "bound": (locked, "^2.0.11", "allow[update<3]", bound_decides_nothing(Cause.MANAGER_RESOLVES_THE_VERSION)),
            "cooldown": (locked, "^2.0.11", "set[cooldown=30]", Cause.COOLDOWN_PER_RUN),
            "ignore[update] without a lock file": ({}, "^2.0.11", "ignore[update]", Cause.NO_LOCK_FILE),
        }
        for case, (files, spec, directive, reason) in cases.items():
            with self.subTest(case):
                self.files.replace_all(files)
                package_json = self.write_package_json(self.clipboard_contents(directive, spec))
                self.mock_run.side_effect = _npm_runs(*_npm_no_update()) if files else []
                self.get.return_value = self.registry_doc("2.0.11", FRESH_DATE.isoformat())
                _update_package_jsons()
                self.assert_redundant_directive_logged(reason, "clipboard", Location(package_json, 4), directive)

    @kills.replace(
        _catalog_policy,
        "return NO_LOCK_FILE_POLICY",
        "return MARKER_POLICY",
        "a marker in the catalog of a pnpm workspace without a lock file is judged as if pnpm ran for it",
        case="without a lock file",
    )
    @kills.replace(
        _catalog_policy,
        "if (choice := choice_in_directory(directory)) is not None and choice.names_more_than_one_manager():",
        "if (choice := choice_in_directory(directory)) is None:",
        "a marker in a pnpm catalog beside the files of another manager is judged as if pnpm ran for it",
        case="beside the files of another manager",
    )
    def test_a_directive_steering_the_update_of_a_pnpm_catalog_entry_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` on a pnpm catalog's entry is reported as redundant, saying why."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        cases: dict[str, tuple[dict[str, str], Cause]] = {
            "without a lock file": ({}, Cause.NO_LOCK_FILE),
            "beside the files of another manager": ({"bun.lock": ""}, Cause.MORE_THAN_ONE_MANAGER),
        }
        for case, (other_files, reason) in cases.items():
            with self.subTest(case):
                files = {workspace_file: "catalog:\n  clipboard: ^2.0.11  # update-time: ignore[update]\n"}
                self.files.replace_all(files | {SCAN_ROOT / name: text for name, text in other_files.items()})
                _find_workspace_files(self.mock_glob, workspace_file)
                self.mock_run.side_effect = _pnpm_runs(Mock(stdout="[]"), Mock(stdout=""), Mock(stdout="[]"))
                self.get.return_value = self.registry_doc("2.0.11", FRESH_DATE.isoformat())
                _update_package_jsons()
                location = Location(workspace_file, 2)
                self.assert_redundant_directive_logged(reason, "clipboard", location, "ignore[update]")

    @kills.replace(
        yarn.yarnrc_policy,
        "each.policy for",
        "MARKER_POLICY for",
        "a marker in a .yarnrc.yml is judged as if yarn ran, where it does not",
    )
    def test_a_directive_steering_the_update_of_a_yarn_catalog_entry_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` on a .yarnrc.yml's catalog entry is reported where yarn does not run."""
        yarnrc, package_json = SCAN_ROOT / ".yarnrc.yml", SCAN_ROOT / "package.json"
        self.files.replace_all(
            {
                yarnrc: "catalog:\n  clipboard: ^2.0.11  # update-time: ignore[update]\n",
                package_json: '{"packageManager": "yarn@4.18.1", "dependencies": {"clipboard": "catalog:"}}',
            }
        )
        _find_workspace_files(self.mock_glob, yarnrc, package_json)
        self.get.return_value = self.registry_doc("2.0.11", FRESH_DATE.isoformat())
        _update_package_jsons()
        self.mock_run.assert_not_called()
        location = Location(yarnrc, 2)
        self.assert_redundant_directive_logged(
            Cause.NO_LOCK_FILE, "clipboard", location, "ignore[update]", among_others=True
        )

    @kills.delete(
        marker_policy._unchecked_scopes,
        " is not None",
        "the warning on a dependency of the unnamed catalog says the npm registry does not serve a release for it",
    )
    @kills.force_none(
        yarn,
        "lambda root: catalogs_of(CatalogsYaml.readable(root / _YARNRC))",
        "Update-time does not read a yarn workspace's catalogs, and says it does not find a dependency's entry",
    )
    def test_a_warning_scope_on_a_dependency_of_a_scanned_catalog_is_reported_as_checked_at_the_catalog(self):
        """Test that an `ignore[yanked]` on a `catalog:` dependency is reported where a scanned .yarnrc.yml holds it."""
        yarn_root = {
            SCAN_ROOT / "package.json": '{"packageManager": "yarn@4.18.1", "workspaces": ["a"]}',
            SCAN_ROOT / ".yarnrc.yml": "catalog:\n  clipboard: 2.0.11\n",
        }
        location = Location(self.run_on_catalog_dependency("catalog:", yarn_root), 4)
        self.assert_redundant_directive_logged(Cause.CHECKED_AT_THE_CATALOG, "clipboard", location, "ignore[yanked]")

    def run_on_catalog_dependency(self, spec: str, root: dict[Path, str] | None = None) -> Path:
        """Run Update-time on a member declaring `clipboard` as the spec, and return the member's path."""
        pnpm_root = {SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - a\ncatalog:\n  clipboard: 2.0.11\n"}
        self.files.replace_all(pnpm_root if root is None else root)
        package_json = self.write_package_json(self.clipboard_contents("ignore[yanked]", spec), SCAN_ROOT / "a")
        _update_package_jsons()
        return package_json

    @kills.replace(
        marker_policy.CheckedFile.judged_by,
        "catalogs.location_of(declaration) is None",
        "not catalogs.entries",
        "Update-time says it checks a `catalog:typo` dependency at a catalog that the workspace does not hold",
    )
    def test_a_warning_scope_on_a_dependency_of_a_catalog_the_workspace_does_not_hold_is_reported(self):
        """Test that an `ignore[yanked]` on a `catalog:typo` dependency is reported, the workspace lacking it."""
        location = Location(self.run_on_catalog_dependency("catalog:typo"), 4)
        self.assert_redundant_directive_logged(Cause.CATALOG_ENTRY_NOT_FOUND, "clipboard", location, "ignore[yanked]")

    @kills.replace(
        _binary_lock_policy,
        "return BINARY_LOCK_POLICY",
        "return NO_LOCK_FILE_POLICY",
        "a marker in a project locked in a binary bun.lockb is reported as one in a project without a lock",
        case="beside a binary lock",
    )
    @kills.replace(
        _update_package_jsons,
        "CheckedFile(file, MARKER_POLICY.policy_for_more_than_one_manager)",
        "CheckedFile(file, MARKER_POLICY)",
        "an `ignore[update]` in a project holding two managers' locks is reported as one npm decides",
        case="beside two managers' locks",
    )
    def test_an_ignore_update_where_no_manager_runs_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` beside a bun.lockb or two managers' locks is redundant."""
        cases = {
            "beside a binary lock": ({SCAN_ROOT / "bun.lockb": ""}, Cause.BINARY_LOCK),
            "beside two managers' locks": (
                {SCAN_ROOT / "pnpm-lock.yaml": "", SCAN_ROOT / "bun.lock": ""},
                Cause.MORE_THAN_ONE_MANAGER,
            ),
        }
        for case, (files, reason) in cases.items():
            with self.subTest(case):
                self.files.replace_all(files)
                package_json = self.write_package_json(self.clipboard_contents("ignore[update]"))
                self.get.return_value = self.registry_doc("2.0.11", FRESH_DATE.isoformat())
                _update_package_jsons()
                self.mock_run.assert_not_called()
                location = Location(package_json, 4)
                self.assert_redundant_directive_logged(
                    reason, "clipboard", location, "ignore[update]", among_others=True
                )


class MarkerTest(NoUpdateTestCase):
    """Unit tests for the markers the `update-time` field of a package.json names for its dependencies."""

    def test_a_directive_deciding_nothing_is_reported(self):
        """Test that each directive that decides nothing for a `package.json` dependency is reported, saying why."""
        cases = {
            "archived": ("^2.0.11", "ignore[archived]", Cause.NO_ARCHIVAL_SIGNAL),
            "archived on an exact pin": ("2.0.11", "ignore[archived]", Cause.NO_ARCHIVAL_SIGNAL),
            "yanked on a range": ("^2.0.11", "ignore[yanked]", Cause.NO_VERSION_TO_CHECK_FOR_A_YANK),
            "vulnerable on a range": (
                "^2.0.11",
                "set[vulnerability-level=none]",
                Cause.NO_VERSION_TO_CHECK_FOR_A_VULNERABILITY,
            ),
            "hash drift": ("^2.0.11", "allow[hash-drift]", Cause.NO_HASH_PIN),
            "floating pin on an exact pin": ("2.0.11", "allow[floating-pin]", Cause.PIN_NOT_FLOATING),
            "floating pin on a range": ("^2.0.11", "allow[floating-pin]", Cause.RANGE_NEVER_PINNED),
        }
        for case, (spec, directive, reason) in cases.items():
            with self.subTest(case=case):
                package_json = self.run_on_marker(directive, spec)
                self.assert_redundant_directive_logged(reason, "clipboard", Location(package_json, 4), directive)

    def run_on_marker(self, marker: str, spec: str = "^2.0.11") -> Mock:
        """Run Update-time on a package.json whose `clipboard` entry the marker steers, its newest release recent."""
        return self.run_on_package_json(self.clipboard_contents(marker, spec))

    def test_a_warning_scope_is_reported_for_a_dependency_the_registry_serves_no_release_for(self):
        """Test that each warning scope is reported for a dependency whose spec does not name a registry release."""
        spec = "git+https://github.com/zenorocha/clipboard.js.git"
        for directive in ("set[stale-after=0]", "ignore[yanked]", "set[vulnerability-level=none]", "ignore[archived]"):
            with self.subTest(directive=directive):
                package_json = self.run_on_marker(directive, spec)
                self.assert_redundant_directive_logged(
                    Cause.NO_NPM_RELEASE, "clipboard", Location(package_json, 4), directive
                )

    @kills.replace(
        _report_undeclared_references,
        "steers_the_update=False",
        "steers_the_update=True",
        "an `ignore[update]` on an undeclared dependency is said to hold the update back",
    )
    def test_a_marker_naming_an_entry_its_section_does_not_declare_is_reported(self):
        """Test that an `ignore[update]` on a name its section does not declare is recognised and reported."""
        location = Location(self.run_on_undeclared_markers('"lodash": "ignore[update]"'), 5)
        self.assert_redundant_directive_logged(Cause.UNDECLARED_DEPENDENCY, "lodash", location, "ignore[update]")
        self.assert_recognised_marker_logged("lodash", location, Marker(ignored_scopes=Scope.UPDATE))
        self.assert_recognised_marker_spelled('{"dependencies": {"lodash": "ignore[update]"}}')
        self.assert_no_ignored_logged()

    def run_on_undeclared_markers(self, markers: str) -> Mock:
        """Run Update-time on a package.json whose field holds the JSON members under `dependencies`, on line 5."""
        contents = (
            '{\n  "dependencies": {"clipboard": "^2.0.11"},\n  "devDependencies": {"is-number": "^7.0.0"},\n'
            f'  "update-time": {{\n    "dependencies": {{{markers}}}\n  }}\n}}\n'
        )
        return self.run_on_package_json(contents)

    @kills.delete(
        PackageJson._catalogs,
        " | marked.keys()",
        "a marker under a named catalog the file does not declare goes unreported",
    )
    @kills.replace(
        PackageJson.undeclared_references,
        "*section",
        "section[0]",
        "an undeclared catalog entry's marker is reported at the file rather than at its line",
    )
    def test_a_marker_naming_a_catalog_the_file_does_not_declare_is_reported(self):
        """Test that a marker under a named catalog that the file does not declare is reported as redundant."""
        directive = "set[stale-after=0]"
        field = {"workspaces": {"catalogs": {"ghost": {"lodash": directive}}}}
        contents = json.dumps({"workspaces": {"catalog": {"clipboard": "^2.0.11"}}, "update-time": field}, indent=2)
        location = Location(self.run_on_package_json(contents), 11)
        self.assert_redundant_directive_logged(Cause.UNDECLARED_DEPENDENCY, "lodash", location, directive)

    def test_a_marker_in_a_file_npm_does_not_run_for_is_reported(self):
        """Test that a marker in a package.json that does not declare dependencies is reported as redundant."""
        contents = (
            '{\n  "name": "app",\n  "update-time": {\n    "dependencies": {"lodash": "set[stale-after=0]"}\n  }\n}\n'
        )
        package_json = _discover_package_json(self.mock_glob, contents)
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.get.assert_not_called()
        location = Location(package_json, 4)
        self.assert_redundant_directive_logged(Cause.UNDECLARED_DEPENDENCY, "lodash", location, "set[stale-after=0]")

    @kills.delete(
        _report_undeclared_references,
        "marker.invalid_item is None and ",
        "an unreadable item on an undeclared dependency is reported as redundant as well as invalid",
        case="an unreadable item",
    )
    @kills.replace(
        _marker,
        "if not isinstance(directives, str):",
        "if directives is None:",
        "a marker that is not a string stops the run",
        raises="TypeError: expected string or bytes-like object, got 'list'",
        case="a value that is not a string",
    )
    def test_an_undeclared_marker_that_cannot_be_read_is_reported_as_invalid(self):
        """Test that an unreadable marker on an undeclared dependency is reported as invalid, not as redundant."""
        for case, (value, item) in {
            "a value that is not a string": ('["ignore"]', "update-time.dependencies.lodash"),
            "an unreadable item": ('"ignore[stlae]"', "stlae"),
        }.items():
            with self.subTest(case=case):
                package_json = self.run_on_undeclared_markers(f'"lodash": {value}')
                self.assert_invalid_bracket_item_logged("lodash", Location(package_json, 5), item)

    @kills.replace(
        _marker,
        "if marker.raw else marker",
        "if directives else marker",
        "the Recognised line names a reference whose value in the field does not hold a directive",
    )
    def test_an_undeclared_marker_without_a_directive_is_not_reported(self):
        """Test that an undeclared dependency's marker holding text without a directive is left unreported."""
        package_json = self.run_on_undeclared_markers('"lodash": "pinned on purpose", "left-pad": "set[stale-after=0]"')
        self.assert_redundant_directive_logged(
            Cause.UNDECLARED_DEPENDENCY, "left-pad", Location(package_json, 5), "set[stale-after=0]"
        )
        self.assert_none_logged(message_of(Logger.recognised_marker), "recognised marker", dependency="lodash")

    def test_a_field_of_the_wrong_shape_is_reported_as_invalid_and_the_check_still_runs(self):
        """Test that an `update-time` field or section that is not an object is reported as invalid, and checked."""
        for case, field in {"field": '"ignore"', "section": '{"dependencies": "ignore"}'}.items():
            with self.subTest(case=case):
                contents = (
                    '{\n  "name": "app",\n  "dependencies": {\n    "clipboard": "^2.0.11"\n  },\n'
                    f'  "update-time": {field}\n}}\n'
                )
                location = Location(self.run_on_package_json(contents, STALE_DATE), 4)
                self.assert_invalid_bracket_item_logged(
                    "clipboard", location, "update-time.dependencies.clipboard", among_others=True
                )
                self.assert_stale_dependency_logged("clipboard", "2.0.11", location, among_others=True)
                self.assertEqual(len(self.records(WARNING)), 2)

    def test_a_marker_steers_the_entry_of_its_own_section_alone(self):
        """Test that a marker under `dependencies` leaves the name `devDependencies` declares as well warned about."""
        contents = (
            "{\n"
            '  "dependencies": {\n    "clipboard": "^2.0.11"\n  },\n'
            '  "devDependencies": {\n    "clipboard": "^2.0.11"\n  },\n'
            '  "update-time": {"dependencies": {"clipboard": "set[stale-after=0]"}}\n'
            "}\n"
        )
        package_json = self.run_on_package_json(contents, STALE_DATE)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 6))
        self.assert_no_staleness_warning_logged("clipboard", Location(package_json, 3))

    def test_an_ignore_update_on_an_exact_pin_is_not_reported_as_holding_the_update_back(self):
        """Test that an `ignore[update]` on an exact pin is not reported as holding the update back."""
        package_json = self.run_on_marker("ignore[update]", "2.0.11")
        marker = Marker(ignored_scopes=Scope.UPDATE)
        self.assert_recognised_marker_logged("clipboard", Location(package_json, 4), marker)
        self.assert_no_ignored_logged()
