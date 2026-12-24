"""Unit tests for the package.json updater running yarn."""

import json
import os
import posixpath
import subprocess  # nosec
from typing import Final
from unittest.mock import Mock
lazy from collections.abc import Mapping

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.io.log import (
    Logger,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _LogMethod,  # simplint: ignore[private-import-path] # annotates with it
)
from update_time.package_managers.manager_version import _admits
from update_time.package_managers.node import yarn
from update_time.primitives.command import Command
from update_time.primitives.location import Location
from update_time.primitives.timestamp import MINUTES_PER_DAY
from update_time.updaters.update_package_json import _update_package_jsons

from tests.http_mocks import patch_get
from tests.process_mocks import RunAnswer, executed_commands
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_fields import dependencies_not_updated
from tests.update_time.updaters.scanning import PACKAGE_JSON

from .package_json_test_cases import (
    PACKAGE_RANGE,
    PUBLISHED_1_1,
    WORKSPACE_ROOT_WITHOUT_DEPENDENCIES,
    YARN_ENVIRONMENT,
    YARN_VERSION,
    UpdatedPackageJsonTestCase,
    listed_update,
    package_lookup_responses,
    registry_publishing_version_1_1,
    yarn_call,
    yarn_config,
    yarn_runs,
)

_YARN_INFO: Final[Command] = Command("yarn", "info", "--all", "--json")
# The update that yarn runs for a lock recording the package `package`.
_YARN_UP: Final[Command] = Command("yarn", "up", "-R", "--mode=update-lockfile", "package")
_YARN_CONFIG: Final[Command] = Command("yarn", "config", "--json")
# The variable that sets yarn's cooldown, at the run's default cooldown.
_YARN_GATE: Final[frozendict[str, str]] = frozendict(
    {"YARN_NPM_MINIMAL_AGE_GATE": str(COOLDOWN.default * MINUTES_PER_DAY)}
)


