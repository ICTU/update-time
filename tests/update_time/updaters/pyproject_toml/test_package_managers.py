"""Unit tests for which pyproject.toml files the updater runs uv for, and which it hands to the checks."""

from typing import Final
from unittest.mock import ANY, Mock, patch
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path

from mutation_time.mutation import kills
from update_time.domain.marker import Marker, Threshold
from update_time.io.log import (
    Logger,
    NotRunCause,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _python_managers_reason,
)
from update_time.manifests import pyproject_config
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.package_managers.uv.manager_choice import (
    _ManagerNames,
    _warn_about_the_managers,
    policy_for_a_project_left_as_it_is,
)
from update_time.primitives.location import Location

from tests.file_mocks import FakeFiles
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_fields import not_run
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.updaters.scanning import PYPROJECT_TOML, discovered_file
from tests.update_time.updaters.uv_lock import uv_locks

from .pyproject_toml_test_cases import (
    MEMBER,
    PDM_TABLE,
    POETRY_LOCK,
    UV_LOCK,
    UV_TABLE,
    PyprojectTomlTestCase,
    UpdatedPyprojectTomlTestCase,
    locked_project,
    root_declaring,
    scan_from_the_member,
    uv_lock_contents,
    workspace_above_the_scan,
)

# A `[tool.uv]` table that tells uv not to manage the project.
_UV_TABLE_UNMANAGED: Final[str] = "[tool.uv]\nmanaged = false\n"

# A `[tool.poetry]` table, which poetry-core reads its settings from.
_POETRY_TABLE: Final[str] = '[tool.poetry]\nname = "x"\n'

# The lock file of pdm beside the pyproject.toml at the root of the scan.
_PDM_LOCK: Final[Path] = SCAN_ROOT / "pdm.lock"

# A pyproject.toml that declares build requirements alone, which uv neither resolves nor locks.
_BUILD_REQUIREMENTS_ALONE: Final[str] = '[build-system]\nrequires = ["hatchling==1.20.0"]\n'


