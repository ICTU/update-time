"""Unit tests for the pyproject.toml files the updater runs Poetry for."""

import os
from typing import Final
lazy from collections.abc import Mapping
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.io.log import Logger, NotRunCause, _old_manager_reason
from update_time.manifests.pyproject_config import _poetry_dependency_tables
from update_time.package_managers import poetry
from update_time.package_managers.lock_update import LockBeforeUpdate, _LockUpdate
from update_time.package_managers.python_manager_choice import _poetry_choice
from update_time.primitives.command import Command
from update_time.primitives.location import Location

from tests.environment import patch_environ
from tests.file_mocks import FakeFiles
from tests.process_mocks import executed_commands
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_fields import dependencies_not_updated, not_run
from tests.update_time.lock_files.lock_file_contents import locked_package
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.updaters.scanning import PYPROJECT_TOML
from tests.update_time.updaters.uv_lock import LOCK_FAILS, NEW_VERSION, uv_locks

from .pyproject_toml_test_cases import (
    MEMBER,
    POETRY_LOCK,
    POETRY_TABLE,
    POETRY_VERSION,
    UV_TABLE,
    UpdatedPyprojectTomlTestCase,
    root_declaring,
)

# A cooldown other than the default, in days, and the variable that sets Poetry's cooldown to it.
_COOLDOWN: Final[str] = "14"
_POETRY_COOLDOWN: Final[frozendict[str, str]] = frozendict({"POETRY_SOLVER_MIN_RELEASE_AGE": _COOLDOWN})

# A poetry.lock that locks `package` at 1.0.
_LOCKED: Final[str] = locked_package("package", "1.0")

# A project that declares `package>=1.0`, beside that poetry.lock.
_PROJECT: Final[frozendict[Path, str]] = frozendict({PYPROJECT_TOML: pyproject("package>=1.0"), POETRY_LOCK: _LOCKED})
# A project that pins `package==1.0`, beside that poetry.lock.
_PINNED_PROJECT: Final[frozendict[Path, str]] = frozendict(
    {PYPROJECT_TOML: pyproject("package==1.0"), POETRY_LOCK: _LOCKED}
)

# The commands that have Poetry lock the project at the scan root, and upgrade its lock.
_LOCK: Final[Command] = Command("poetry", "--directory", str(SCAN_ROOT), "lock", "--no-interaction", "--quiet")
_UPGRADE: Final[Command] = Command(
    "poetry", "--directory", str(SCAN_ROOT), "update", "--lock", "--no-interaction", "--quiet"
)


