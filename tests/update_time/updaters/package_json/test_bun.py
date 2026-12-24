"""Unit tests for the package.json updater running bun."""

import json
import os
from pathlib import Path
from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.yank import Yank
from update_time.io.log import FileContent, Logger
from update_time.manifests import package_json as package_json_manifest
from update_time.manifests.package_json import is_workspace_member
from update_time.package_managers.node.bun import (
    _bun_locked_versions,
    _bunfig_sets_a_cooldown,
    _global_bunfig_sets_a_cooldown,
)
from update_time.package_managers.node.project_update import ProjectUpdate
from update_time.primitives.location import Location
from update_time.updaters.update_package_json import _catalog_versions, _update_package_jsons
lazy from update_time.formats.json import JSON
lazy from update_time.primitives.command import Command

from tests.environment import patch_environ
from tests.http_mocks import patch_get
from tests.process_mocks import executed_commands
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.lock_files.lock_file_contents import bun_lock_contents
from tests.update_time.sources.npm_answers import npm_registry
from tests.update_time.updaters.scanning import PACKAGE_JSON

from .package_json_test_cases import (
    PACKAGE_RANGE,
    PACKAGE_REWRITE,
    PUBLISHED_1_1,
    WORKSPACE_ROOT_WITHOUT_DEPENDENCIES,
    UpdatedPackageJsonTestCase,
    bun_answer,
    bun_lock_at,
    bun_runs,
    package_lookup_responses,
)


