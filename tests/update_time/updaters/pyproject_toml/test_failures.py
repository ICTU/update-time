"""Unit tests for the pyproject.toml updater where a file, a lock, or uv fails it."""

from typing import Final
from unittest.mock import call, patch
lazy from pathlib import Path

from mutation_time.mutation import (
    _Registration,  # simplint: ignore[private-import-path] # annotates with it
    kills,
)
from update_time.io.log import FileContent, Logger, WriteFailureConsequence
from update_time.lock_files.uv_lock import UvLock, _dependencies, _dependency, _Lock, _package
from update_time.manifests import pyproject_config
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.package_managers.uv.lock import _LockTarget, _LockUpdate
from update_time.package_managers.uv.uv import settings_hold_exclude_newer
from update_time.primitives.location import Location
from update_time.updaters.update_pyproject_toml import _update_pyproject_tomls

from tests.file_mocks import FakeFiles, mock_path
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_fields import dependencies_not_updated
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.updaters.scanning import PYPROJECT_TOML, discovered_file
from tests.update_time.updaters.uv_lock import LOCK_FAILS, NO_SOLUTION, uv_locks

from .pyproject_toml_test_cases import (
    MEMBER,
    UV_LOCK,
    UV_TABLE,
    UpdatedPyprojectTomlTestCase,
    locked_project,
    root_declaring,
    uv_lock_contents,
)

# A run stops with one of these errors once the pyproject.toml updater stops checking that a table is a table.
_ARRAYS_NOT_IN_A_TABLE: Final[str] = "AttributeError: 'str' object has no attribute 'items'"
_KEYS_NOT_IN_A_TABLE: Final[str] = "AttributeError: 'str' object has no attribute 'get'"


def _kills_table_check(row: str, table: str, error: str) -> _Registration:
    """Return a decorator registering the mutation that deletes the row checking that the table is a table."""
    return kills.delete(
        pyproject_config,
        f"    ({row}, is_table),\n",
        raises=error,
        case=table,
    )


