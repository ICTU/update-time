"""Unit tests for the inline-script-metadata updater (discovery and orchestration of the uv package manager)."""

from typing import Final, override
from unittest.mock import Mock, patch
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.marker import Marker, Scope
from update_time.domain.redundancy import Cause, Reason, bound_decides_nothing
from update_time.io.log import FileContent, Logger
from update_time.package_managers.python.lock_update import LockNotRead, _LockUpdate, _Member
from update_time.package_managers.python.marker_policy import _bound_redundancy, _unkept_lock_bound_redundancy
from update_time.package_managers.python.uv.lock import _with_cutoffs
from update_time.package_managers.python.uv.uv import packages_with_a_user_cutoff
from update_time.package_managers.python.uv.workspace import _sourcing_files
from update_time.primitives.command import Command
from update_time.primitives.location import Location
from update_time.updaters.update_python_inline_script_metadata import _scripts, _update_python_inline_script_metadatas

from tests.file_mocks import FakeFiles
from tests.process_mocks import executed_commands
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.lock_files.lock_file_contents import locked_package
from tests.update_time.manifests.manifest_contents import script, uv_path_source
from tests.update_time.package_managers.python.uv.uv_settings import (
    CONFIGURED_EXCLUDE_NEWER,
    UNSET_EXCLUDE_NEWER,
    UV_BEFORE_ITS_MINIMUM,
)
from tests.update_time.sources.pypi_answers import YOUNG_CUTOFF, young_pypi_answer

from .scanning import PYPROJECT_TOML
from .uv_lock import (
    LOCK_FAILS,
    NEW_VERSION,
    NO_SOLUTION,
    UV_VERSION,
    UvLockTestCase,
    uv_locks,
)

# The script at the root of the scan, and the lock uv writes beside it.
_SCRIPT: Final[Path] = SCAN_ROOT / "tool.py"
_SCRIPT_LOCK: Final[Path] = SCAN_ROOT / "tool.py.lock"


class _ScriptLockTestCase(UvLockTestCase):
    """Base for the tests that run the inline script metadata updater with uv lock faked."""

    manifest = _SCRIPT
    lock_file = _SCRIPT_LOCK

    @override
    def update(self) -> None:
        """Run the inline script metadata updater."""
        _update_python_inline_script_metadatas()


