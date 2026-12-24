"""Unit tests for the checks the pyproject.toml updater runs at the versions the lock records."""

from typing import Final

from mutation_time.mutation import kills

from update_time.domain.marker import Scope
from update_time.io.log import Logger
from update_time.lock_files.python_lock import recorded_versions_of
from update_time.manifests.pyproject_config import PoetryDependency
from update_time.package_managers.python.lock_update import LockingManager, _LockUpdate
from update_time.primitives.location import Location
from update_time.references.delegated import warn_about_pinned_versions
from update_time.updaters.python_dependency_checks import _versions_to_check, warn_about_python_dependencies

from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.lock_files.lock_file_contents import locked_package, requirements_compiled_by_uv
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.sources.osv_answers import osv
from tests.update_time.sources.pypi_answers import pypi_answer, pypi_index, yanked_file
from tests.update_time.updaters.fixtures import ADVISORY, VULNERABILITY
from tests.update_time.updaters.scanning import PYPROJECT_TOML

from .pyproject_toml_test_cases import (
    MEMBER,
    POETRY_LOCK,
    UV_LOCK,
    PyprojectTomlTestCase,
    forked_uv_lock,
    locked_project,
    uv_lock_contents,
)

# A project that declares `package` as a dependency on line 2, and as a build requirement on line 4.
_BUILD_REQUIREMENT_NAMED_AS_A_DEPENDENCY: Final[str] = (
    '[project]\ndependencies = ["package>=1.0"]\n[build-system]\nrequires = ["package>=1.0"]\n'
)


class LockedVersionCheckTest(PyprojectTomlTestCase):
    """Unit tests for the version a dependency is checked at: its exact pin, or else each version its lock records."""

    def test_a_dependency_without_an_exact_pin_is_checked_for_a_yank_and_a_vulnerability_at_the_locked_version(self):
        """Test that a range is warned about where the uv.lock the run leaves records a yanked, vulnerable release."""
        self.yank_releases("1.1")
        with osv(ADVISORY):
            self.files_after_update(locked_project(pyproject("package>=1.0")), uv_lock_contents("1.1"))
        location = Location(PYPROJECT_TOML, 2)
        self.assert_yanked_dependency_logged("package", "1.1", location, among_others=True)
        self.assert_vulnerable_dependency_logged("package", "1.1", VULNERABILITY, location, among_others=True)

    @kills.append(_versions_to_check, "lock_result.versions_locked_for(declaration)", "[:1]")
    def test_a_dependency_locked_at_several_versions_is_checked_at_each(self):
        """Test that a range uv locks at a version per Python is warned about at each version the lock records."""
        self.yank_releases("1.2", "1.5")
        files = {PYPROJECT_TOML: pyproject("package>=1.0"), UV_LOCK: forked_uv_lock("1.1", "1.4")}
        self.files_after_update(files, forked_uv_lock("1.2", "1.5"))
        location = Location(PYPROJECT_TOML, 2)
        self.assert_yanked_dependency_logged("package", "1.2", location, among_others=True)
        self.assert_yanked_dependency_logged("package", "1.5", location, among_others=True)

    @kills.replace(_LockUpdate.results, "recorded_versions(member.before.project_directory)", 'recorded_versions(".")')
    def test_a_workspace_members_dependency_is_checked_at_the_version_the_roots_lock_records_for_it(self):
        """Test that a range in a member is warned about where the workspace root's uv.lock records a yanked release."""
        self.yank_releases("1.1")
        files = {
            PYPROJECT_TOML: '[tool.uv.workspace]\nmembers = ["member"]\n',
            MEMBER: pyproject("package>=1.0"),
            UV_LOCK: uv_lock_contents("1.0", project_source="member"),
        }
        self.files_after_update(files, uv_lock_contents("1.1", project_source="member"), discovered=[MEMBER])
        self.assert_yanked_dependency_logged("package", "1.1", Location(MEMBER, 2))

    @kills.delete(warn_about_python_dependencies, " if not file_policy.versions_checked_elsewhere(declaration)")
    def test_a_dependency_in_the_source_of_a_compiled_file_is_left_to_the_requirements_updater(self):
        """Test that a range in a source of a compiled file is not checked at the uv.lock, since the compiled pin is."""
        self.yank_releases("1.1")
        compiled_file = SCAN_ROOT / "requirements.txt"
        files = {
            PYPROJECT_TOML: pyproject("package>=1.0"),
            UV_LOCK: uv_lock_contents("1.0"),
            compiled_file: requirements_compiled_by_uv("pyproject.toml", pin="package==1.1"),
        }
        self.files_after_update(files, uv_lock_contents("1.1"), discovered=[PYPROJECT_TOML, compiled_file])
        self.mock_get.assert_called()
        self.assert_none_logged(Logger.yanked_dependency, "yanked dependency")

    @kills.replace(warn_about_pinned_versions, "or pin.declaration not in declarations_with_a_yank", "or True")
    def test_a_yank_directive_on_a_range_locked_at_several_versions_is_needed_where_one_of_them_is_yanked(self):
        """Test that an `ignore[yanked]` silencing the yank of one locked version is not redundant at the other."""
        index = pypi_index("1.2", "1.5", files=[yanked_file("package-1.2.tar.gz"), {"filename": "package-1.5.tar.gz"}])
        self.mock_get.side_effect = lambda url, **_options: index if "/simple/" in url else pypi_answer(url)
        marked = pyproject("package>=1.0", marker="ignore[yanked]")
        self.files_after_update(
            {PYPROJECT_TOML: marked, UV_LOCK: forked_uv_lock("1.1", "1.4")}, forked_uv_lock("1.2", "1.5")
        )
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(Scope.YANKED, "package", Location(PYPROJECT_TOML, 2), "ignore[yanked]")

    @kills.replace(
        recorded_versions_of, "by_name.get(normalized_python_name(dependency), [])", "by_name.get(dependency, [])"
    )
    def test_a_dependency_the_file_spells_its_own_way_is_checked_at_the_version_the_lock_records(self):
        """Test that a range whose name the lock spells otherwise is checked at the version the lock records."""
        self.yank_releases("1.1")
        files = {
            PYPROJECT_TOML: pyproject("typing_extensions>=1.0"),
            UV_LOCK: uv_lock_contents("1.0", "typing-extensions"),
        }
        self.files_after_update(files, uv_lock_contents("1.1", "typing-extensions"))
        self.assert_yanked_dependency_logged("typing_extensions", "1.1", Location(PYPROJECT_TOML, 2))

    def test_a_build_requirement_is_not_checked_at_the_version_the_lock_records_for_a_dependency_of_its_name(self):
        """Test that a range among the build requirements, which uv does not lock, goes without the lock's version."""
        self.yank_releases("1.1")
        self.files_after_update(locked_project(_BUILD_REQUIREMENT_NAMED_AS_A_DEPENDENCY), uv_lock_contents("1.1"))
        self.assert_yanked_dependency_logged("package", "1.1", Location(PYPROJECT_TOML, 2))

    def test_a_yank_directive_on_a_dependency_without_an_exact_pin_silences_the_yank_of_the_locked_version(self):
        """Test that an `ignore[yanked]` on a range silences the yank of the version the lock records, and is needed."""
        self.yank_releases("1.1")
        files = locked_project(pyproject("package>=1.0", marker="ignore[yanked]"))
        self.files_after_update(files, uv_lock_contents("1.1"))
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(Scope.YANKED, "package", Location(PYPROJECT_TOML, 2), "ignore[yanked]")

    @kills.delete(_versions_to_check, "if not declaration.current_version")
    def test_an_exact_pin_is_checked_at_its_pin_alone(self):
        """Test that a pin with an environment marker is checked at its version, not at the one the lock records."""
        self.yank_releases("1.0", "1.1")
        pin = pyproject("package==1.0; python_version < '3.13'")
        self.files_after_update(locked_project(pin), uv_lock_contents("1.1"))
        self.assert_yanked_dependency_logged("package", "1.0", Location(PYPROJECT_TOML, 2))