class UpdateYarnPackageJsonTest(UpdatedPackageJsonTestCase):
    """Unit tests for updating a package.json that yarn manages (detected via its yarn.lock)."""

    lock_file_name = "yarn.lock"

    @kills.delete(yarn, ' "-R",')
    @patch_get(package_lookup_responses())
    def test_update(self):
        """Test that yarn updates each dependency its lock records under the cooldown, and each moved one is logged."""
        package_json = self.write_package_json(PACKAGE_RANGE)
        self.mock_run.side_effect = yarn_runs(*listed_update(_yarn_info(package="1.0"), _yarn_info(package="1.1")))
        _update_package_jsons()
        versioned, configured, listed = yarn_call(YARN_VERSION), yarn_call(_YARN_CONFIG), yarn_call(_YARN_INFO)
        updated = yarn_call(_YARN_UP, _YARN_GATE)
        self.assertEqual(self.mock_run.call_args_list, [versioned, configured, listed, updated, listed])
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(package_json, 3), changes="Changelog")
        self.assert_no_warnings_logged()

    @kills.replace(yarn, 're.compile(r"[@#]npm:', 're.compile(r"@npm:')
    @kills.delete(yarn._registry_version, " or _BUILTIN_PATCH_VERSION.search(locator)")
    @patch_get(registry_publishing_version_1_1())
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

        self.mock_run.side_effect = yarn_runs(*listed_update(listing("1.0"), listing("1.1")))
        _update_package_jsons()
        update = Command("yarn", "up", "-R", "--mode=update-lockfile", "baz", "react-dom", "typescript")
        self.assertIn(update, executed_commands(self.mock_run))
        self.assert_new_version_logged_among_others("react-is", PUBLISHED_1_1, Location(package_json, 3))
        self.assert_new_version_logged_among_others("react-dom", PUBLISHED_1_1, Location(package_json, 4))
        self.assert_new_version_logged_among_others("typescript", PUBLISHED_1_1, Location(package_json, 5))

    @kills.replace(
        yarn._workspace_versions,
        'if (version := _registry_version(dependency["locator"])) is not None:\n            versions[name] = version',
        'versions[name] = _registry_version(dependency["locator"])',
    )
    def test_only_the_packages_the_registry_serves_are_updated(self):
        """Test that the update names the registry packages alone, not a workspace, a patch, or a file dependency."""
        self.write_package_json(PACKAGE_RANGE)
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
        self.assertEqual(
            executed_commands(self.mock_run), [YARN_VERSION, _YARN_CONFIG, _YARN_INFO, _YARN_UP, _YARN_INFO]
        )
        self.assert_no_new_version_logged()

    @kills.replace(yarn._yarn_projects, "projects[Path(path)]", "projects[Path()]")
    @patch_get(package_lookup_responses())
    def test_root_run_logs_the_new_version_of_a_member_at_the_member(self):
        """Test that yarn updates the members' packages from the root alone, and logs a member's at the member."""
        root = self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
        member = self.write_package_json(PACKAGE_RANGE, SCAN_ROOT / "packages/a")
        before = _yarn_workspaces_info({".": {}, "packages/a": {"package": "1.0"}})
        after = _yarn_workspaces_info({".": {}, "packages/a": {"package": "1.1"}})
        self.mock_run.side_effect = yarn_runs(*listed_update(before, after))
        _update_package_jsons()
        self.assertEqual(
            executed_commands(self.mock_run), [YARN_VERSION, _YARN_CONFIG, _YARN_INFO, _YARN_UP, _YARN_INFO]
        )
        self.assert_new_version_logged("package", PUBLISHED_1_1, Location(member, 3), changes="Changelog")
        self.assert_updated_by_the_workspace_root_logged(member, "yarn", root)

    def test_a_failed_yarn_command_is_reported_with_what_yarn_printed(self):
        """Test that a yarn command that fails is reported with the output yarn printed, and the run goes on."""
        package_json = self.write_package_json(PACKAGE_RANGE)
        error = "➤ YN0001: │ RequestError: getaddrinfo ENOTFOUND registry.yarnpkg.com\n➤ YN0000: · Failed with errors\n"
        failure = subprocess.CalledProcessError(1, "", output=error, stderr="")
        listing = _yarn_info(package="1.0")
        not_updated: tuple[_LogMethod[...], _Fields] = (
            Logger.tool_failed,
            dependencies_not_updated(package_json, "yarn"),
        )
        # Each case names the runs, the command that fails, and the errors logged after yarn's own
        cases: dict[str, tuple[list, Command, tuple[tuple[_LogMethod[...], _Fields], ...]]] = {
            "yarn up": (yarn_runs(listing, failure, listing), _YARN_UP, (not_updated,)),
            "yarn info": (yarn_runs(*listed_update(failure, listing)), _YARN_INFO, ()),
        }
        for case, (runs, command, further_errors) in cases.items():
            with self.subTest(case):
                self.mock_run.side_effect = runs
                _update_package_jsons()
                command_failed: tuple[_LogMethod[...], _Fields] = (
                    Logger.command_failed,
                    {"command": command, "output": error},
                )
                self.assert_errors_logged(command_failed, *further_errors)
                self.assert_no_new_version_logged()

    @kills.replace(_admits, "numbers >= minimum.numbers", "numbers > minimum.numbers")
    def test_yarn_runs_from_the_first_version_that_applies_a_cooldown(self):
        """Test that yarn 4.10, the first yarn that applies a cooldown, updates the project."""
        self.write_package_json(PACKAGE_RANGE)
        self.mock_run.side_effect = _yarn_unmoved(_yarn_info(package="1.0"), version=Mock(stdout="4.10.1\n"))
        _update_package_jsons()
        self.assertIn(yarn_call(_YARN_UP, _YARN_GATE), self.mock_run.call_args_list)

    def test_yarn_neither_updates_nor_lists_again_without_a_package_to_name(self):
        """Test that yarn stops after its listing where that failed, and that the listing's error is logged once."""
        self.write_package_json(PACKAGE_RANGE)
        error = (
            "➤ YN0001: │ Error: The lockfile would have been modified by this install, which is explicitly forbidden.\n"
        )
        self.mock_run.side_effect = _yarn_unmoved(subprocess.CalledProcessError(1, "", output=error, stderr=""))
        _update_package_jsons()
        self.assertEqual(executed_commands(self.mock_run), [YARN_VERSION, _YARN_CONFIG, _YARN_INFO])
        self.assert_errors_logged((Logger.command_failed, {"command": _YARN_INFO, "output": error}))

    @kills.force_empty_string(
        yarn._yarn_projects, "shape_problem(value, _Package)", case="dependencies that are not an array"
    )
    @kills.delete(yarn._yarn_projects, ", start=1", case="dependencies that are not an array")
    @kills.delete(yarn._Dependency, "locator: str", raises="KeyError: 'locator'", case="a dependency without a locator")
    @kills.replace(
        yarn._declared_name,
        'None if (at := descriptor.find("@", 1)) < 0 else descriptor[:at]',
        'descriptor[: descriptor.index("@", 1)]',
        case="a descriptor without a range",
    )
    def test_an_unreadable_listing_is_warned_about_and_yarn_does_not_update(self):
        """Test that `yarn info` output of another shape than yarn prints is warned about, and stops yarn."""
        cases = {
            "dependencies that are not an array": (
                {},
                'line 1 holds a value of the wrong type at ["children"]["Dependencies"]',
            ),
            "a dependency without a locator": (
                [{"descriptor": "package@npm:^1.0.0"}],
                'line 1 lacks a value at ["children"]["Dependencies"][0]["locator"]',
            ),
            "a descriptor without a range": (
                [{"descriptor": "package", "locator": "package@npm:1.0.0"}],
                'line 1 holds the descriptor "package", which lacks a range',
            ),
        }
        for case, (dependencies, error) in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.write_package_json(PACKAGE_RANGE)
                root = {"value": "root@workspace:.", "children": {"Dependencies": dependencies}}
                self.mock_run.side_effect = _yarn_unmoved(Mock(stdout=f"{json.dumps(root)}\n"))
                _update_package_jsons()
                self.assertEqual(executed_commands(self.mock_run), [YARN_VERSION, _YARN_CONFIG, _YARN_INFO])
                self.assert_logged(Logger.command_output_unreadable, command=_YARN_INFO, error=error)
                self.assert_no_new_version_logged()

    @kills.delete(yarn._yarn_cooldown_setting, " if sources.get(_YARN_COOLDOWN, _UNSET) == _UNSET else _YARN_COOLDOWN")
    def test_cooldown_the_project_sets_is_respected(self):
        """Test that the update leaves yarn's cooldown to a .yarnrc.yml that sets it, and logs that."""
        self.assertEqual(self.update_environment(yarn_config("/.yarnrc.yml")), os.environ | YARN_ENVIRONMENT)
        self.assert_cooldown_already_set_logged(PACKAGE_JSON, "yarn npmMinimalAgeGate")

    def update_environment(self, settings: RunAnswer) -> Mapping[str, str]:
        """Run an update where `yarn config` gives the answer, and return the environment the update runs in."""
        self.mock_run.reset_mock()
        self.write_package_json(PACKAGE_RANGE)
        self.mock_run.side_effect = _yarn_unmoved(_yarn_info(package="1.0"), config=settings)
        _update_package_jsons()
        self.assertEqual(self.mock_run.call_args_list[1], yarn_call(_YARN_CONFIG))
        (update,) = [each for each in self.mock_run.call_args_list if each.args[0][:2] == ("yarn", "up")]
        return update.kwargs["env"]

    @kills.force_none(
        yarn._yarn_cooldown_setting, "UnreadableSettings(_YARN_COOLDOWN, str(error))", case="yarn reports an error"
    )
    @kills.replace(
        yarn._yarn_cooldown_setting,
        "ValueError",
        "KeyError",
        raises="ValueError: Usage Error: Parse error when loading /.yarnrc.yml; please check it's proper Yaml",
        case="yarn reports an error",
    )
    @kills.delete(yarn._setting_sources, "config.error or ", case="yarn reports an error")
    @kills.delete(yarn._setting_sources, ' or "yarn failed without saying why"', case="yarn fails without saying why")
    @kills.delete(yarn._setting_sources, ", start=1", case="a setting without a source")
    def test_unreadable_settings_are_warned_about_and_the_cooldown_applied(self):
        """Test that settings Update-time cannot read are warned about, and that the update takes the run's cooldown."""
        parse_error = "Usage Error: Parse error when loading /.yarnrc.yml; please check it's proper Yaml"
        reported = f"{parse_error}\n\n━━━ Yarn Package Manager - 4.18.1 ━━━\n"
        cases: dict[str, tuple[RunAnswer, str]] = {
            "yarn reports an error": (subprocess.CalledProcessError(1, "", output=reported, stderr=""), parse_error),
            "yarn fails without saying why": (
                subprocess.CalledProcessError(1, "", output="", stderr=""),
                "yarn failed without saying why",
            ),
            "a setting without a source": (
                Mock(stdout='{"key": "npmMinimalAgeGate"}\n'),
                'line 1 lacks a value at ["source"]',
            ),
        }
        for case, (answer, reason) in cases.items():
            with self.subTest(case):
                self.assertEqual(self.update_environment(answer), os.environ | YARN_ENVIRONMENT | _YARN_GATE)
                self.assert_logged(
                    Logger.settings_unreadable,
                    location=Location(PACKAGE_JSON),
                    tool="yarn",
                    setting="npmMinimalAgeGate",
                    reason=reason,
                )


def _yarn_info(**versions: str) -> Mock:
    """Return what `yarn info` prints for a lock whose root workspace declares packages as ^1.0.0, at the versions."""
    return _yarn_workspaces_info({".": versions})


def _yarn_unmoved(listing: RunAnswer, **answers: RunAnswer) -> list[RunAnswer]:
    """Return the yarn runs of an update that leaves the lock's versions as the listing holds them."""
    return yarn_runs(*listed_update(listing), **answers)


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