class UpdateBunPackageJsonTest(UpdatedPackageJsonTestCase):
    """Unit tests for updating a bun-managed package.json (detected via its bun.lock)."""

    lock_file_name = "bun.lock"

    @patch_get(package_lookup_responses())
    def test_update(self):
        """Test that bun updates every workspace under the cooldown, and each version it moved in bun.lock is logged."""
        lock = SCAN_ROOT / self.lock_file_name
        package_json = self.write_package_json(PACKAGE_RANGE)
        self.files[lock] = bun_lock_at(package="1.0")
        self.mock_run.side_effect = self.update_stub(lock, bun_lock_at(package="1.1"), bun_runs(Mock(stdout="")))
        _update_package_jsons()
        self.assert_bun_updated()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")
        self.assert_no_warnings_logged()

    @patch_get(package_lookup_responses())
    def test_root_run_logs_the_new_version_of_a_member_at_the_member(self):
        """Test that the root's run logs the version bun moved for a member at the member's package.json, alone."""
        lock = SCAN_ROOT / self.lock_file_name
        workspaces = {"": {}, "packages/a": {"name": "a", "dependencies": {"package": "^1.0.0"}}}
        self.files[lock] = bun_lock_contents(workspaces, {"package": "package@1.0"})
        root = self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        member = self.write_package_json(PACKAGE_RANGE, SCAN_ROOT / "packages/a")
        after = bun_lock_contents(workspaces, {"package": "package@1.1"})
        self.mock_run.side_effect = self.update_stub(lock, after, bun_runs(Mock(stdout=""), Mock(stdout="")))
        _update_package_jsons()
        self.assert_bun_updated()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(member, 3), changes="Changelog")
        self.assert_updated_by_the_workspace_root_logged(member, "bun", root)

    @kills.replace(is_workspace_member, "_without_braces(pattern)", "[pattern]", case="braces")
    @kills.replace(package_json_manifest, "(?P<choices>[^{}]*)", "(?P<choices>[^}]*)", case="nested braces")
    @patch_get(package_lookup_responses())
    def test_a_member_a_brace_pattern_names_is_updated_by_the_root(self):
        """Test that bun runs at the root alone for a member that a brace pattern of the root's workspaces names."""
        lock = SCAN_ROOT / self.lock_file_name
        workspaces = {"": {}, "packages/a": {"name": "a", "dependencies": {"package": "^1.0.0"}}}
        for case, pattern in {"braces": "packages/{a,b}", "nested braces": "packages/{b,{c,a}}"}.items():
            with self.subTest(case):
                self.files[lock] = bun_lock_contents(workspaces, {"package": "package@1.0"})
                root = self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES.replace("packages/*", pattern))
                member = self.write_package_json(PACKAGE_RANGE, SCAN_ROOT / "packages/a")
                self.mock_run.reset_mock()
                self.mock_run.side_effect = self.update_stub(
                    lock, self.files[lock], bun_runs(Mock(stdout=""), Mock(stdout=""))
                )
                _update_package_jsons()
                self.assert_bun_updated()
                self.assert_updated_by_the_workspace_root_logged(member, "bun", root)

    @kills.delete(ProjectUpdate.log_moved_versions, " if each.location not in reported")
    @patch_get(package_lookup_responses())
    def test_new_version_of_a_catalog_dependency_is_logged_once_at_the_catalog(self):
        """Test that the version bun moved for a `catalog:testing` dependency is logged once, at the catalog."""
        catalogs: dict[str, JSON] = {"catalogs": {"testing": {"package": "^1.0.0"}}}
        root, workspaces = self.write_catalog_workspace("catalog:testing", catalogs, "1.0")
        after = bun_lock_contents(workspaces, {"package": "package@1.1"})
        lock = SCAN_ROOT / self.lock_file_name
        self.mock_run.side_effect = self.update_stub(lock, after, bun_runs(Mock(stdout=""), Mock(stdout="")))
        _update_package_jsons()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(root, 8), changes="Changelog")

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

    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.1": "broken"})))
    def test_a_catalog_entry_is_checked_at_the_version_its_members_lock_where_the_root_declares_its_package(self):
        """Test that a catalog entry is checked at its members' version, not at the root's own dependency's."""
        root = self.run_on_a_root_depending_on_its_catalogs_package("catalog:")
        self.assert_yanked_dependency_logged("package", "1.1", Location(root, 7), Yank(yanked=True, reason="broken"))

    def run_on_a_root_depending_on_its_catalogs_package(self, spec: str) -> Path:
        """Run on a root whose catalog and own dependency name `package`, and return the root's package.json.

        The root locks `package` at 2.0, and the members declare it as the spec and lock it at 1.1.
        """
        root, workspaces = self.write_catalog_workspace(spec, {"catalog": {"package": "^1.0.0"}}, "1.1")
        self.files[root] = json.dumps(json.loads(self.files[root]) | {"dependencies": {"package": "^2.0.0"}}, indent=2)
        workspaces[""] = {"dependencies": {"package": "^2.0.0"}}
        packages = {"package": "package@2.0", "a/package": "package@1.1", "b/package": "package@1.1"}
        self.files[SCAN_ROOT / self.lock_file_name] = bun_lock_contents(workspaces, packages)
        self.mock_run.side_effect = bun_runs(Mock(stdout=""), Mock(stdout=""))
        _update_package_jsons()
        return root

    @kills.delete_statement(_catalog_versions, "versions.setdefault(entry_reference.location, set())")
    @patch_get(Mock(return_value=npm_registry({}, deprecated={"2.0": "broken"})))
    def test_a_catalog_entry_no_member_takes_is_not_checked_at_the_version_of_the_roots_own_dependency(self):
        """Test that a catalog entry no member takes its version from goes unchecked, not checked at the root's."""
        root = self.run_on_a_root_depending_on_its_catalogs_package("^1.0.0")
        self.assert_yanked_dependency_logged("package", "2.0", Location(root, 11), Yank(yanked=True, reason="broken"))

    @patch_get(package_lookup_responses())
    def test_range_bun_rewrote_in_a_catalog_is_logged_once_at_the_catalog(self):
        """Test that a catalog's range bun rewrote, with the version it locks unmoved, is logged at the catalog once."""
        root, _workspaces = self.write_catalog_workspace("catalog:", {"catalog": {"package": "^1.0.0"}}, "1.1")
        rewritten = self.files[root].replace("^1.0.0", "^1.1.0")
        self.mock_run.side_effect = self.update_stub(root, rewritten, bun_runs(Mock(stdout=""), Mock(stdout="")))
        _update_package_jsons()
        self.assert_range_rewrite_logged(manager="bun", location=Location(root, 7), **PACKAGE_REWRITE)

    @kills.delete(_bun_locked_versions, ", partial(_LOG.unreadable_file, content=FileContent.LOCKED_VERSIONS)")
    def test_unreadable_lock_is_warned_about_and_no_version_logged(self):
        """Test that a bun.lock unreadable after the update is warned about, and the run does not log a version."""
        lock = SCAN_ROOT / self.lock_file_name
        denied = PermissionError(13, "Permission denied", str(lock))
        self.files.replace_all({lock: bun_lock_at(package="1.0")})

        def update(command: Command, **_kwargs: object) -> Mock:
            """Answer bun's version, and leave the lock unreadable after the update."""
            if command[1:] != ("--version",):
                self.files.read_errors = {lock: denied}
            return bun_answer(command)

        self.mock_run.side_effect = update
        self.write_package_json(PACKAGE_RANGE)
        _update_package_jsons()
        self.assert_unreadable_file_logged(lock, FileContent.LOCKED_VERSIONS, str(denied))
        self.assert_no_new_version_logged()

    @kills.replace(
        _bunfig_sets_a_cooldown,
        "_BUNFIG_COOLDOWN in install",
        "bool(install)",
        case="the project's, setting something else",
    )
    @kills.delete(
        _global_bunfig_sets_a_cooldown,
        "xdg_config_home if xdg_config_home.is_absolute() else ",
        case="the one in XDG_CONFIG_HOME",
    )
    @kills.replace(
        _global_bunfig_sets_a_cooldown,
        "xdg_config_home.is_absolute()",
        "xdg_config_home != Path()",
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
                    self.assert_none_logged(Logger.cooldown_already_set, "cooldown already set")
                else:
                    self.assert_cooldown_already_set_logged(PACKAGE_JSON, "bun minimumReleaseAge")

    def run_beside_bunfig(self, bunfig: Path, contents: str, environment: dict[str, str]) -> None:
        """Run the update of a package.json beside a bun.lock and the bunfig.toml, in the environment given.

        The environment is the test run's without XDG_CONFIG_HOME, plus the variables given.
        """
        without_xdg_config_home = {name: value for name, value in os.environ.items() if name != "XDG_CONFIG_HOME"}
        with patch_environ(without_xdg_config_home | environment, clear=True):
            self.mock_run.reset_mock()
            self.files.replace_all({bunfig: contents, SCAN_ROOT / self.lock_file_name: bun_lock_at(package="1.0")})
            self.write_package_json(PACKAGE_RANGE)
            self.mock_run.side_effect = bun_answer
            _update_package_jsons()

    @kills.uncache(_global_bunfig_sets_a_cooldown)
    def test_unreadable_global_bunfig_is_warned_about_once(self):
        """Test that a global bunfig.toml that Update-time cannot read is warned about once, however many projects."""
        global_bunfig = Path("/home/.bunfig.toml")
        projects = [SCAN_ROOT / "a", SCAN_ROOT / "b"]
        without_xdg_config_home = {name: value for name, value in os.environ.items() if name != "XDG_CONFIG_HOME"}
        with patch_environ(without_xdg_config_home | {"HOME": "/home"}, clear=True):
            self.files.replace_all(
                {global_bunfig: "[install\n"} | {project / self.lock_file_name: bun_lock_at() for project in projects}
            )
            self.mock_glob.return_value = [self.write_package_json(PACKAGE_RANGE, project) for project in projects]
            self.mock_run.side_effect = bun_answer
            _update_package_jsons()
        updates = [command for command in executed_commands(self.mock_run) if command[1] == "update"]
        self.assertEqual(len(updates), len(projects))
        unclosed_error = "Expected ']' at the end of a table declaration (at line 1, column 9)"
        self.assert_unreadable_file_logged(global_bunfig, FileContent.BUN_COOLDOWN, unclosed_error)

    @kills.force_false(
        _bunfig_sets_a_cooldown,
        "not isinstance(install, dict)",
        raises="TypeError: argument of type 'int' is not a container or iterable",
        case="the project's, whose install is not a table",
    )
    @kills.replace(
        _bunfig_sets_a_cooldown,
        "(OSError, ValueError)",
        "ValueError",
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