class PackageManagerTest(UpdatedPyprojectTomlTestCase):
    """Unit tests for running uv for the files it manages alone, and for the files another manager manages."""

    def test_uv_not_run_for_a_file_that_declares_nothing_to_lock(self):
        """Test that uv does not run, nor get its cooldown, for a pyproject.toml that declares nothing to lock."""
        cases = {
            "tool configuration alone": "[tool.ruff]\nline-length = 100\n",
            "empty dependency arrays": "[project]\ndependencies = []\n\n[dependency-groups]\ndev = []\n",
            "build requirements alone": _BUILD_REQUIREMENTS_ALONE,
        }
        for case, contents in cases.items():
            with self.subTest(case):
                self.assert_uv_not_run_for({PYPROJECT_TOML: contents})
                self.assert_debug_logged_after_path(
                    PYPROJECT_TOML,
                    Logger.manager_not_run,
                    **not_run("uv", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE),
                )

    def assert_uv_not_run_for(self, files: Mapping[Path, str], discovered: Sequence[Path] = ()) -> None:
        """Assert that updating the files does not run uv, ask PyPI, or configure the cooldown, and leaves the files."""
        self.mock_run.reset_mock()
        self.mock_get.reset_mock()
        with patch("update_time.package_managers.uv.lock.configure_cooldown") as configure_cooldown:
            left = self.files_after_update(files, uv_lock_contents("1.1"), discovered=discovered)
        self.mock_run.assert_not_called()
        self.mock_get.assert_not_called()
        configure_cooldown.assert_not_called()
        self.assertEqual(dict(left), files)

    @kills.delete_statement(
        policy_for_a_project_left_as_it_is,
        '_LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NOT_A_UV_PROJECT, UvLock.beside(root).path)',
        case="neither a uv.lock nor a [tool.uv] table",
    )
    @kills.delete_statement(
        policy_for_a_project_left_as_it_is,
        '_LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.MARKED_UNMANAGED, root)',
        case="a [tool.uv] table that sets managed = false",
    )
    def test_uv_not_run_for_a_file_uv_does_not_manage(self):
        """Test that uv does not run, nor get its cooldown, for a pyproject.toml that uv does not manage."""
        marked_unmanaged = pyproject("package==1.0") + _UV_TABLE_UNMANAGED
        cases = {
            "neither a uv.lock nor a [tool.uv] table": (
                {PYPROJECT_TOML: pyproject("package==1.0")},
                not_run("uv", NotRunCause.NOT_A_UV_PROJECT, UV_LOCK),
            ),
            "a [tool.uv] table that sets managed = false": (
                locked_project(marked_unmanaged),
                not_run("uv", NotRunCause.MARKED_UNMANAGED, PYPROJECT_TOML),
            ),
        }
        for case, (files, fields) in cases.items():
            with self.subTest(case):
                self.assert_uv_not_run_for(files)
                self.assert_debug_logged_after_path(PYPROJECT_TOML, Logger.manager_not_run, **fields)

    def test_uv_not_run_for_a_file_pdm_or_poetry_manages(self):
        """Test that uv does not run, nor get its cooldown, for a file pdm or Poetry manages, and the log names that."""
        cases = {
            "a [tool.poetry] table": ({PYPROJECT_TOML: pyproject("package==1.0") + _POETRY_TABLE}, "poetry"),
            "a [tool.pdm] table": ({PYPROJECT_TOML: pyproject("package==1.0") + PDM_TABLE}, "pdm"),
            "a pdm.lock": ({PYPROJECT_TOML: pyproject("package==1.0"), _PDM_LOCK: ""}, "pdm"),
            "a poetry.lock beside a [tool.uv] table": (
                {PYPROJECT_TOML: pyproject("package==1.0") + UV_TABLE, POETRY_LOCK: ""},
                "poetry",
            ),
            "a pdm.lock beside a [tool.poetry] table": (
                {PYPROJECT_TOML: pyproject("package==1.0") + _POETRY_TABLE, _PDM_LOCK: ""},
                "pdm",
            ),
            "a poetry.lock beside a file that declares its dependencies under [tool.poetry.dependencies]": (
                {PYPROJECT_TOML: '[tool.poetry.dependencies]\npackage = "1.0"\n', POETRY_LOCK: ""},
                "poetry",
            ),
            "a [tool.pdm] table beside [tool.uv] managed = false": (
                {PYPROJECT_TOML: pyproject("package==1.0") + PDM_TABLE + _UV_TABLE_UNMANAGED},
                "pdm",
            ),
        }
        for case, (files, manager) in cases.items():
            with self.subTest(case):
                self.assert_uv_not_run_for(files)
                self.assert_path_logged_first(PYPROJECT_TOML)
                self.assert_unsupported_package_manager_logged(PYPROJECT_TOML, manager, "uv")

    def test_uv_not_run_for_a_file_whose_signals_name_more_than_one_manager(self):
        """Test that uv does not run, nor get its cooldown, for a file whose tables name two managers."""
        self.assert_uv_not_run_for({PYPROJECT_TOML: pyproject("package==1.0") + _POETRY_TABLE + PDM_TABLE})
        self.assert_path_logged_first(PYPROJECT_TOML)
        reason = _python_managers_reason([], ["poetry", "pdm"])
        self.assert_logged(Logger.manager_cannot_run, location=Location(PYPROJECT_TOML), manager="uv", reason=reason)

    @kills.force_false(_warn_about_the_managers, "pyproject_toml != root and is_scanned(root)")
    def test_uv_not_run_for_a_workspace_whose_root_names_another_manager_and_the_root_alone_is_warned_about(self):
        """Test that a root beside two managers' lock files gets the warning, and its member a pointer to it."""
        files = {
            PYPROJECT_TOML: root_declaring("other==1.0"),
            MEMBER: pyproject("package==1.0"),
            UV_LOCK: uv_lock_contents("1.0"),
            _PDM_LOCK: "",
        }
        self.assert_uv_not_run_for(files, discovered=[PYPROJECT_TOML, MEMBER])
        reason = _python_managers_reason([UV_LOCK, _PDM_LOCK], [])
        fields: _Fields = {"location": Location(PYPROJECT_TOML), "manager": "uv", "reason": reason}
        self.assert_warnings_logged((Logger.manager_cannot_run, fields))
        self.assert_logged_among_others(
            Logger.manager_not_run,
            location=Location(MEMBER),
            **not_run("uv", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, PYPROJECT_TOML),
        )

    def test_uv_runs_for_a_workspace_whose_member_has_the_lock_file_and_the_table_of_another_manager(self):
        """Test that the lock file and the table of a workspace member do not decide which manager manages it."""
        cases = {
            "a member beside a pdm.lock, the root beside a uv.lock": {
                PYPROJECT_TOML: root_declaring("other==1.0"),
                MEMBER: pyproject("package==1.0"),
                MEMBER.with_name("pdm.lock"): "",
                UV_LOCK: uv_lock_contents("1.0"),
            },
            "a member with a [tool.pdm] table, the root without a lock file": {
                PYPROJECT_TOML: root_declaring("other==1.0"),
                MEMBER: pyproject("package==1.0") + PDM_TABLE,
            },
        }
        for case, files in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.files_after_update(files, uv_lock_contents("1.0"), discovered=[PYPROJECT_TOML, MEMBER])
                self.assertTrue(uv_locks(self.mock_run))
                self.assert_no_warnings_logged()

    @kills.delete(_warn_about_the_managers, " and is_scanned(root)")
    def test_the_lock_file_beside_a_workspace_root_outside_the_scan_names_the_manager_of_a_member(self):
        """Test that a member whose root lies outside the scan, beside a pdm.lock, is reported as pdm's."""
        files = {**workspace_above_the_scan(pyproject("package==1.0")), _PDM_LOCK: ""}
        with scan_from_the_member():
            self.assert_uv_not_run_for(files, discovered=[MEMBER])
            self.assert_unsupported_package_manager_logged(MEMBER, "pdm", "uv")

    def test_uv_not_run_for_a_member_whose_workspace_root_lies_outside_the_scan_root(self):
        """Test that uv does not run, nor get its cooldown, for a member whose workspace root lies outside the scan."""
        files = workspace_above_the_scan(pyproject("package==1.0"))
        with scan_from_the_member():
            self.assert_uv_not_run_for(files, discovered=[MEMBER])
            fields = not_run("uv", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, PYPROJECT_TOML)
            self.assert_debug_logged_after_path(MEMBER, Logger.manager_not_run, **fields)

    def test_a_marker_in_a_file_uv_does_not_run_for_is_recognised(self):
        """Test that the marker on a build requirement of a pyproject.toml that uv does not run for is reported."""
        build_requirement = '[build-system]\nrequires = ["hatchling==1.20.0"]  # update-time: set[stale-after=0]\n'
        mock_pyproject_toml = discovered_file(self.mock_glob, build_requirement)
        self.update()
        self.assert_left_alone(mock_pyproject_toml)
        marker = Marker(stale=Threshold(value=0))
        self.assert_recognised_marker_logged("hatchling", Location(mock_pyproject_toml, 2), marker)

    @kills.replace(
        pyproject_config, '("dependencies", "optional-dependencies")', '("dependencies",)', case="dynamic extras"
    )
    @kills.replace(
        pyproject_config,
        '_DYNAMIC_DEPENDENCY_FIELDS: Final[tuple[str, ...]] = ("dependencies", "optional-dependencies")',
        '_DYNAMIC_DEPENDENCY_FIELDS: Final[tuple[str, ...]] = ("optional-dependencies",)',
        case="dynamic dependencies",
    )
    @kills.delete(
        pyproject_config._uv_arrays,
        '*_declared(table, ("tool", "uv", "dev-dependencies")),',
        case="uv's legacy dev-dependencies",
    )
    def test_uv_runs_for_each_array_it_resolves(self):
        """Test that uv runs for a pyproject.toml whose only dependency sits in an array or a field uv resolves."""
        cases = {
            "uv's legacy dev-dependencies": '[tool.uv]\ndev-dependencies = ["package==1.0"]\n',
            "dynamic dependencies": '[project]\nname = "a"\ndynamic = ["dependencies"]\n',
            "dynamic extras": '[project]\nname = "a"\ndynamic = ["optional-dependencies"]\n',
        }
        for case, contents in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                self.files_after_update(locked_project(contents), uv_lock_contents("1.0"))
                self.assertTrue(uv_locks(self.mock_run))

    @kills.delete(_ManagerNames.managers, '("uv",) if "uv" in self.tables else ')
    def test_uv_runs_for_a_project_it_manages_whose_build_backend_has_a_table_of_its_own(self):
        """Test that a `[tool.poetry]` table beside a `[tool.uv]` table, without a lock file, has uv move the pin."""
        files = {PYPROJECT_TOML: pyproject("package==1.0") + _POETRY_TABLE + UV_TABLE}
        left = self.files_after_update(files, uv_lock_contents("1.1"))
        self.assertTrue(uv_locks(self.mock_run))
        self.assertIn("package==1.1", left[PYPROJECT_TOML])
        self.assert_no_warnings_logged()