class PoetryTest(UpdatedPyprojectTomlTestCase):
    """Unit tests for running Poetry for the pyproject.tomls it manages."""

    lock_file = POETRY_LOCK
    upgrade_word = "update"

    @kills.replace(poetry, 'upgrade=("update", "--lock")', 'upgrade=("lock",)')
    @kills.replace(poetry, 'options=("--no-interaction", "--quiet")', "options=()")
    @kills.replace(poetry._with_cooldown, "str(COOLDOWN.get())", '"7"')
    @kills.force_true(
        poetry._with_cooldown, "holds_a_cooldown(_COOLDOWN.setting(file.parent), file, _POETRY.name, log)"
    )
    @patch_environ({COOLDOWN.name: _COOLDOWN})
    def test_poetry_updates_the_lock_of_a_project_beside_a_poetry_lock_in_its_directory_under_the_cooldown(self):
        """Test that Poetry, rather than uv, updates the lock of a project beside a poetry.lock, under the cooldown."""
        self.files_after_update(_PROJECT, _LOCKED)
        self.assertEqual(self.upgrade_environments(), [os.environ | _POETRY_COOLDOWN])
        self.assertEqual(uv_locks(self.mock_run), [])
        self.assert_none_logged(Logger.project_cooldown, "cooldown set by Poetry's settings")

    def upgrade_environments(self) -> list[Mapping[str, str] | None]:
        """Return the environment of each command that had Poetry upgrade the lock."""
        return [environment for command, environment in self.project_commands() if command == _UPGRADE]

    def project_commands(self) -> list[tuple[Command, Mapping[str, str] | None]]:
        """Return each command the run gave Poetry for a project, with the environment the command ran in."""
        calls = self.mock_run.call_args_list
        return [(call.args[0], call.kwargs["env"]) for call in calls if "--directory" in call.args[0]]

    @kills.force_false(
        poetry._with_cooldown, "holds_a_cooldown(_COOLDOWN.setting(file.parent), file, _POETRY.name, log)"
    )
    @kills.replace(poetry._with_cooldown, "_COOLDOWN.setting(file.parent)", "_COOLDOWN.setting(file)")
    def test_poetry_keeps_the_cooldown_its_settings_hold(self):
        """Test that Poetry runs without the run's cooldown where its settings hold one, which is logged."""
        self.configured_cooldown = "3"
        self.files_after_update(_PROJECT, _LOCKED)
        config = Command("poetry", "config", "solver.min-release-age")
        self.assertEqual(
            [call.kwargs["cwd"] for call in self.mock_run.call_args_list if call.args[0] == config], [SCAN_ROOT]
        )
        self.assertEqual(self.upgrade_environments(), [None])
        self.assert_project_cooldown_logged(PYPROJECT_TOML, "poetry solver.min-release-age")

    @kills.delete_statement(
        _poetry_choice, '_LOG.manager_not_run(pyproject_toml, "poetry", NotRunCause.NO_LOCK_FILE, poetry_lock)'
    )
    def test_poetry_does_not_run_for_a_project_without_a_poetry_lock(self):
        """Test that Poetry does not run for a project its table alone names, and that the log says why at debug."""
        contents = pyproject("package==1.0") + POETRY_TABLE
        left = self.files_after_update({PYPROJECT_TOML: contents}, _LOCKED)
        self.mock_run.assert_not_called()
        self.assertEqual(left[PYPROJECT_TOML], contents)
        fields = not_run("poetry", NotRunCause.NO_LOCK_FILE, POETRY_LOCK)
        self.assert_debug_logged_after_path(PYPROJECT_TOML, Logger.manager_not_run, **fields)
        self.assert_no_warnings_logged()

    def test_poetry_rather_than_uv_runs_for_a_project_beside_a_poetry_lock_with_a_tool_uv_table(self):
        """Test that the poetry.lock decides over the [tool.uv] table, so Poetry runs for the project and uv not."""
        self.files_after_update({PYPROJECT_TOML: pyproject("package>=1.0") + UV_TABLE, POETRY_LOCK: _LOCKED}, _LOCKED)
        self.assertIn("poetry", [command.executable for command in executed_commands(self.mock_run)])
        self.assertEqual(uv_locks(self.mock_run), [])

    def test_poetry_does_not_run_for_a_member_of_a_uv_workspace_whose_root_alone_has_a_poetry_lock(self):
        """Test that Poetry does not run for a project without a poetry.lock of its own, whatever its root has."""
        files = {PYPROJECT_TOML: root_declaring("other==1.0"), POETRY_LOCK: "", MEMBER: pyproject("package==1.0")}
        self.assertEqual(dict(self.files_after_update(files, _LOCKED, discovered=[MEMBER])), files)
        self.mock_run.assert_not_called()
        fields = not_run("poetry", NotRunCause.NO_LOCK_FILE, MEMBER.with_name("poetry.lock"))
        self.assert_debug_logged_after_path(MEMBER, Logger.manager_not_run, **fields)

    @kills.force_false(_poetry_choice, "not (config.declares_a_dependency or config.declares_a_poetry_dependency)")
    @kills.delete(_poetry_dependency_tables, ' if name.lower() != "python"')
    @kills.delete_statement(
        _poetry_choice, '_LOG.manager_not_run(pyproject_toml, "poetry", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)'
    )
    def test_poetry_does_not_run_for_a_project_that_declares_nothing_to_lock(self):
        """Test that Poetry does not run for a project whose Poetry table names the Python version alone."""
        contents = '[tool.poetry.dependencies]\npython = "^3.12"\n'
        left = self.files_after_update({PYPROJECT_TOML: contents, POETRY_LOCK: _LOCKED}, _LOCKED)
        self.mock_run.assert_not_called()
        self.assertEqual(left[PYPROJECT_TOML], contents)
        fields = not_run("poetry", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        self.assert_debug_logged_after_path(PYPROJECT_TOML, Logger.manager_not_run, **fields)
        self.assert_no_warnings_logged()

    @kills.replace(
        _poetry_choice,
        "config.declares_a_dependency or config.declares_a_poetry_dependency",
        "config.declares_a_dependency",
    )
    def test_poetry_runs_for_a_project_that_declares_its_dependencies_in_poetry_tables_alone(self):
        """Test that Poetry runs where only Poetry's own tables declare dependencies, and the moves are reported."""
        contents = '[tool.poetry.dependencies]\npython = "^3.12"\npackage = ">=1.0"\n'
        left = self.files_after_update(
            {PYPROJECT_TOML: contents, POETRY_LOCK: _LOCKED}, locked_package("package", "1.1")
        )
        self.assertEqual(left[PYPROJECT_TOML], contents)
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 3))

    def test_the_version_poetry_moves_a_dependency_without_an_exact_pin_to_is_reported(self):
        """Test that a dependency without an exact pin is reported at its line with the version Poetry moved it to."""
        left = self.files_after_update(_PROJECT, locked_package("package", "1.1"))
        self.assertEqual(left[PYPROJECT_TOML], _PROJECT[PYPROJECT_TOML])
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))
        self.assert_no_warnings_logged()

    def test_the_version_poetry_moves_a_dependency_its_own_table_declares_to_is_reported(self):
        """Test that a dependency in Poetry's own table is reported at its line with the version Poetry moved it to."""
        contents = f'{pyproject("other>=1.0")}[tool.poetry.group.dev.dependencies]\npackage = ">=1.0"\n'
        other = locked_package("other", "1.0")
        self.files_after_update(
            {PYPROJECT_TOML: contents, POETRY_LOCK: other + _LOCKED}, other + locked_package("package", "1.1")
        )
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 4))

    @kills.replace(_LockUpdate._report_moved_versions, "self.before.target.manager.name,", '"uv",')
    def test_a_version_poetry_moves_back_is_reported_as_moved_back(self):
        """Test that a version Poetry moves back for the cooldown is reported as moved back, without a changelog."""
        self.files_after_update(_PROJECT | {POETRY_LOCK: locked_package("package", "1.1")}, _LOCKED)
        self.mock_get.assert_not_called()
        self.assert_moved_back_logged("poetry", "package", "1.1", "1.0", Location(PYPROJECT_TOML, 2))

    @kills.replace(poetry, 'lock=("lock",)', 'lock=("check",)')
    def test_an_exact_pin_moves_to_the_version_poetry_locks(self):
        """Test that an exact pin moves to the version Poetry locks and is reported, after which Poetry locks again."""
        locked_after = locked_package("package", "1.1")
        left = self.files_after_update(_PINNED_PROJECT, locked_after)
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.1"))
        self.assertEqual(left[POETRY_LOCK], locked_after)
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))
        cooldown = os.environ | {"POETRY_SOLVER_MIN_RELEASE_AGE": str(COOLDOWN.default)}
        self.assertEqual(self.project_commands(), [(_LOCK, cooldown), (_UPGRADE, cooldown), (_LOCK, None)])

    def test_a_failed_update_is_reported_and_the_files_get_their_text_back(self):
        """Test that a failed `poetry update --lock` is reported, and that the files get back the text they held."""
        self.assertEqual(dict(self.files_after_update(_PINNED_PROJECT, LOCK_FAILS)), _PINNED_PROJECT)
        self.assert_errors_logged((Logger.tool_failed, dependencies_not_updated(PYPROJECT_TOML, "poetry")))

    @kills.replace(poetry, '"poetry", (2, 4)', '"poetry", (2, 3)')
    def test_a_poetry_before_2_4_does_not_update_the_project_which_is_warned_about(self):
        """Test that a Poetry before 2.4, which cannot apply a cooldown, does not run, and that this is warned about."""
        self.printed_poetry_version = "Poetry (version 2.3.0)"
        left = self.files_after_update(_PINNED_PROJECT, _LOCKED)
        self.assertEqual(executed_commands(self.mock_run), [POETRY_VERSION])
        self.assertEqual(dict(left), _PINNED_PROJECT)
        self.assert_old_poetry_logged("2.3.0")

    def assert_old_poetry_logged(self, version: str) -> None:
        """Assert that the run warned that the Poetry at the version cannot apply a cooldown, so it does not run."""
        reason = _old_manager_reason("poetry", SCAN_ROOT, version, "poetry self update to switch to a version that can")
        self.assert_logged(
            Logger.manager_cannot_run, location=Location(PYPROJECT_TOML), manager="poetry", reason=reason
        )

    def test_a_poetry_1_1_which_reports_its_version_without_parentheses_is_warned_about_as_too_old(self):
        """Test that Poetry 1.1, which prints `Poetry version 1.1.15`, is warned about as too old for a cooldown."""
        self.printed_poetry_version = "Poetry version 1.1.15"
        self.files_after_update(_PROJECT, _LOCKED)
        self.assert_old_poetry_logged("1.1.15")

    @kills.replace(poetry, '"poetry", (2, 4)', '"poetry", (2, 5)')
    def test_poetry_runs_from_the_first_version_that_applies_a_cooldown(self):
        """Test that Poetry 2.4.0, the first Poetry that applies a cooldown, updates the project."""
        self.printed_poetry_version = "Poetry (version 2.4.0)"
        self.files_after_update(_PROJECT, _LOCKED)
        self.assertEqual(len(self.upgrade_environments()), 1)

    @kills.replace(
        poetry.poetry_can_update,
        "is None:\n        return False",
        "is None:\n        return True",
        case="prints nothing",
    )
    @kills.replace(poetry.poetry_can_update, "else printed", 'else ""', case="prints its version in another form")
    def test_a_poetry_whose_version_cannot_be_read_does_not_update_the_project(self):
        """Test that Poetry does not run where Update-time cannot read the version it prints, which is warned about."""
        cases = {
            "prints nothing": ("", "it did not print a version"),
            "prints its version in another form": ("Poetry 2.5.3", "it printed Poetry 2.5.3, which is not a version"),
        }
        for case, (printed, reason) in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.printed_poetry_version = printed
                self.files_after_update(_PROJECT, _LOCKED)
                self.assertEqual(executed_commands(self.mock_run), [POETRY_VERSION])
                self.assert_logged(
                    Logger.tool_version_unknown, executable="poetry", directory=Location(SCAN_ROOT), reason=reason
                )

    @kills.replace(LockBeforeUpdate._lock_as_written, "manager = self.target.manager.name", 'manager = "uv"')
    @kills.delete(poetry._with_cooldown, "is_installed(_POETRY.name) and ")
    @kills.force_false(poetry.poetry_can_update, "not is_installed(_POETRY.name)")
    def test_without_poetry_on_the_path_the_project_is_reported_and_left_as_it_is(self):
        """Test that a project Poetry manages is reported, and left as it is, where Poetry is not on the path."""
        self.leave_off_the_path("poetry")
        self.assertEqual(dict(self.files_after_update(_PINNED_PROJECT, _LOCKED)), _PINNED_PROJECT)
        self.mock_run.assert_not_called()
        self.assert_tool_not_on_path_logged(PYPROJECT_TOML, "poetry")

    def test_poetry_updates_each_project_on_its_own_in_its_directory(self):
        """Test that Poetry updates the lock of each project it manages once, in the project's own directory."""
        other = SCAN_ROOT / "other/pyproject.toml"
        other_project = {
            other: pyproject("package>=1.0"),
            other.with_name("poetry.lock"): _LOCKED,
        }
        self.files_after_update(_PROJECT | other_project, _LOCKED, discovered=[PYPROJECT_TOML, other])
        upgrades = [command for command, _environment in self.project_commands() if "update" in command]
        directories = [command[command.index("--directory") + 1] for command in upgrades]
        self.assertEqual(directories, [str(SCAN_ROOT), str(other.parent)])

    def test_a_poetry_lock_that_cannot_be_read_is_reported_and_poetry_does_not_run(self):
        """Test that a poetry.lock the run cannot read is reported, and that Poetry does not run for its project."""
        files = FakeFiles(_PINNED_PROJECT)
        error = PermissionError(13, "Permission denied", str(POETRY_LOCK))
        files.read_errors[POETRY_LOCK] = error
        left = self.files_after_update(files, _LOCKED)
        self.assertEqual(executed_commands(self.mock_run), [POETRY_VERSION])
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.0"))
        self.assert_errors_logged((Logger.lock_not_read, {"location": Location(POETRY_LOCK), "error": str(error)}))