class PoetryLockedVersionCheckTest(PyprojectTomlTestCase):
    """Unit tests for the version a dependency of a project Poetry manages is checked at."""

    lock_file = POETRY_LOCK
    upgrade_word = "update"

    def test_a_yank_directive_on_an_entry_of_poetrys_own_table_silences_the_yank_of_the_locked_version(self):
        """Test that an `ignore[yanked]` on an entry of Poetry's own table silences the yank poetry.lock records."""
        self.yank_releases("1.1")
        entry = 'package = ">=1.0"  # update-time: ignore[yanked]\n'
        contents = f'[tool.poetry]\nname = "x"\n[tool.poetry.dependencies]\n{entry}'
        self.files_after_update(
            {PYPROJECT_TOML: contents, POETRY_LOCK: locked_package("package", "1.0")}, locked_package("package", "1.1")
        )
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(Scope.YANKED, "package", Location(PYPROJECT_TOML, 4), "ignore[yanked]")

    @kills.replace(
        LockingManager.locks,
        "not declaration.build_requirement and (self.locks_poetry_tables or not declaration.poetry_table)",
        "self.locks_poetry_tables or not (declaration.poetry_table or declaration.build_requirement)",
    )
    def test_a_build_requirement_is_not_checked_at_the_version_the_poetry_lock_records(self):
        """Test that a range among the build requirements, which Poetry does not lock, goes without its version."""
        self.yank_releases("1.1")
        self.files_after_update(
            {PYPROJECT_TOML: _BUILD_REQUIREMENT_NAMED_AS_A_DEPENDENCY, POETRY_LOCK: locked_package("package", "1.0")},
            locked_package("package", "1.1"),
        )
        self.assert_yanked_dependency_logged("package", "1.1", Location(PYPROJECT_TOML, 2))

    @kills.force_empty_string(PoetryDependency._version, "_exact_version(self.version_constraint)")
    def test_an_exact_pin_in_poetrys_own_table_is_checked_without_a_poetry_lock(self):
        """Test that a yanked, vulnerable pin in Poetry's own table is warned about where Poetry does not run."""
        self.yank_releases("1.0")
        contents = '[tool.poetry.dependencies]\npackage = "1.0"\n'
        with osv(ADVISORY):
            left = self.files_after_update({PYPROJECT_TOML: contents}, None)
        self.assertEqual(dict(left), {PYPROJECT_TOML: contents})
        location = Location(PYPROJECT_TOML, 2)
        self.assert_yanked_dependency_logged("package", "1.0", location, among_others=True)
        self.assert_vulnerable_dependency_logged("package", "1.0", VULNERABILITY, location, among_others=True)