class CheckedPinsTest(PyprojectTomlTestCase):
    """Unit test for handing the discovered manifests to the checks uv-delegated updaters share."""

    @patch("update_time.updaters.update_pyproject_toml.warn_about_pins")
    def test_the_discovered_manifests_are_checked(self, warn: Mock):
        """Test that the checks are handed every manifest the scan found, whether uv manages and runs for it or not."""
        build_requirements_alone = SCAN_ROOT / "tools/pyproject.toml"
        not_a_uv_project = SCAN_ROOT / "legacy/pyproject.toml"
        files = FakeFiles(
            {
                PYPROJECT_TOML: pyproject("django==3.2.0"),
                UV_LOCK: uv_lock_contents("3.2.0", "django"),
                build_requirements_alone: _BUILD_REQUIREMENTS_ALONE,
                not_a_uv_project: pyproject("django==3.2.0"),
            }
        )
        self.mock_run.return_value = Mock(stdout="", stderr="")
        self.mock_glob.return_value = [PYPROJECT_TOML, build_requirements_alone, not_a_uv_project]
        with files.patched():
            self.update()
        self.mock_get.assert_not_called()
        warn.assert_called_once_with(
            [PyprojectToml(path) for path in self.mock_glob.return_value], ANY, ANY, left_out=ANY
        )