class FailureTest(UpdatedPyprojectTomlTestCase):
    """Unit tests for files and locks that cannot be read or written, and for uv locks that fail or cannot run."""

    @kills.replace(
        _LockUpdate._rewrite,
        "OSError",
        "ValueError",
        raises="PermissionError: [Errno 13] Permission denied: '/member/pyproject.toml'",
    )
    def test_a_pyproject_toml_that_cannot_be_written_gives_the_workspace_its_files_back(self):
        """Test that a pyproject.toml the run cannot write is reported, and its workspace gets its files back."""
        files = FakeFiles(
            {
                PYPROJECT_TOML: root_declaring("package==1.0"),
                MEMBER: pyproject("package==1.0"),
                UV_LOCK: uv_lock_contents("1.0"),
            }
        )
        error = PermissionError(13, "Permission denied", str(MEMBER))
        files.write_errors[MEMBER] = error
        left = self.files_after_update(files, uv_lock_contents("1.1"), discovered=[PYPROJECT_TOML, MEMBER])
        self.assertEqual(left[PYPROJECT_TOML], root_declaring("package==1.0"))
        self.assertEqual(self.flag_passed_per_lock("--upgrade"), [False])
        self.assert_file_not_written_logged(MEMBER, error, WriteFailureConsequence.LOCKED_TOGETHER)

    @kills.delete(
        _LockTarget._read,
        "UnicodeDecodeError",
        raises="UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
        case="a uv.lock that is not UTF-8",
    )
    @kills.delete(
        _LockTarget._read,
        "OSError, ",
        raises="PermissionError: [Errno 13] Permission denied: '/other/uv.lock'",
        case="a uv.lock without read permission",
    )
    def test_a_uv_lock_that_cannot_be_read_is_reported_and_its_workspace_is_left_as_it_is(self):
        """Test that an unreadable uv.lock is reported, and that only the other workspaces get uv and a cooldown."""
        other = SCAN_ROOT / "other/pyproject.toml"
        other_lock = SCAN_ROOT / "other/uv.lock"
        for case, error in {
            "a uv.lock without read permission": PermissionError(13, "Permission denied", str(other_lock)),
            "a uv.lock that is not UTF-8": UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        }.items():
            with self.subTest(case):
                contents = pyproject("package==1.0")
                files = FakeFiles(
                    {PYPROJECT_TOML: contents, UV_LOCK: uv_lock_contents("1.0"), other: contents, other_lock: ""}
                )
                files.read_errors[other_lock] = error
                discovered = [PYPROJECT_TOML, other]
                with patch("update_time.package_managers.uv.lock.configure_cooldown") as configure_cooldown:
                    left = self.files_after_update(files, uv_lock_contents("1.1"), discovered=discovered)
                self.assertEqual(configure_cooldown.call_args_list, [call(PYPROJECT_TOML)])
                self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.1"))
                self.assertEqual(left[other], contents)
                directories = {command[command.index("--directory") + 1] for command in uv_locks(self.mock_run)}
                self.assertEqual(directories, {str(SCAN_ROOT)})
                self.assert_errors_logged(
                    (Logger.lock_not_read, {"location": Location(other_lock), "error": str(error)})
                )

    def test_a_uv_lock_that_cannot_be_written_back_is_reported_and_the_pyproject_toml_is_written_back(self):
        """Test that a failed uv lock reports a uv.lock it cannot write back, and gives the pyproject.toml its text.

        The uv.lock keeps the version the `--upgrade` lock moved the pin to, which Update-time does not report.
        """
        contents = pyproject("package==1.0")
        files = FakeFiles(locked_project(contents))
        error = PermissionError(13, "Permission denied", str(UV_LOCK))
        files.write_errors[UV_LOCK] = error
        left = self.files_after_update(files, (uv_lock_contents("1.1"), LOCK_FAILS))
        self.assertEqual(left[PYPROJECT_TOML], contents)
        self.assertEqual(left[UV_LOCK], uv_lock_contents("1.1"))
        self.assert_errors_logged(
            (Logger.tool_failed, dependencies_not_updated(PYPROJECT_TOML, "uv lock")),
            (Logger.file_not_restored, {"location": Location(UV_LOCK), "error": str(error)}),
        )
        self.assert_no_new_version_logged()

    def test_a_failed_uv_lock_keeps_the_cooldown_the_run_wrote(self):
        """Test that uv locks the pyproject.toml with the cooldown the run wrote, and a failed lock leaves it there."""
        contents = pyproject("package==1.0") + UV_TABLE
        cooldown = 'exclude-newer = "7 days"\n'

        def configure_cooldown(root: Path) -> None:
            PyprojectToml(root).write(PyprojectToml(root).text() + cooldown)

        with patch("update_time.package_managers.uv.lock.configure_cooldown", side_effect=configure_cooldown):
            left = self.files_after_update(locked_project(contents), LOCK_FAILS)
        self.assert_dependencies_not_updated_logged(PYPROJECT_TOML, "uv lock")
        (_, files_at_the_first_lock), *_ = self.locks
        self.assertEqual(files_at_the_first_lock[PYPROJECT_TOML], contents + cooldown)
        self.assertEqual(left[PYPROJECT_TOML], contents + cooldown)

    @kills.force_true(
        _Lock.read,
        "is_array(packages)",
        raises="TypeError: 'int' object is not iterable",
        case="packages that are a number",
    )
    @kills.force_false(
        _package,
        "not is_table(value)",
        raises="AttributeError: 'int' object has no attribute 'get'",
        case="a package that is a number",
    )
    @kills.force_true(
        _package,
        "is_table(source)",
        raises="AttributeError: 'int' object has no attribute 'values'",
        case="a package whose source is a number",
    )
    @kills.force_true(
        _Lock.read,
        "is_table(manifest)",
        raises="AttributeError: 'int' object has no attribute 'get'",
        case="a manifest that is a number",
    )
    @kills.delete(
        _dependencies,
        " if is_array(array) else None",
        raises="TypeError: 'int' object is not iterable",
        case="a package whose dependencies are a number",
    )
    @kills.delete(
        _dependencies,
        " if is_table(table) else None",
        raises="AttributeError: 'int' object has no attribute 'values'",
        case="a package whose extras are a number",
    )
    @kills.force_false(
        _dependency,
        "not is_table(value)",
        raises="AttributeError: 'int' object has no attribute 'get'",
        case="a dependency that is a number",
    )
    def test_a_uv_lock_of_another_shape_than_uv_writes_is_left_to_uv_to_report(self):
        """Test that a uv.lock of another shape than uv writes is locked by uv, whose failure is reported."""
        contents = pyproject("package==1.0")
        for case, uv_lock in {
            "packages that are a number": "package = 5\n",
            "a package that is a number": "package = [1]\n",
            "a package whose source is a number": '[[package]]\nname = "project"\nsource = 5\n',
            "a manifest that is a number": "manifest = 5\n",
            "a package whose dependencies are a number": '[[package]]\nname = "project"\ndependencies = 5\n',
            "a package whose extras are a number": '[[package]]\nname = "project"\noptional-dependencies = 5\n',
            "a dependency that is a number": '[[package]]\nname = "project"\ndependencies = [1]\n',
        }.items():
            with self.subTest(case):
                left = self.files_after_update({PYPROJECT_TOML: contents, UV_LOCK: uv_lock}, LOCK_FAILS)
                self.assert_dependencies_not_updated_logged(PYPROJECT_TOML, "uv lock")
                self.assertEqual(left[PYPROJECT_TOML], contents)

    def test_a_failed_uv_lock_of_the_file_as_written_is_reported_at_error_and_nothing_locks_after_it(self):
        """Test that where uv cannot lock the file as written, the run reports that at error and stops there."""
        left = self.updated_with_failing_lock(pyproject("package>=1.0") + UV_TABLE)
        self.assertEqual(self.flag_passed_per_lock("--upgrade"), [False])
        self.assertNotIn(PYPROJECT_TOML, left.written_paths)
        self.mock_get.assert_not_called()
        self.assert_command_stderr_logged(stderr=NO_SOLUTION)
        self.assert_dependencies_not_updated_logged(PYPROJECT_TOML, "uv lock")

    @kills.delete(UvLock.restore, "missing_ok=True")
    def test_a_failed_uv_lock_writes_the_files_the_run_rewrote_back(self):
        """Test that a uv lock failing without an earlier uv.lock gives the workspace's files back, and logs that."""
        files = {PYPROJECT_TOML: root_declaring("package==1.0"), MEMBER: pyproject("package==1.0")}
        self.assertEqual(dict(self.files_after_update(files, (LOCK_FAILS,), discovered=list(files))), files)
        self.assert_errors_logged(
            (Logger.tool_failed, dependencies_not_updated(PYPROJECT_TOML, "uv lock")),
            (Logger.tool_failed, dependencies_not_updated(MEMBER, "uv lock")),
        )
        self.assert_no_new_version_logged()

    @kills.delete_statement(settings_hold_exclude_newer, 'if not is_installed("uv"):\n        return False')
    def test_a_uv_missing_from_the_path_is_reported_in_one_line(self):
        """Test that a missing uv is reported in one line naming the file, and that Update-time does not run it."""
        self.leave_off_the_path("uv")
        self.mock_run.side_effect = FileNotFoundError("uv")
        mock_pyproject_toml = discovered_file(self.mock_glob, pyproject("package==1.0") + UV_TABLE)
        self.update()
        self.assert_left_alone(mock_pyproject_toml)
        self.assert_tool_not_on_path_logged(mock_pyproject_toml, "uv")

    def test_skip_invalid_pyproject_toml(self):
        """Test that an unparsable pyproject.toml is logged as checked, then skipped with a warning, and uv not run."""
        mock_pyproject_toml = discovered_file(self.mock_glob, '[project]\ndependencies = ["package==1.0"\n')
        self.update()
        self.assert_left_alone(mock_pyproject_toml)
        self.assert_invalid_file_logged(mock_pyproject_toml, "TOML")
        self.assert_path_logged_first(mock_pyproject_toml)
        self.assert_no_new_version_logged()

    @kills.replace(
        _update_pyproject_tomls,
        "FileContent.DEPENDENCIES)) is None:\n            continue",
        "FileContent.DEPENDENCIES)) is None:\n            _LOG.invalid_file(path, FORMAT)\n            continue",
    )
    def test_a_pyproject_toml_that_cannot_be_read_is_warned_about_as_unreadable_and_skipped(self):
        """Test that a pyproject.toml the run cannot read is warned about as unreadable rather than as invalid TOML."""
        not_utf_8 = mock_path("", parent=SCAN_ROOT)
        not_utf_8.read_text.side_effect = error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        self.mock_glob.return_value = [not_utf_8]
        self.update()
        self.assert_left_alone(not_utf_8)
        self.assert_unreadable_file_logged(not_utf_8, FileContent.DEPENDENCIES, error)

    @_kills_table_check('("project", "optional-dependencies")', "project.optional-dependencies", _ARRAYS_NOT_IN_A_TABLE)
    @_kills_table_check('("dependency-groups",)', "dependency-groups", _ARRAYS_NOT_IN_A_TABLE)
    @_kills_table_check('("tool",)', "tool", _KEYS_NOT_IN_A_TABLE)
    @_kills_table_check('("tool", "uv")', "tool.uv", _KEYS_NOT_IN_A_TABLE)
    @_kills_table_check('("build-system",)', "build-system", _KEYS_NOT_IN_A_TABLE)
    @kills.force_true(
        pyproject_config._is_well_formed,
        "all(isinstance(array, list) for _, array in [*_uv_arrays(table), *_build_requirements(table)])",
        case="project.dependencies",
    )
    @kills.delete(pyproject_config._is_well_formed, ", *_build_requirements(table)", case="build-system.requires")
    @kills.replace(
        pyproject_config._is_well_formed,
        "[*_uv_arrays(table), *_build_requirements(table)]",
        "[*_build_requirements(table)]",
        case="project.dependencies",
    )
    def test_skip_pyproject_toml_whose_tables_or_arrays_hold_another_value(self):
        """Test that the updater warns about and skips a pyproject.toml whose tables or arrays hold another value."""
        cases = {
            "tool": 'tool = "x"\n',
            "tool.uv": '[tool]\nuv = "x"\n',
            "project.optional-dependencies": '[project]\noptional-dependencies = "x"\n',
            "dependency-groups": 'dependency-groups = "x"\n',
            "build-system": 'build-system = "x"\n',
            "project.dependencies": '[project]\ndependencies = "x"\n',
            "build-system.requires": '[build-system]\nrequires = "x"\n',
        }
        for case, contents in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.mock_get.reset_mock()
                mock_pyproject_toml = discovered_file(self.mock_glob, contents)
                self.update()
                self.assert_left_alone(mock_pyproject_toml)
                self.assert_invalid_file_logged(mock_pyproject_toml, "pyproject.toml")
