"""Unit tests for the pyproject.toml files the updater runs PDM for."""

import os
import sys
from typing import Final, override
lazy from collections.abc import Mapping
lazy from pathlib import Path
lazy from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.bound import BoundRedundancy
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.redundancy import RedundantBound
from update_time.io.log import Logger, NotRunCause
from update_time.manifests.pyproject_config import _resolved_arrays
from update_time.package_managers import manager_version
from update_time.package_managers.manager_settings import ConfigKeys
from update_time.package_managers.manager_version import _admits, _numbers, rules_out_the_update
from update_time.package_managers.python import manager_choice, pdm
from update_time.package_managers.python.lock_update import LockingManager
from update_time.package_managers.python.manager_choice import _locking_choice
from update_time.package_managers.python.marker_policy import _bound_redundancy
from update_time.package_managers.python.pdm import (
    _cutoff_setting,
    _duration,
    _update_pdm_projects,
    _with_cooldown,
)
from update_time.package_managers.python.pin_cutoff import package_cutoffs
from update_time.primitives.command import Command
from update_time.primitives.location import Location

from tests.environment import patch_environ
from tests.file_mocks import FakeFiles
from tests.process_mocks import executed_commands
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_fields import dependencies_not_updated, not_run
from tests.update_time.lock_files.lock_file_contents import locked_package
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.sources.pypi_answers import YOUNG_CUTOFF, young_pypi_answer
from tests.update_time.updaters.scanning import PYPROJECT_TOML
from tests.update_time.updaters.uv_lock import LOCK_FAILS, NEW_VERSION

from .pyproject_toml_test_cases import (
    MEMBER,
    PDM_CONFIG,
    PDM_LOCK,
    PDM_ROOT,
    PDM_TABLE,
    PDM_VERSION,
    POETRY_TABLE,
    UpdatedPyprojectTomlTestCase,
    pdm_workspace_above_the_scan,
    root_declaring,
    scan_from_the_member,
)

# A project that pins `package==1.0`, beside a pdm.lock that locks it at that version.
_PINNED_PROJECT: Final[frozendict[Path, str]] = frozendict(
    {PYPROJECT_TOML: pyproject("package==1.0"), PDM_LOCK: locked_package("package", "1.0")}
)
# A PDM workspace whose root and member both pin `package==1.0`. A pdm.lock at the root locks it at that version.
_PINNING_WORKSPACE: Final[frozendict[Path, str]] = frozendict(
    {
        PYPROJECT_TOML: f'{pyproject("package==1.0")}[tool.pdm.workspace]\nmembers = ["member"]\n',
        PDM_LOCK: locked_package("package", "1.0"),
        MEMBER: pyproject("package==1.0"),
    }
)
# The file in which PDM records the Python it chose for the project at the scan root.
_PDM_PYTHON: Final[Path] = SCAN_ROOT / ".pdm-python"


def _upgrade(cutoff: str) -> Command:
    """Return the command that has PDM upgrade the lock of the project at the scan root, under the cutoff."""
    return Command("pdm", "lock", "-p", str(SCAN_ROOT), "--exclude-newer", cutoff, "--quiet")


# The commands that have PDM lock the project at the scan root as written, and upgrade its lock under the cooldown.
_LOCK: Final[Command] = Command("pdm", "lock", "-p", str(SCAN_ROOT), "--update-reuse", "--quiet")
_UPGRADE: Final[Command] = _upgrade("7d")
_UPGRADE_WITHOUT_CUTOFF: Final[Command] = Command("pdm", "lock", "-p", str(SCAN_ROOT), "--quiet")