# The checks over the dependencies are stubbed out so these tests focus on the update flow: each check makes registry
# requests of its own. `test_python_dependency_checks.py` tests what they report, while `ScriptRedundantDirectiveTest`
# below runs them.
@patch("update_time.updaters.update_python_inline_script_metadata.warn_about_python_dependencies", Mock())
class ScriptLockTest(_ScriptLockTestCase):
    """Unit tests for the exact pins of a script, which take the versions uv locks for the script."""

    @kills.replace(_with_cutoffs, "cooldown_cutoff(days)", "cooldown_cutoff(0)")
    def test_a_script_without_a_lock_takes_the_locked_versions_and_is_left_without_a_lock(self):
        """Test that an exact pin moves to the version uv locks, with the cooldown passed to uv, and the lock goes."""
        with patch(
            "update_time.package_managers.python.uv.lock.cooldown_cutoff", Mock(return_value="cutoff")
        ) as cutoff:
            left = self.files_after_update({_SCRIPT: script("package==1.0")}, _script_lock("1.1"))
        cutoff.assert_called_once_with(COOLDOWN.get())
        self.assertEqual(left[_SCRIPT], script("package==1.1"))
        self.assertEqual(self.text_locked_with_upgrade(), script("package>=1.0"))
        self.assertNotIn(_SCRIPT_LOCK, left)
        self.assert_none_logged(Logger.path, "path of the removed lock", location=Location(_SCRIPT_LOCK))
        as_written, upgrade = uv_locks(self.mock_run)
        self.assertEqual(
            [command[:4] for command in (as_written, upgrade)], [("uv", "lock", "--script", str(_SCRIPT))] * 2
        )
        self.assertEqual(["--upgrade" in command for command in (as_written, upgrade)], [False, True])
        cutoffs = [command[command.index("--exclude-newer") + 1] for command in (as_written, upgrade)]
        self.assertEqual(cutoffs, ["cutoff", "cutoff"])
        self.assert_new_version_logged("package", NEW_VERSION, Location(_SCRIPT, 4))
        self.assert_no_warnings_logged()

    def test_a_script_with_a_lock_keeps_it_locked_again_on_the_new_pins_without_the_cooldown(self):
        """Test that the lock a script had before the run is locked again on the new pins, without the cutoff."""
        files = {_SCRIPT: script("package==1.0"), _SCRIPT_LOCK: _script_lock("1.0")}
        left = self.files_after_update(files, _script_lock("1.1"))
        self.assertEqual(left[_SCRIPT], script("package==1.1"))
        self.assertEqual(left[_SCRIPT_LOCK], _script_lock("1.1"))
        self.assert_path_logged(_SCRIPT_LOCK)
        *_, (_, files_at_the_last_lock) = self.locks
        self.assertEqual(files_at_the_last_lock[_SCRIPT], script("package==1.1"))
        self.assertEqual(self.flag_passed_per_lock("--upgrade"), [False, True, False])
        self.assertEqual(self.flag_passed_per_lock("--exclude-newer"), [True, True, False])

    @kills.replace(_with_cutoffs, "exclude_newer_setting(target.command,", "exclude_newer_setting(UV.command,")
    def test_a_script_locks_without_a_cutoff_where_uvs_settings_for_the_script_hold_an_exclude_newer(self):
        """Test that uv locks the script with the exclude-newer its settings hold, rather than with a cutoff."""
        self.configured_exclude_newer = CONFIGURED_EXCLUDE_NEWER
        left = self.files_after_update({_SCRIPT: script("package==1.0")}, _script_lock("1.1"))
        self.assertEqual(left[_SCRIPT], script("package==1.1"))
        self.assertEqual(self.flag_passed_per_lock("--exclude-newer"), [False, False])
        self.assertIn(
            Command("uv", "lock", "--script", str(_SCRIPT), "--show-settings"), executed_commands(self.mock_run)
        )
        self.assert_cooldown_already_set_logged(_SCRIPT, "uv exclude-newer")

    @kills.replace(_with_cutoffs, "(*arguments.options, *options)", "arguments.options", case="no cutoff of its own")
    @kills.replace(
        packages_with_a_user_cutoff,
        "normalized_python_name(name)",
        "name",
        case="a cutoff of its own for the package",
    )
    @kills.delete(_with_cutoffs, " if arguments.options else {}", case="an exclude-newer in uv's settings")
    def test_a_young_exact_pin_gets_its_publication_date_as_the_cutoff_while_uv_resolves(self):
        """Test that uv gets the cutoff of a script's young pin where it gets the run's, unless the script sets one."""
        self.mock_get.side_effect = young_pypi_answer
        young = [f"package={YOUNG_CUTOFF}"]
        own_cutoff = '[tool.uv.exclude-newer-package]\nPackage = "3 days"'
        for case, (toml, exclude_newer, cutoffs) in {
            "no cutoff of its own": ("", UNSET_EXCLUDE_NEWER, [young, young, []]),
            "a cutoff of its own for the package": (own_cutoff, UNSET_EXCLUDE_NEWER, [[], [], []]),
            "an exclude-newer in uv's settings": ("", CONFIGURED_EXCLUDE_NEWER, [[], [], []]),
        }.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.configured_exclude_newer = exclude_newer
                files = {_SCRIPT: script("package==1.0", toml=toml), _SCRIPT_LOCK: _script_lock("1.0")}
                self.files_after_update(files, _script_lock("1.0"))
                self.assertEqual(self.package_cutoffs_per_lock(), cutoffs)

    def test_a_dependency_locked_at_several_versions_is_pinned_and_reported_at_the_lowest(self):
        """Test that a pin moves to the lowest version uv locks for the script, where it locks several."""
        for case, versions in {
            "the lower version listed first": ("1.1", "1.2"),
            "the higher version listed first": ("1.2", "1.1"),
        }.items():
            with self.subTest(case):
                left = self.files_after_update({_SCRIPT: script("package==1.0")}, _script_lock(*versions))
                self.assertEqual(left[_SCRIPT], script("package==1.1"))
                self.assert_new_version_logged("package", NEW_VERSION, Location(_SCRIPT, 4))

    def test_the_version_an_earlier_lock_moves_for_a_dependency_without_an_exact_pin_is_reported(self):
        """Test that where a script had a lock, the version it moves for a dependency without a pin is reported."""
        files = {_SCRIPT: script("package>=1.0"), _SCRIPT_LOCK: _script_lock("1.0")}
        self.assertEqual(self.files_after_update(files, _script_lock("1.1"))[_SCRIPT], script("package>=1.0"))
        self.assert_new_version_logged("package", NEW_VERSION, Location(_SCRIPT, 4))

    @kills.force_false(_sourcing_files, "not isinstance(file, PyprojectToml)")
    def test_a_pin_the_workspace_root_beside_the_script_sources_is_reported(self):
        """Test that a pin moves and is reported, though a workspace root beside the script sources its package."""
        root = f"[tool.uv.workspace]\nmembers = []\n{uv_path_source('package')}"
        files = {_SCRIPT: script("package==1.0"), PYPROJECT_TOML: root}
        self.assertEqual(self.files_after_update(files, _script_lock("1.1"))[_SCRIPT], script("package==1.1"))
        self.assert_new_version_logged("package", NEW_VERSION, Location(_SCRIPT, 4))

    def test_a_lock_the_run_cannot_remove_is_reported(self):
        """Test that a lock the run created and cannot remove is reported, and the script keeps its new pins."""
        files = FakeFiles({_SCRIPT: script("package==1.0")})
        error = PermissionError(13, "Permission denied", str(_SCRIPT_LOCK))
        files.remove_errors[_SCRIPT_LOCK] = error
        self.assertEqual(self.files_after_update(files, _script_lock("1.1"))[_SCRIPT], script("package==1.1"))
        self.assert_error_logged(Logger.file_not_removed, location=Location(_SCRIPT_LOCK), error=str(error))

    def test_a_lock_that_cannot_be_read_is_reported_and_its_script_is_left_as_it_is(self):
        """Test that a script's lock the run cannot read is reported, and that uv locks the other scripts alone."""
        other = SCAN_ROOT / "other.py"
        other_lock = SCAN_ROOT / "other.py.lock"
        contents = script("package==1.0")
        files = FakeFiles({_SCRIPT: contents, other: contents, other_lock: _script_lock("1.0")})
        error = PermissionError(13, "Permission denied", str(other_lock))
        files.read_errors[other_lock] = error
        left = self.files_after_update(files, _script_lock("1.1"), discovered=[_SCRIPT, other])
        self.assertEqual(left[_SCRIPT], script("package==1.1"))
        self.assertEqual(left[other], contents)
        self.assertEqual({command[3] for command in uv_locks(self.mock_run)}, {str(_SCRIPT)})
        self.assert_errors_logged((Logger.lock_not_read, {"location": Location(other_lock), "error": str(error)}))

    @kills.replace(LockNotRead.report_markers_for_a_later_run, "report_markers(", "(")
    def test_the_markers_of_a_script_whose_lock_cannot_be_read_are_reported(self):
        """Test that an item the marker language cannot read is warned about in a script whose lock is unreadable."""
        files = FakeFiles({_SCRIPT: script("package==1.0", marker="ignore[yankd]"), _SCRIPT_LOCK: _script_lock("1.0")})
        error = PermissionError(13, "Permission denied", str(_SCRIPT_LOCK))
        files.read_errors[_SCRIPT_LOCK] = error
        self.files_after_update(files, _script_lock("1.1"))
        self.assert_invalid_bracket_item_logged("package", Location(_SCRIPT, 4), "yankd")
        self.assert_errors_logged((Logger.lock_not_read, {"location": Location(_SCRIPT_LOCK), "error": str(error)}))

    @kills.replace(_scripts, "FileContent.INLINE_SCRIPT_METADATA", "FileContent.DEPENDENCIES")
    def test_a_py_file_that_cannot_be_read_is_reported_and_skipped(self):
        """Test that a .py file the run cannot read is reported, and that uv locks the other scripts alone."""
        other = SCAN_ROOT / "other.py"
        error = PermissionError(13, "Permission denied", str(other))
        files = FakeFiles({other: script("package==1.0"), _SCRIPT: script("package==1.0")})
        files.read_errors[other] = error
        left = self.files_after_update(files, _script_lock("1.1"), discovered=[other, _SCRIPT])
        self.assertEqual(left[_SCRIPT], script("package==1.1"))
        self.assertEqual({command[3] for command in uv_locks(self.mock_run)}, {str(_SCRIPT)})
        self.assert_unreadable_file_logged(other, FileContent.INLINE_SCRIPT_METADATA, error)

    def test_without_an_earlier_lock_a_dependency_without_an_exact_pin_gets_no_new_version(self):
        """Test that a dependency without an exact pin is left as it is, and its locked version is not reported."""
        left = self.files_after_update({_SCRIPT: script("package>=1.0")}, _script_lock("1.1"))
        self.assertEqual(left[_SCRIPT], script("package>=1.0"))
        self.mock_get.assert_not_called()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    @kills.delete(_scripts, "_LOG.path(path)")
    def test_a_failed_uv_lock_of_the_script_as_written_is_reported_at_error_and_nothing_locks_after_it(self):
        """Test that a script's failed first lock is reported after its checked line, and nothing locks after it."""
        contents = script("package==1.0", marker="ignore[update]")
        left = self.updated_with_failing_lock(contents)
        self.assertEqual(self.flag_passed_per_lock("--upgrade"), [False])
        self.assertEqual(left[_SCRIPT], contents)
        self.assert_command_stderr_logged(stderr=NO_SOLUTION)
        self.assert_dependencies_not_updated_logged(_SCRIPT, "uv lock")
        self.assert_path_logged_first(_SCRIPT)
        self.assert_recognised_marker_logged("package", Location(_SCRIPT, 4), Marker(ignored_scopes=Scope.UPDATE))

    @kills.delete(
        _scripts,
        " and has_block(text)",
        raises='tomlkit.exceptions.ParseError: Invalid key "import os" at line 1 col 9',
    )
    def test_skip_py_file_without_script_block(self):
        """Test that a .py file without a `# /// script` block is left untouched and not logged as checked."""
        contents = "import os\n\nprint(os.getcwd())\n"
        left = self.files_after_update({_SCRIPT: contents}, LOCK_FAILS)
        self.mock_run.assert_not_called()
        self.mock_get.assert_not_called()
        self.assertEqual(left[_SCRIPT], contents)
        self.assert_no_new_version_logged()
        self.assert_no_debug_logged()


