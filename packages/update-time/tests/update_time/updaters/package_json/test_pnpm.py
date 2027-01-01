"""Unit tests for the package.json updater running pnpm."""

import json
import subprocess  # nosec
from typing import Final
from unittest.mock import Mock
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.yank import Yank
from update_time.io.log import (
    Logger,
    NotRunCause,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _LogMethod,  # simplint: ignore[private-import-path] # annotates with it
)
from update_time.manifests.catalogs_yaml import CatalogsYaml
from update_time.package_managers import manager_version
from update_time.package_managers.manager_version import rules_out_the_update
from update_time.package_managers.node import pnpm
from update_time.package_managers.node.marker_policy import CheckedFile
from update_time.package_managers.node.package_manager import _can_update, _Workspace
from update_time.package_managers.node.pnpm import _pnpm_projects
from update_time.package_managers.node.pnpm_workspace import update_pnpm_workspace
from update_time.package_managers.node.project_update import log_updates
from update_time.primitives.command import Command
from update_time.primitives.location import Location
from update_time.primitives.timestamp import MINUTES_PER_DAY
from update_time.updaters.update_package_json import _locked_versions_of, _update_package_jsons

from tests.http_mocks import patch_get
from tests.process_mocks import executed_commands
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_fields import not_run
from tests.update_time.io.log_messages import manager_not_on_path, manager_too_old
from tests.update_time.sources.npm_answers import npm_registry
from tests.update_time.updaters.scanning import PACKAGE_JSON

from .package_json_test_cases import (
    GIT_DEPENDENCY,
    MINIMATCH_REWRITE,
    PACKAGE_RANGE,
    PACKAGE_REWRITE,
    PUBLISHED_1_1,
    YOUNG_PIN,
    UpdatedPackageJsonTestCase,
    assert_manager_called,
    declared_twice,
    exempting_update,
    find_workspace_files,
    listed_update,
    package_lookup_responses,
    pnpm_runs,
    pnpm_unmoved,
    registry_publishing_a_young_version,
)

# The options Update-time passes pnpm to apply the default cooldown.
_PNPM_COOLDOWN_OPTIONS: Final[tuple[str, ...]] = (
    f"--config.minimumReleaseAge={COOLDOWN.default * MINUTES_PER_DAY}",
    "--config.trustLockfile=true",
)
_PNPM_LIST: Final[Command] = Command("pnpm", "list", "--json", "--depth=0", "--lockfile-only")


