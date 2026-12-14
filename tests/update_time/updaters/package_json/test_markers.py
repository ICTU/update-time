"""Unit tests for the markers that steer the update and the checks of a package.json dependency."""

import json
from logging import WARNING
from unittest.mock import Mock
lazy from pathlib import Path

from mutation_time.mutation import kills
from update_time.domain.marker import Marker, Scope
from update_time.domain.redundancy import Cause, bound_decides_nothing
from update_time.io.log import Logger
from update_time.manifests.package_json import PackageJson, _marker
from update_time.package_managers.node import yarn
from update_time.package_managers.node.marker_policy import CheckedFile, _unchecked_scopes
from update_time.package_managers.node.package_manager import _binary_lock_policy
from update_time.package_managers.node.pnpm_workspace import _catalog_policy
from update_time.primitives.location import Location
from update_time.updaters.update_package_json import _report_undeclared_references, _update_package_jsons

from tests.update_time.fixtures import SCAN_ROOT, STALE_DATE
from tests.update_time.updaters.scanning import PACKAGE_JSON, discovered_file

from .package_json_test_cases import (
    NoUpdateTestCase,
    PackageJsonFilesTestCase,
    find_workspace_files,
    npm_unmoved,
    pnpm_unmoved,
)


class UpdateMarkerTest(PackageJsonFilesTestCase, NoUpdateTestCase):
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
                self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}")) if files else []
                self.serve_clipboard()
                _update_package_jsons()
                self.assert_redundant_directive_logged(reason, "clipboard", Location(package_json, 4), directive)

    @kills.replace(_catalog_policy, "return NO_LOCK_FILE_POLICY", "return MARKER_POLICY", case="without a lock file")
    @kills.replace(
        _catalog_policy,
        "if (choice := choice_in_directory(directory)) is not None and choice.names_more_than_one_manager():",
        "if (choice := choice_in_directory(directory)) is None:",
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
                find_workspace_files(self.mock_glob, workspace_file)
                self.mock_run.side_effect = pnpm_unmoved(Mock(stdout="[]"))
                self.serve_clipboard()
                _update_package_jsons()
                location = Location(workspace_file, 2)
                self.assert_redundant_directive_logged(reason, "clipboard", location, "ignore[update]")

    @kills.replace(yarn.yarnrc_policy, "each.policy for", "MARKER_POLICY for")
    def test_a_directive_steering_the_update_of_a_yarn_catalog_entry_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` on a .yarnrc.yml's catalog entry is reported where yarn does not run."""
        yarnrc, package_json = SCAN_ROOT / ".yarnrc.yml", PACKAGE_JSON
        self.files.replace_all(
            {
                yarnrc: "catalog:\n  clipboard: ^2.0.11  # update-time: ignore[update]\n",
                package_json: '{"packageManager": "yarn@4.18.1", "dependencies": {"clipboard": "catalog:"}}',
            }
        )
        find_workspace_files(self.mock_glob, yarnrc, package_json)
        self.serve_clipboard()
        _update_package_jsons()
        self.mock_run.assert_not_called()
        location = Location(yarnrc, 2)
        self.assert_redundant_directive_logged(
            Cause.NO_LOCK_FILE, "clipboard", location, "ignore[update]", among_others=True
        )

    @kills.delete(_unchecked_scopes, " is not None")
    @kills.force_none(yarn, "lambda root: catalogs_of(CatalogsYaml.readable(root / _YARNRC))")
    def test_a_warning_scope_on_a_dependency_of_a_scanned_catalog_is_reported_as_checked_at_the_catalog(self):
        """Test that an `ignore[yanked]` on a `catalog:` dependency is reported where a scanned .yarnrc.yml holds it."""
        yarn_root = {
            PACKAGE_JSON: '{"packageManager": "yarn@4.18.1", "workspaces": ["a"]}',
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

    @kills.replace(CheckedFile.judged_by, "catalogs.location_of(declaration) is None", "not catalogs.entries")
    def test_a_warning_scope_on_a_dependency_of_a_catalog_the_workspace_does_not_hold_is_reported(self):
        """Test that an `ignore[yanked]` on a `catalog:typo` dependency is reported, the workspace lacking it."""
        location = Location(self.run_on_catalog_dependency("catalog:typo"), 4)
        self.assert_redundant_directive_logged(Cause.CATALOG_ENTRY_NOT_FOUND, "clipboard", location, "ignore[yanked]")

    @kills.replace(
        _binary_lock_policy, "return BINARY_LOCK_POLICY", "return NO_LOCK_FILE_POLICY", case="beside a binary lock"
    )
    @kills.delete(_update_package_jsons, ".policy_for_more_than_one_manager", case="beside two managers' locks")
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
                package_json = self.run_on_package_json(self.clipboard_contents("ignore[update]"))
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

    @kills.replace(_report_undeclared_references, "steers_the_update=False", "steers_the_update=True")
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

    @kills.delete(PackageJson._catalogs, " | marked.keys()")
    @kills.replace(PackageJson.undeclared_references, "*section", "section[0]")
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
        package_json = discovered_file(self.mock_glob, contents)
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.get.assert_not_called()
        location = Location(package_json, 4)
        self.assert_redundant_directive_logged(Cause.UNDECLARED_DEPENDENCY, "lodash", location, "set[stale-after=0]")

    @kills.delete(_report_undeclared_references, "not marker.invalid_items and ", case="an unreadable item")
    @kills.replace(
        _marker,
        "if not isinstance(directives, str):",
        "if directives is None:",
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

    @kills.replace(_marker, "if marker.raw else marker", "if directives else marker")
    def test_an_undeclared_marker_without_a_directive_is_not_reported(self):
        """Test that an undeclared dependency's marker holding text without a directive is left unreported."""
        package_json = self.run_on_undeclared_markers('"lodash": "pinned on purpose", "left-pad": "set[stale-after=0]"')
        self.assert_redundant_directive_logged(
            Cause.UNDECLARED_DEPENDENCY, "left-pad", Location(package_json, 5), "set[stale-after=0]"
        )
        self.assert_none_logged(Logger.recognised_marker, "recognised marker", dependency="lodash")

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