def _script_lock(*versions: str, package: str = "package") -> str:
    """Return a script's lock that lists the package among the script's requirements, and locks it at the versions.

    uv locks a package at several versions where it forks the resolution, one per Python version or platform.
    """
    requirements = f'[manifest]\nrequirements = [{{ name = "{package}", specifier = ">=1.0" }}]\n'
    packages = "\n".join(locked_package(package, version) for version in versions)
    return f"version = 1\n\n{requirements}\n{packages}"


# A script with a marked pin of `package` on 1.0, beside its lock.
_MARKED_SCRIPT: Final[dict[Path, str]] = {
    _SCRIPT: script("package==1.0", marker="ignore[yanked]"),
    _SCRIPT_LOCK: _script_lock("1.0"),
}


class ScriptRedundantDirectiveTest(_ScriptLockTestCase):
    """Unit tests for the directives a run reports as redundant in a script that uv locks."""

    def test_a_directive_steering_the_lock_is_not_reported_as_redundant(self):
        """Test that an `ignore[update]` on a range in a script that has a lock goes unreported."""
        files = {
            _SCRIPT: script("package>=0.9", marker="ignore[update] set[cooldown=30]"),
            _SCRIPT_LOCK: _script_lock("1.0"),
        }
        self.files_after_update(files, _script_lock("1.0"))
        self.assert_redundant_directive_logged(
            Cause.UV_PACKAGE_COOLDOWN_SETTING, "package", Location(_SCRIPT, 4), "set[cooldown=30]"
        )

    def test_a_script_whose_uv_is_older_than_its_minimum_is_not_checked(self):
        """Test that a uv before its minimum runs its version query alone, and leaves the script unchecked."""
        self.printed_uv_version = UV_BEFORE_ITS_MINIMUM
        left = self.assert_not_checked(_MARKED_SCRIPT)
        self.assertEqual(executed_commands(self.mock_run), [UV_VERSION])
        self.assertEqual(dict(left), dict(_MARKED_SCRIPT))
        self.assert_manager_too_old_logged(_SCRIPT, "uv", "0.9.16", "0.9.17")

    def test_a_script_whose_uv_is_not_on_the_path_is_not_checked(self):
        """Test that a script whose uv is not on the path gets the error, and its pin is not checked."""
        self.leave_off_the_path("uv")
        self.assert_not_checked(_MARKED_SCRIPT)
        self.assert_manager_not_on_path_logged(_SCRIPT, "uv")

    def test_an_ignore_update_on_a_dependency_without_an_exact_pin_is_reported_where_the_script_had_no_lock(self):
        """Test that the `ignore[update]` is reported, since the run removes the lock that would keep the version."""
        contents = script("package>=0.9", marker="ignore[update]")
        self.files_after_update({_SCRIPT: contents}, _script_lock("1.0"), lock_as_written=_script_lock("1.0"))
        self.assert_redundant_directive_logged(
            Cause.MANAGER_RESOLVES_THE_VERSION, "package", Location(_SCRIPT, 4), "ignore[update]"
        )

    @kills.delete(
        _unkept_lock_bound_redundancy,
        "if declaration.pins_a_version else bound_decides_nothing(Cause.MANAGER_RESOLVES_THE_VERSION)",
        case="specifier bound",
    )
    @kills.replace(
        _Member.bounded_declarations,
        "if self.policy.bound_redundancy(declaration) is None]",
        "if is_narrowable(declaration)]",
        case="specifier bound",
    )
    @kills.replace(
        _bound_redundancy,
        "Cause.URL_RATHER_THAN_VERSION",
        "Cause.MANAGER_RESOLVES_THE_VERSION",
        case="bound on a direct URL",
    )
    def test_a_bound_on_a_dependency_without_an_exact_pin_narrows_nothing_and_is_reported_where_the_script_had_no_lock(
        self,
    ):
        """Test that a bound on a range narrows nothing, and is reported as deciding nothing alone, as the lock goes."""
        url = "other @ https://example.com/other-1.0.tar.gz"
        cases: dict[str, tuple[str, str, str, Reason]] = {
            "specifier bound": (
                "package>=0.9",
                "allow[update>=1]",
                "package",
                bound_decides_nothing(Cause.MANAGER_RESOLVES_THE_VERSION),
            ),
            "bound on a direct URL": (
                url,
                "allow[update<2]",
                "other",
                bound_decides_nothing(Cause.URL_RATHER_THAN_VERSION),
            ),
        }
        for case, (spec, bound, dependency, reason) in cases.items():
            with self.subTest(case):
                contents = script(spec, marker=bound)
                self.files_after_update({_SCRIPT: contents}, _script_lock("1.0"), lock_as_written=_script_lock("1.0"))
                self.assertEqual(self.text_locked_with_upgrade(), contents)
                self.assert_redundant_directive_logged(reason, dependency, Location(_SCRIPT, 4), bound)