class UpdatePnpmPackageJsonTest(UpdatedPackageJsonTestCase):
    """Unit tests for updating a pnpm-managed package.json (detected via the corepack `packageManager` field)."""

    lock_file_name = "pnpm-lock.yaml"
    exemption_option = "--config.minimumReleaseAgeExclude="

    @patch_get(package_lookup_responses())
    def test_update(self):
        """Test that a dev dependency the update moved in the lock file is logged, using pnpm's list JSON shape."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = pnpm_runs(
            *listed_update(_pnpm_lock("devDependencies", package="1.0"), _pnpm_lock("devDependencies", package="1.1"))
        )
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_path_logged(package_json)
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json), changes="Changelog")
        self.assert_no_warnings_logged()

    def create_package_json(
        self, contents: str = json.dumps({"packageManager": "pnpm@9.15.0", **GIT_DEPENDENCY})
    ) -> Path:
        """Create a package.json in the root directory, declaring pnpm as its package manager."""
        return self.write_package_json(contents)

    def assert_pnpm_called(self, *, cooldown: bool = True, directory: Path = SCAN_ROOT) -> None:
        """Assert pnpm list, update, and list were called in the directory (with the cooldown options when expected)."""
        cooldown_options = _PNPM_COOLDOWN_OPTIONS if cooldown else ()
        assert_manager_called(
            self.mock_run,
            _PNPM_LIST,
            Command("pnpm", "update", "-r", *cooldown_options),
            directory,
        )

    @kills.delete_statement(_pnpm_projects, "raise ValueError(not_objects)")
    def test_a_listing_with_a_project_that_is_not_an_object_is_warned_about_and_reports_no_version(self):
        """Test that a pnpm list output holding a project that is not an object is warned about, and pnpm updates."""
        self.create_package_json()
        after = _pnpm_lock("devDependencies", package="1.1")
        self.mock_run.side_effect = pnpm_runs(*listed_update(Mock(stdout="[1]"), after))
        _update_package_jsons()
        self.assert_logged(Logger.command_output_unreadable, command=_PNPM_LIST, error="its projects are not objects")
        self.assert_pnpm_called()
        self.assert_no_new_version_logged()

    @patch_get(package_lookup_responses())
    def test_a_workspace_root_without_dependencies_updates_its_members(self):
        """Test that pnpm runs at a root holding a pnpm-workspace.yaml, though its package.json declares nothing."""
        member = self.write_pnpm_workspace(PACKAGE_RANGE)
        before = _pnpm_workspace_listing("1.0")
        self.mock_run.side_effect = pnpm_runs(*listed_update(before, _pnpm_workspace_listing("1.1")))
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(member, 3), changes="Changelog")

    def write_pnpm_workspace(
        self, member: str | None, catalogs: str = "", root: str | None = '{"name": "root"}'
    ) -> Path:
        """Write a locked workspace for the scan to find, and return the path of its member's package.json, if any."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        self.files.replace_all(
            {workspace_file: f"packages:\n  - a\n{catalogs}", SCAN_ROOT / "pnpm-lock.yaml": "lockfileVersion: '9.0'\n"}
        )
        package_jsons = [] if root is None else [self.write_package_json(root)]
        path = SCAN_ROOT / "a" / "package.json"
        if member is not None:
            package_jsons.append(self.write_package_json(member, path.parent))
        scanned = {"package.json": package_jsons, "pnpm-workspace.yaml": [workspace_file]}
        self.mock_glob.side_effect = lambda pattern, **_kwargs: scanned.get(pattern, [])
        return path

    @patch_get(package_lookup_responses())
    def test_a_workspace_root_without_a_package_json_updates_its_members(self):
        """Test that pnpm runs at a workspace root that does not hold a package.json, and updates the members."""
        member = self.write_pnpm_workspace(PACKAGE_RANGE, root=None)
        self.mock_run.side_effect = pnpm_runs(
            *listed_update(_pnpm_workspace_listing("1.0"), _pnpm_workspace_listing("1.1"))
        )
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(member, 3), changes="Changelog")
        self.assert_updated_by_the_workspace_root_logged(member, "pnpm", SCAN_ROOT / "pnpm-workspace.yaml")

    @kills.delete_statement(_update_package_jsons, "locked_versions |= managed_root.locked_versions")
    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.1": "broken"})))
    def test_a_member_of_a_workspace_root_without_a_package_json_is_checked_at_the_version_pnpm_locks(self):
        """Test that a member's range is warned about where pnpm, run at a root without a package.json, locks it."""
        member = self.write_pnpm_workspace(PACKAGE_RANGE, root=None)
        self.mock_run.side_effect = pnpm_runs(
            *listed_update(_pnpm_workspace_listing("1.0"), _pnpm_workspace_listing("1.1"))
        )
        _update_package_jsons()
        self.assert_yanked_dependency_logged("package", "1.1", Location(member, 3), Yank(yanked=True, reason="broken"))

    @kills.replace(
        _can_update,
        "workspace.root_file(), _LOG)",
        'workspace.root / "package.json", _LOG)',
        case="not on the path, a member",
    )
    @kills.replace(
        rules_out_the_update,
        "manager_not_on_path(file, manager)\n        return True",
        "manager_not_on_path(file, manager)\n        return False",
        case="not on the path, no member",
        raises=StopIteration,
    )
    @kills.replace(manager_version, "(11, 23)", "(11, 22)", case="too old, a member", raises=StopIteration)
    @kills.replace(
        update_pnpm_workspace,
        "if not workspace.can_update():\n        return None",
        "if not workspace.can_update():\n        return ManagedPackageJson(None)",
        case="too old, no member",
    )
    @patch_get()
    def test_a_pnpm_that_cannot_run_is_reported_once_at_a_root_without_a_package_json(self, mock_get: Mock):
        """Test that a pnpm missing or too old is reported at the pnpm-workspace.yaml alone, and nothing is checked."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        type Error = tuple[_LogMethod[...], _Fields]
        not_on_path: Error = manager_not_on_path(workspace_file, "pnpm")
        too_old: Error = manager_too_old(workspace_file, "pnpm", "11.22.0", "11.23")
        version = [Command("pnpm", "--version")]
        # A catalog pinning one dependency, which the yank check looks up on the registry.
        catalog = "catalog:\n  package: 1.0.0\n"
        for case, (member, missing, commands, error) in {
            "not on the path, a member": (PACKAGE_RANGE, ("pnpm",), [], not_on_path),
            "not on the path, no member": (None, ("pnpm",), [], not_on_path),
            "too old, a member": (PACKAGE_RANGE, (), version, too_old),
            "too old, no member": (None, (), version, too_old),
        }.items():
            with self.subTest(case):
                self.leave_off_the_path(*missing)
                self.mock_run.reset_mock()
                self.mock_run.side_effect = [Mock(stdout="11.22.0\n")]
                self.write_pnpm_workspace(member, catalog, root=None)
                _update_package_jsons()
                self.assertEqual(executed_commands(self.mock_run), commands)
                self.assert_errors_logged(error)
                mock_get.assert_not_called()
                self.assert_no_warnings_logged()

    @kills.delete(update_pnpm_workspace, "not workspace.has_a_lock() or ", case="no lock file")
    @kills.force_false(update_pnpm_workspace, "choice.names_more_than_one_manager()", case="the locks of two managers")
    def test_pnpm_not_run_at_a_workspace_root_without_a_package_json(self):
        """Test that pnpm does not run at a pnpm-workspace.yaml without a lock, or beside the locks of two managers."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        for case, locks in {
            "no lock file": {},
            "the locks of two managers": {SCAN_ROOT / "pnpm-lock.yaml": "", SCAN_ROOT / "bun.lock": ""},
        }.items():
            with self.subTest(case):
                self.files.replace_all({workspace_file: "packages:\n  - a\n", **locks})
                find_workspace_files(self.mock_glob, workspace_file)
                self.mock_run.return_value = Mock(stdout="", stderr="")
                _update_package_jsons()
                self.mock_run.assert_not_called()

    @kills.replace(log_updates, "update.log_moved_versions(manager, ", 'update.log_moved_versions("npm", ')
    @patch_get(package_lookup_responses())
    def test_version_moved_back_is_logged_naming_pnpm(self):
        """Test that a locked version pnpm moved back is logged as moved back by pnpm."""
        package_json = self.create_package_json()
        self.mock_run.side_effect = pnpm_runs(*listed_update(_pnpm_lock(package="1.1"), _pnpm_lock(package="1.0")))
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
        self.mock_run.side_effect = pnpm_unmoved(untracked)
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
        self.mock_run.side_effect = self.update_stub(package_json, saved, pnpm_unmoved(locked))
        _update_package_jsons()
        self.assert_range_rewrite_logged(manager="pnpm", location=Location(package_json, 4), **MINIMATCH_REWRITE)

    def test_pnpm_detected_via_lockfile(self):
        """Test that a package.json with a sibling pnpm-lock.yaml (and no packageManager field) uses pnpm."""
        # No packageManager field; detection falls to the lockfile:
        self.create_package_json(json.dumps(GIT_DEPENDENCY))
        self.mock_run.side_effect = pnpm_runs(*listed_update(Mock(stdout="{}"), Mock(stdout="[]")))
        _update_package_jsons()
        self.assert_pnpm_called()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    def test_pnpm_detected_above_a_workspace_member(self):
        """Test that a package.json without a signal of its own uses pnpm when a directory above signals pnpm."""
        contents = json.dumps(GIT_DEPENDENCY)
        # No case holds a lock file at the workspace root, so the line saying why pnpm does not run names the manager:
        for case, (files, lock_root) in {
            "a pnpm-workspace.yaml": ({SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - a\n"}, SCAN_ROOT),
            "a pnpm-lock.yaml": ({SCAN_ROOT / "pnpm-lock.yaml": "lockfileVersion: '9.0'\n"}, SCAN_ROOT / "a"),
            "a packageManager field": (
                {PACKAGE_JSON: '{"packageManager": "pnpm@9.15.0"}'},
                SCAN_ROOT / "a",
            ),
        }.items():
            with self.subTest(case):
                self.files.replace_all(files)
                member = self.write_package_json(contents, SCAN_ROOT / "a")
                _update_package_jsons()
                self.mock_run.assert_not_called()
                self.assert_debug_logged_after_path(
                    member,
                    Logger.manager_not_run,
                    **not_run("pnpm", NotRunCause.NO_LOCK_FILE, lock_root / "pnpm-lock.yaml"),
                )

    @kills.replace(CatalogsYaml.catalogs, "CatalogEntry(name, entry.key)", 'CatalogEntry("", entry.key)')
    @patch_get(package_lookup_responses())
    def test_new_version_of_a_catalog_dependency_is_logged_at_the_catalog(self):
        """Test that the version pnpm moved for a `catalog:testing` dependency is logged at the catalog's line."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        catalogs = "catalogs:\n  testing:\n    package: ^1.0.0\n"
        self.write_pnpm_workspace('{"dependencies": {"package": "catalog:testing"}}', catalogs)
        self.mock_run.side_effect = pnpm_runs(
            *listed_update(_pnpm_workspace_listing("1.0"), _pnpm_workspace_listing("1.1"))
        )
        _update_package_jsons()
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(workspace_file, 5), changes="Changelog")

    @kills.replace(_locked_versions_of, "return sorted(entry_versions)", "return []")
    @kills.delete(CheckedFile.judged_by, ", catalogs=catalogs")
    @patch_get(Mock(return_value=npm_registry({}, deprecated={"1.1": "broken"})))
    def test_a_catalog_entry_is_checked_for_a_deprecation_at_the_version_the_projects_taking_it_lock(self):
        """Test that a catalog entry is warned about where a member taking its version locks a deprecated release."""
        self.write_pnpm_workspace('{"dependencies": {"package": "catalog:"}}', "catalog:\n  package: ^1.0.0\n")
        self.mock_run.side_effect = pnpm_runs(
            *listed_update(_pnpm_workspace_listing("1.0"), _pnpm_workspace_listing("1.1"))
        )
        _update_package_jsons()
        deprecation = Yank(yanked=True, reason="broken")
        self.assert_yanked_dependency_logged(
            "package", "1.1", Location(SCAN_ROOT / "pnpm-workspace.yaml", 4), deprecation
        )

    def test_range_pnpm_rewrote_in_a_catalog_is_logged_at_the_catalog(self):
        """Test that a catalog's range pnpm rewrote, with the version the member locks unmoved, is logged there."""
        workspace_file = SCAN_ROOT / "pnpm-workspace.yaml"
        self.write_pnpm_workspace('{"dependencies": {"package": "catalog:"}}', "catalog:\n  package: ^1.0.0\n")
        original = self.files[workspace_file]
        locked = pnpm_unmoved(_pnpm_workspace_listing("1.1"))
        self.mock_run.side_effect = self.update_stub(workspace_file, original.replace("^1.0.0", "^1.1.0"), locked)
        _update_package_jsons()
        self.assert_range_rewrite_logged(manager="pnpm", location=Location(workspace_file, 4), **PACKAGE_REWRITE)

    @kills.replace(pnpm, '"get", "--json")', '"get")')
    @kills.replace(pnpm, "takes_a_version=True", "takes_a_version=False")
    @patch_get(registry_publishing_a_young_version())
    def test_the_versions_pnpms_settings_exempt_stay_exempt_beside_a_young_exact_pin(self):
        """Test that pnpm keeps the exemptions its settings hold, and exempts the pinned version beside a range."""
        self.create_package_json(declared_twice("young", "1.1.0", "^1.0.0"))
        self.mock_run.side_effect = pnpm_runs(
            *exempting_update(Mock(stdout='[\n  "foo",\n  "@bar/*",\n  "baz@1.0.0 || 2.0.0"\n]\n'))
        )
        _update_package_jsons()
        self.assertEqual(self.exemptions(), ["foo", "@bar/*", "baz@1.0.0 || 2.0.0", "young@1.1.0"])
        self.assertIn(
            Command("pnpm", "config", "get", "--json", "minimumReleaseAgeExclude"), executed_commands(self.mock_run)
        )

    @kills.force_true(_Workspace._links_a_member, "lock.links(package_json).holds(pin)", case="a release")
    @kills.force_true(
        _Workspace._links_a_member, "lock.links(package_json).holds(pin)", case="a release from a catalog"
    )
    @kills.delete(_Workspace._exemption_options, " if not self._links_a_member(each, [package_json])", case="a link")
    @kills.delete(
        _Workspace._exemption_options, " if not self._links_a_member(each, package_jsons)", case="a link from a catalog"
    )
    @patch_get(registry_publishing_a_young_version())
    def test_a_young_pin_on_a_members_own_version_is_exempt_where_the_lock_holds_a_release(self):
        """Test that pnpm exempts a pin on a member's version that its lock fetches, and not one that it links."""
        for case, (spec, locked, exemptions) in {
            "a release": ("1.1.0", "1.1.0", ["young@1.1.0"]),
            "a release from a catalog": ("catalog:", "1.1.0", ["young@1.1.0"]),
            "a link": ("1.1.0", "link:../a", []),
            "a link from a catalog": ("catalog:", "link:../a", []),
        }.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                catalog = "catalog:\n  young: 1.1.0\n" if spec == "catalog:" else ""
                self.write_pnpm_workspace('{"name": "young", "version": "1.1.0"}', f"  - b\n{catalog}")
                self.files[SCAN_ROOT / "b/package.json"] = json.dumps({"dependencies": {"young": spec}})
                dependency = f"{{specifier: '{spec}', version: '{locked}'}}"
                self.files[SCAN_ROOT / "pnpm-lock.yaml"] = (
                    f"importers:\n  b:\n    dependencies:\n      young: {dependency}\n"
                )
                self.mock_run.side_effect = pnpm_runs(*exempting_update(Mock(stdout="null\n")))
                _update_package_jsons()
                self.assertEqual(self.exemptions(), exemptions)

    @kills.replace(_Workspace._exemption_options, "manager.name", '"npm"')
    @patch_get(registry_publishing_a_young_version())
    def test_unreadable_exemptions_are_warned_about_and_a_young_exact_pin_is_exempt(self):
        """Test that exemptions `pnpm config get` does not report are warned about, and that a young pin is exempt."""
        self.create_package_json(YOUNG_PIN)
        failed = subprocess.CalledProcessError(cmd="", returncode=1, output="", stderr="EACCES\n")
        self.mock_run.side_effect = pnpm_runs(*exempting_update(failed))
        _update_package_jsons()
        self.assertEqual(self.exemptions(), ["young@1.1.0"])
        self.assert_logged_among_others(
            Logger.settings_unreadable,
            location=Location(PACKAGE_JSON),
            tool="pnpm",
            setting="minimumReleaseAgeExclude",
            reason="EACCES",
        )

    @patch_get(registry_publishing_a_young_version())
    def test_a_version_that_a_catalog_pins_young_is_exempt_from_the_cooldown(self):
        """Test that pnpm exempts a young exact pin in a catalog, whether or not the root holds a package.json."""
        for case, (root, entry) in {
            "a root with a package.json": ('{"name": "root"}', "young: 1.1.0"),
            "a root without a package.json": (None, "young: 1.1.0"),
            "an alias": (None, "alias: npm:young@1.1.0"),
        }.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                name = entry.partition(":")[0]
                self.write_pnpm_workspace(
                    f'{{"dependencies": {{"{name}": "catalog:"}}}}', f"catalog:\n  {entry}\n", root
                )
                self.mock_run.side_effect = pnpm_runs(*exempting_update(Mock(stdout="null\n")))
                _update_package_jsons()
                self.assertEqual(self.exemptions(), ["young@1.1.0"])

    def test_cooldown_already_set_respected_and_named(self):
        """Test that no cooldown option is added where pnpm's config sets one, and the setting is named."""
        package_json = self.create_package_json()
        # The cooldown probe returns a value, so Update-time adds no cooldown of its own:
        self.mock_run.side_effect = pnpm_runs(
            *listed_update(Mock(stdout="{}"), Mock(stdout="[]")), probe=Mock(stdout="4320\n")
        )
        _update_package_jsons()
        self.assert_pnpm_called(cooldown=False)
        self.assert_cooldown_already_set_logged(package_json, "pnpm minimumReleaseAge")
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()


def _pnpm_lock(section: str = "dependencies", **versions: str) -> Mock:
    """Return what `pnpm list` prints for a lock file holding the versions in the section."""
    project = {"name": "root", section: {name: {"version": version} for name, version in versions.items()}}
    return Mock(stdout=json.dumps([project]))


def _pnpm_workspace_listing(version: str) -> Mock:
    """Return what `pnpm list` prints at the root of a workspace whose member `a` locks `package` at the version."""
    member = {"name": "a", "path": str(SCAN_ROOT / "a"), "dependencies": {"package": {"version": version}}}
    return Mock(stdout=json.dumps([member]))