class PdmTest(UpdatedPyprojectTomlTestCase):
    """Unit tests for running PDM for the pyproject.tomls it manages."""

    lock_file = PDM_LOCK
    upgrade_word = "--exclude-newer"
    writes_pdm_python = False  # Whether the fake PDM writes a `.pdm-python`, as PDM does where it picks a Python

    @kills.replace(pdm, "cooldown_re_resolves=True", "cooldown_re_resolves=False")
    @kills.replace(pdm, 'lock=("--update-reuse",)', "lock=()")
    def test_an_exact_pin_moves_to_the_version_pdm_locks(self):
        """Test that an exact pin moves to the version PDM locks under the cooldown, after which PDM locks again."""
        locked_after = locked_package("package", "1.1")
        left = self.files_after_update(_PINNED_PROJECT, locked_after)
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.1"))
        self.assertEqual(left[PDM_LOCK], locked_after)
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE, _LOCK])

    def pdm_locks(self) -> list[Command]:
        """Return each command that had PDM lock, in the order of the commands."""
        return [command for command in executed_commands(self.mock_run) if command[:2] == ("pdm", "lock")]

    @kills.replace(_cutoff_setting, '"resolution.exclude-newer"', '"resolution"')
    def test_pdm_keeps_the_cutoff_the_resolution_table_of_the_project_holds(self):
        """Test that PDM upgrades without the run's cooldown where `[tool.pdm.resolution]` sets a cutoff."""
        contents = f'{pyproject("package==1.0")}[tool.pdm.resolution]\nexclude-newer = "3d"\n'
        self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE_WITHOUT_CUTOFF, _LOCK])
        self.assert_cooldown_already_set_logged(PYPROJECT_TOML, "pdm resolution.exclude-newer")

    def test_pdm_keeps_the_cutoff_its_config_holds(self):
        """Test that PDM upgrades without the run's cooldown where its config sets a cutoff, which is logged."""
        self.configured_pdm_cutoff = "2026-12-12 17:31:49+00:00"
        self.files_after_update(_PINNED_PROJECT, locked_package("package", "1.1"))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE_WITHOUT_CUTOFF, _LOCK])
        config = [call.kwargs["cwd"] for call in self.mock_run.call_args_list if call.args[0] == PDM_CONFIG]
        self.assertEqual(config, [SCAN_ROOT])
        self.assert_cooldown_already_set_logged(PYPROJECT_TOML, "pdm strategy.exclude-newer")

    @kills.delete(ConfigKeys.setting, " and self.unset_failure in result")
    def test_a_config_pdm_cannot_report_is_warned_about_and_the_cooldown_applied(self):
        """Test that a `pdm config` failure other than an unset key is warned about, and the run's cutoff applies."""
        self.config_error = "[PermissionError]: Permission denied"
        self.files_after_update(_PINNED_PROJECT, locked_package("package", "1.1"))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE, _LOCK])
        self.assert_logged(
            Logger.settings_unreadable,
            location=Location(PYPROJECT_TOML),
            tool="pdm",
            setting="strategy.exclude-newer",
            reason="[PermissionError]: Permission denied",
        )

    @kills.replace(_duration, 'f"{days}d"', 'f"{days or 7}d"')
    def test_pdm_upgrades_the_lock_under_the_cooldown_in_days(self):
        """Test that PDM gets a cooldown of 0 days as the cutoff `0d`, without a warning."""
        with patch_environ({COOLDOWN.name: "0"}):
            self.files_after_update(_PINNED_PROJECT, locked_package("package", "1.1"))
        self.assertIn(_upgrade("0d"), self.pdm_locks())
        self.assert_no_warnings_logged()

    @kills.delete(pdm, 'environment=frozendict({"PDM_PYTHON": sys.executable, "PDM_USE_VENV": "false"}),')
    def test_pdm_runs_on_the_python_update_time_runs_on_without_a_virtualenv(self):
        """Test that each PDM command runs on the Python Update-time runs on, and does not create a virtualenv."""
        self.files_after_update(_PINNED_PROJECT, locked_package("package", "1.1"))
        environment = os.environ | {"PDM_PYTHON": sys.executable, "PDM_USE_VENV": "false"}
        self.assertEqual(self.pdm_environments(), [environment, environment, environment])

    def pdm_environments(self) -> list[Mapping[str, str] | None]:
        """Return the environment of each command that had PDM lock, in the order of the commands."""
        return [call.kwargs["env"] for call in self.mock_run.call_args_list if call.args[0][:2] == ("pdm", "lock")]

    @kills.delete(_update_pdm_projects, " if not python_choice.exists()")
    def test_a_pdm_python_file_there_before_the_run_is_kept(self):
        """Test that a `.pdm-python` that was there before the run is kept, although PDM writes to it."""
        self.writes_pdm_python = True
        left = self.files_after_update(_PINNED_PROJECT | {_PDM_PYTHON: "python"}, locked_package("package", "1.1"))
        self.assertIn(_PDM_PYTHON, left)

    def test_a_pdm_python_file_that_cannot_be_removed_is_reported(self):
        """Test that a `.pdm-python` PDM wrote that the run cannot remove is reported, and stays."""
        files = FakeFiles(_PINNED_PROJECT)
        error = PermissionError(13, "Permission denied", str(_PDM_PYTHON))
        files.remove_errors[_PDM_PYTHON] = error
        self.writes_pdm_python = True
        self.assertIn(_PDM_PYTHON, self.files_after_update(files, locked_package("package", "1.1")))
        self.assert_error_logged(Logger.file_not_removed, location=Location(_PDM_PYTHON), error=str(error))

    @override
    def answer_to_query(self, command: Command) -> Mock | None:
        """Write a `.pdm-python` for each PDM lock where the test has PDM write one, as PDM does, and else answer."""
        if self.writes_pdm_python and command[:2] == ("pdm", "lock"):
            _PDM_PYTHON.write_text("/usr/bin/python3")
        return super().answer_to_query(command)

    def test_pdm_does_not_run_for_a_project_without_a_pdm_lock(self):
        """Test that PDM does not run for a project its table alone names, and that the log says why at debug."""
        contents = pyproject("package==1.0") + PDM_TABLE
        left = self.files_after_update({PYPROJECT_TOML: contents}, None)
        self.mock_run.assert_not_called()
        self.assertEqual(left[PYPROJECT_TOML], contents)
        fields = not_run("pdm", NotRunCause.NO_LOCK_FILE, PDM_LOCK)
        self.assert_debug_logged_after_path(PYPROJECT_TOML, Logger.manager_not_run, **fields)
        self.assert_no_warnings_logged()

    def test_a_pdm_lock_that_cannot_be_read_is_reported_and_pdm_does_not_run(self):
        """Test that a pdm.lock the run cannot read is reported, and that PDM does not run for its project."""
        files = FakeFiles(_PINNED_PROJECT)
        error = PermissionError(13, "Permission denied", str(PDM_LOCK))
        files.read_errors[PDM_LOCK] = error
        left = self.files_after_update(files, locked_package("package", "1.1"))
        self.assertEqual(executed_commands(self.mock_run), [PDM_VERSION])
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.0"))
        self.assert_errors_logged((Logger.lock_not_read, {"location": Location(PDM_LOCK), "error": str(error)}))

    @kills.replace(manager_version, "(2, 29, 1)", "(2, 29, 2)")
    def test_pdm_runs_from_its_minimum_version(self):
        """Test that PDM 2.29.1, its minimum version, updates the project."""
        self.printed_pdm_version = "PDM, version 2.29.1"
        self.files_after_update(_PINNED_PROJECT, locked_package("package", "1.1"))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE, _LOCK])

    @kills.replace(
        rules_out_the_update,
        "UnknownVersion):\n        return False",
        "UnknownVersion):\n        return True",
        case="prints nothing",
    )
    @kills.replace(
        _admits,
        'version")\n        return True',
        'version")\n        return False',
        case="prints its version in another form",
    )
    @kills.delete(
        _admits,
        'log.tool_version_unknown(manager, directory, f"it printed {version}, which is not a version")',
        case="prints its version in another form",
    )
    @kills.replace(
        _numbers,
        "all(number.isdigit() for number in numbers)",
        "numbers",
        raises="ValueError: invalid literal for int() with base 10: 'PDM 2'",
        case="prints its version in another form",
    )
    def test_a_pdm_whose_version_cannot_be_read_updates_the_project(self):
        """Test that PDM runs where Update-time cannot read the version it prints, which is warned about."""
        cases = {
            "prints nothing": ("", "it did not print a version"),
            "prints its version in another form": ("PDM 2.29.8", "it printed PDM 2.29.8, which is not a version"),
        }
        for case, (printed, reason) in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.printed_pdm_version = printed
                self.files_after_update(_PINNED_PROJECT, locked_package("package", "1.1"))
                self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE, _LOCK])
                self.assert_logged(
                    Logger.tool_version_unknown, executable="pdm", directory=Location(SCAN_ROOT), reason=reason
                )

    def test_a_failed_lock_is_reported_and_the_files_get_their_text_back(self):
        """Test that a failed upgrade of the lock is reported, and that the files get back the text they held."""
        self.assertEqual(dict(self.files_after_update(_PINNED_PROJECT, LOCK_FAILS)), _PINNED_PROJECT)
        self.assert_errors_logged((Logger.tool_failed, dependencies_not_updated(PYPROJECT_TOML, "pdm lock")))

    def test_the_version_pdm_moves_a_dependency_without_an_exact_pin_to_is_reported(self):
        """Test that a dependency without an exact pin is reported at its line with the version PDM moved it to."""
        contents = pyproject("package>=1.0")
        left = self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(left[PYPROJECT_TOML], contents)
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))
        self.assert_no_warnings_logged()

    def test_a_version_pdm_moves_back_is_reported_as_moved_back(self):
        """Test that a version PDM moves back for the cooldown is reported as moved back, without a changelog."""
        files = {PYPROJECT_TOML: pyproject("package>=1.0"), PDM_LOCK: locked_package("package", "1.1")}
        self.files_after_update(files, locked_package("package", "1.0"))
        self.mock_get.assert_not_called()
        self.assert_moved_back_logged("pdm", "package", "1.1", "1.0", Location(PYPROJECT_TOML, 2))

    def test_a_pin_with_an_environment_marker_is_left_as_it_is_and_reported(self):
        """Test that a pin with an environment marker keeps its version, and that Update-time reports that at info."""
        contents = pyproject("package==1.0; python_version < '3.13'")
        left = self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(left[PYPROJECT_TOML], contents)
        self.assert_logged(
            Logger.pin_with_environment_marker_left_as_is, dependency="package", location=Location(PYPROJECT_TOML, 2)
        )

    def test_pdm_locks_a_workspace_once_at_its_root_and_moves_the_pins_of_its_members(self):
        """Test that PDM locks a workspace from its root, and that a member's pin moves and is reported there."""
        files = {
            PYPROJECT_TOML: PDM_ROOT,
            PDM_LOCK: locked_package("package", "1.0"),
            MEMBER: pyproject("package==1.0"),
        }
        left = self.files_after_update(files, locked_package("package", "1.1"), discovered=[PYPROJECT_TOML, MEMBER])
        self.assertEqual(left[MEMBER], pyproject("package==1.1"))
        self.assert_new_version_logged("package", NEW_VERSION, Location(MEMBER, 2))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE, _LOCK])

    @kills.delete(manager_choice, "@cache\n")
    def test_pdm_is_asked_its_version_and_reported_once_per_workspace_at_its_root(self):
        """Test that PDM's version is asked in the workspace root alone, and a version too old reported there."""
        self.printed_pdm_version = "PDM, version 2.29.0"
        self.files_after_update(
            _PINNING_WORKSPACE, locked_package("package", "1.1"), discovered=[PYPROJECT_TOML, MEMBER]
        )
        version = [call.kwargs["cwd"] for call in self.mock_run.call_args_list if call.args[0] == PDM_VERSION]
        self.assertEqual(version, [SCAN_ROOT])
        self.assert_manager_too_old_logged(PYPROJECT_TOML, "pdm", "2.29.0", "2.29.1")

    def test_pdm_does_not_run_for_a_member_of_a_uv_workspace_whose_root_alone_has_a_pdm_lock(self):
        """Test that PDM does not run for a member outside a PDM workspace, whatever lock its uv workspace root has."""
        files = {PYPROJECT_TOML: root_declaring("other==1.0"), PDM_LOCK: "", MEMBER: pyproject("package==1.0")}
        self.assertEqual(
            dict(self.files_after_update(files, locked_package("package", "1.1"), discovered=[MEMBER])), files
        )
        self.mock_run.assert_not_called()
        fields = not_run("pdm", NotRunCause.NO_LOCK_FILE, MEMBER.with_name("pdm.lock"))
        self.assert_debug_logged_after_path(MEMBER, Logger.manager_not_run, **fields)

    @kills.force_true(_locking_choice, "is_scanned(root)")
    def test_pdm_does_not_run_for_a_member_whose_workspace_root_lies_outside_the_scan(self):
        """Test that PDM does not run for a member scanned without its root, and that the log says why at debug."""
        files = pdm_workspace_above_the_scan(pyproject("package==1.0"))
        with scan_from_the_member():
            left = self.files_after_update(files, locked_package("package", "1.1"), discovered=[MEMBER])
            self.mock_run.assert_not_called()
            self.assertEqual(dict(left), files)
            fields = not_run("pdm", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, PYPROJECT_TOML)
            self.assert_debug_logged_after_path(MEMBER, Logger.manager_not_run, **fields)

    @kills.replace(
        _update_pdm_projects,
        "[[_read_pdm_workspace(root, projects, log)] for root, projects in workspaces.items()]",
        "[[_read_pdm_workspace(root, projects, log) for root, projects in workspaces.items()]]",
    )
    def test_pdm_locks_a_project_that_another_depends_on_by_path_on_its_own(self):
        """Test that PDM locks two projects outside a workspace each on its own, though one names the other by path."""
        other = SCAN_ROOT / "other/pyproject.toml"
        files = {
            PYPROJECT_TOML: pyproject("package==1.0", "other @ file:///${PROJECT_ROOT}/other"),
            PDM_LOCK: locked_package("package", "1.0"),
            other: pyproject("package==1.0"),
            other.with_name("pdm.lock"): locked_package("package", "1.0"),
        }
        self.files_after_update(files, locked_package("package", "1.1"), discovered=[PYPROJECT_TOML, other])
        lock_other = Command("pdm", "lock", "-p", str(other.parent), "--update-reuse", "--quiet")
        upgrade_other = Command("pdm", "lock", "-p", str(other.parent), "--exclude-newer", "7d", "--quiet")
        self.assertEqual(self.pdm_locks(), [_LOCK, lock_other, _UPGRADE, _LOCK, upgrade_other, lock_other])

    @kills.force_false(_bound_redundancy, "declaration.build_requirement")
    def test_a_build_requirement_keeps_its_pin_where_a_dependency_of_the_same_name_moves(self):
        """Test that a build requirement, which PDM does not lock, keeps its pin as a dependency of its name moves."""
        contents = '[project]\ndependencies = ["package==1.0"]\n[build-system]\nrequires = ["package==1.0"]\n'
        left = self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(left[PYPROJECT_TOML], contents.replace("==1.0", "==1.1", 1))

    def test_pdm_rather_than_poetry_runs_for_a_project_beside_a_pdm_lock_with_a_tool_poetry_table(self):
        """Test that the pdm.lock decides over the [tool.poetry] table, so PDM runs for the project and Poetry not."""
        contents = pyproject("package==1.0") + POETRY_TABLE
        self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE, _LOCK])
        self.assertNotIn("poetry", [command.executable for command in executed_commands(self.mock_run)])

    @kills.delete(_resolved_arrays, '*_declared_per_key(table, ("tool", "pdm", "dev-dependencies")),')
    def test_an_exact_pin_in_pdms_legacy_dev_dependencies_moves_to_the_version_pdm_locks(self):
        """Test that a pin in `[tool.pdm.dev-dependencies]` moves to the version PDM locks, reported at its line."""
        contents = '[project]\nname = "project"\n[tool.pdm.dev-dependencies]\ndev = ["package==1.0"]\n'
        left = self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(left[PYPROJECT_TOML], contents.replace("package==1.0", "package==1.1"))
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 4))

    @kills.force_true(_with_cooldown, "not run_cutoff")
    def test_an_ignore_update_holds_a_dependency_on_the_version_a_lock_of_the_file_as_written_records(self):
        """Test that an `ignore[update]` holds the version PDM locks for the file as written, which is reported."""
        contents = pyproject("package>=1.1", marker="ignore[update]")
        lock = locked_package("package", "1.2")
        left = self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, lock, lock_as_written=lock)
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=1.1", "package==1.2,>=1.1"))
        self.assertEqual(left[PYPROJECT_TOML], contents)
        self.assert_ignored_logged("package", Location(PYPROJECT_TOML, 2), "ignore[update]", among_others=True)

    def test_a_bound_and_a_level_narrow_the_requirement_pdm_locks(self):
        """Test that a bound and a level, anchored at the version the lock records, join the requirement PDM locks."""
        contents = pyproject("package>=0.9", marker="set[max-update-level=minor] allow[update<1.5]")
        self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=0.9", "package<1.5,==1.*,>=0.9"))

    def test_a_bound_that_blocks_every_update_at_the_locked_version_is_redundant(self):
        """Test that a bound blocking every update at the version the lock records is warned about."""
        directive = "ignore[update>=1.0]"
        contents = pyproject("package>=0.9", marker=directive)
        self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.0"))
        reason = RedundantBound(BoundRedundancy.BLOCKS_ALL, "1.0")
        self.assert_redundant_directive_logged(
            reason, "package", Location(PYPROJECT_TOML, 2), directive, among_others=True
        )

    def test_a_cooldown_marker_sets_the_cutoff_of_its_package(self):
        """Test that a `set[cooldown=…]` gives PDM a cutoff for the package it marks, beside the run's cutoff."""
        contents = pyproject("package==1.0", marker="set[cooldown=30]")
        self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        override = Command(*_UPGRADE[:-1], "--exclude-newer-override", "package=30d", "--quiet")
        self.assertEqual(self.pdm_locks(), [_LOCK, override, _LOCK])

    def test_an_exact_pin_younger_than_its_cooldown_gets_its_publication_date_as_the_cutoff(self):
        """Test that PDM gets the moment a young pinned version was published as a cutoff, and that the pin stays."""
        self.mock_get.side_effect = young_pypi_answer
        for case, marker in {"without a marker": "", "with a marker": "set[cooldown=30]"}.items():
            with self.subTest(case):
                contents = pyproject("package==1.0", marker=marker)
                self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.0"))
                override = Command(*_UPGRADE[:-1], "--exclude-newer-override", f"package={YOUNG_CUTOFF}", "--quiet")
                self.assertIn(override, self.pdm_locks())
                self.assertIn('"package==1.0,>=1.0"', self.text_locked_with_upgrade())

    @kills.replace(_with_cooldown, "run_cooldown_applies=bool(run_cutoff)", "run_cooldown_applies=True")
    def test_a_young_exact_pin_gets_no_cutoff_beside_the_one_pdms_settings_hold(self):
        """Test that PDM does not get a cutoff for an unmarked young pin where its settings hold a cutoff."""
        self.mock_get.side_effect = young_pypi_answer
        self.configured_pdm_cutoff = "2026-12-12 17:31:49+00:00"
        self.files_after_update(_PINNED_PROJECT, locked_package("package", "1.0"))
        self.assertIn(_UPGRADE_WITHOUT_CUTOFF, self.pdm_locks())

    @kills.delete(LockingManager.locked_declarations, " if self.locks(declaration)")
    def test_a_cooldown_marker_on_a_build_requirement_gives_pdm_no_cutoff(self):
        """Test that a `set[cooldown=…]` on a build requirement, which PDM does not lock, does not give PDM a cutoff."""
        build = '[build-system]\nrequires = ["package==1.0"]  # update-time: set[cooldown=30]\n'
        contents = pyproject("package==1.0") + build
        self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        self.assertEqual(self.pdm_locks(), [_LOCK, _UPGRADE, _LOCK])

    @kills.replace(package_cutoffs, "combined_marker(group, ", "combined_marker(group[-1:], ")
    def test_the_longest_cooldown_of_the_declarations_of_a_package_sets_its_cutoff(self):
        """Test that the longest cooldown sets a package's cutoff, the run's for a declaration that sets none."""
        marked = pyproject("package==1.0", marker="set[cooldown=3]")
        files = {
            PYPROJECT_TOML: f'{marked}[tool.pdm.workspace]\nmembers = ["member"]\n',
            PDM_LOCK: locked_package("package", "1.0"),
            MEMBER: pyproject("package==1.0"),
        }
        self.files_after_update(files, locked_package("package", "1.1"), discovered=[PYPROJECT_TOML, MEMBER])
        self.assertIn(Command(*_UPGRADE[:-1], "--exclude-newer-override", "package=7d", "--quiet"), self.pdm_locks())

    def test_a_cooldown_marker_sets_the_cutoff_of_its_package_beside_the_cutoff_pdms_settings_hold(self):
        """Test that a `set[cooldown=…]` gives PDM a cutoff for its package where PDM's settings hold a cutoff."""
        self.configured_pdm_cutoff = "2026-12-12 17:31:49+00:00"
        contents = pyproject("package==1.0", marker="set[cooldown=30]")
        self.files_after_update(_PINNED_PROJECT | {PYPROJECT_TOML: contents}, locked_package("package", "1.1"))
        upgrade = Command(*_UPGRADE_WITHOUT_CUTOFF[:-1], "--exclude-newer-override", "package=30d", "--quiet")
        self.assertIn(upgrade, self.pdm_locks())

    @kills.force_false(_locking_choice, "not manager.locks_a_dependency_of(config)")
    @kills.delete_statement(
        _locking_choice, "_LOG.manager_not_run(pyproject_toml, manager.name, NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)"
    )
    @kills.delete(LockingManager.locks_a_dependency_of, "self.locks_poetry_tables and ")
    def test_pdm_does_not_run_for_a_project_that_declares_nothing_to_lock(self):
        """Test that PDM does not run for a project that declares a dependency in a Poetry table alone."""
        contents = '[project]\nname = "project"\n[tool.poetry.dependencies]\npackage = "^1.0"\n'
        left = self.files_after_update({PYPROJECT_TOML: contents, PDM_LOCK: locked_package("package", "1.0")}, None)
        self.mock_run.assert_not_called()
        self.assertEqual(left[PYPROJECT_TOML], contents)
        fields = not_run("pdm", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        self.assert_debug_logged_after_path(PYPROJECT_TOML, Logger.manager_not_run, **fields)
        self.assert_no_warnings_logged()

    @kills.force_false(_with_cooldown, "not run_cutoff")
    def test_a_level_and_an_ignore_update_anchor_at_the_lock_before_the_run_where_pdms_settings_hold_a_cutoff(self):
        """Test that a level and an `ignore[update]` anchor at the old lock where PDM's settings hold a cutoff."""
        before = locked_package("package", "1.0") + locked_package("other", "1.0")
        lock = locked_package("package", "1.1") + locked_package("other", "1.1")
        contents = (
            "[project]\ndependencies = [\n"
            '    "package>=0.9",  # update-time: set[max-update-level=patch]\n'
            '    "other>=0.9",  # update-time: ignore[update]\n'
            ']\n[tool.pdm.resolution]\nexclude-newer = "3d"\n'
        )
        self.files_after_update({PYPROJECT_TOML: contents, PDM_LOCK: before}, lock, lock_as_written=lock)
        upgraded = next(files for command, files in self.locks if "--update-reuse" not in command)
        narrowed = contents.replace("package>=0.9", "package==1.0.*,>=0.9").replace("other>=0.9", "other==1.0,>=0.9")
        self.assertEqual(upgraded[PYPROJECT_TOML], narrowed)