class ScriptCheckTest(_ScriptLockTestCase):
    """Unit tests for the version a run checks a script's dependency at."""

    def test_a_dependency_without_an_exact_pin_is_checked_at_the_version_the_scripts_lock_records(self):
        """Test that a range is warned about where the script's lock that the run leaves records a yanked release."""
        self.yank_releases("1.1")
        self.files_after_update(
            {_SCRIPT: script("package>=1.0"), _SCRIPT_LOCK: _script_lock("1.0")}, _script_lock("1.1")
        )
        self.assert_yanked_dependency_logged("package", "1.1", Location(_SCRIPT, 4))

    @kills.replace(
        _LockUpdate.results,
        "lock_file.recorded_versions(member.before.project_directory)",
        "(lock_file.recorded_versions(member.before.project_directory) if self.before.target.keeps_the_lock else None)",
    )
    def test_a_script_is_checked_at_the_lock_the_run_cannot_remove(self):
        """Test that a range in a script is checked at the version in the lock the run wrote and could not remove."""
        self.yank_releases("1.1")
        files = FakeFiles({_SCRIPT: script("package>=1.0")})
        error = PermissionError(13, "Permission denied", str(_SCRIPT_LOCK))
        files.remove_errors[_SCRIPT_LOCK] = error
        self.files_after_update(files, _script_lock("1.1"))
        self.assert_error_logged(Logger.file_not_removed, location=Location(_SCRIPT_LOCK), error=str(error))
        self.assert_yanked_dependency_logged("package", "1.1", Location(_SCRIPT, 4))
