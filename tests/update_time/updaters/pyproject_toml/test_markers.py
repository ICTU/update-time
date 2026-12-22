"""Unit tests for the markers in a pyproject.toml."""

from contextlib import nullcontext
from typing import Final
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.bound import BoundRedundancy
from update_time.domain.marker import Marker, Scope
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import (
    Cause,
    Reason,
    RedundantBound,
    bound_decides_nothing,
    redundant_warning_directives,
)
from update_time.io.log import Logger
from update_time.markers.parser import parse_directives
from update_time.package_managers import manager_version
from update_time.package_managers.python.lock_update import LockBeforeUpdate, LockNotRead, _Member
from update_time.package_managers.python.manager_choice import (
    _other_manager_choice,
    _pdm_choice,
    manager_choice,
)
from update_time.package_managers.python.marker_policy import (
    _bound_redundancy,
    _current_version_redundancy,
    _hold_back_redundancy,
    _unchecked_scopes,
    _versions_locked_for,
    current_version,
    kept_lock_policy,
    package_cooldown_redundancy,
)
from update_time.package_managers.python.pdm.pdm import _read_pdm_workspace
from update_time.package_managers.python.poetry import _read_poetry_project
from update_time.package_managers.python.requirements_compiler import RequirementsCompiler
from update_time.package_managers.python.requirements_txt_files import _RequirementsTxtFiles, requirements_txt_files
from update_time.package_managers.python.uv.lock import _read_workspace
from update_time.primitives.command import Command
from update_time.primitives.location import Location
from update_time.updaters.update_pyproject_toml import _update_pyproject_tomls
from update_time.updaters.uv_pins import warn_about_pins

from tests.file_mocks import FakeFiles
from tests.process_mocks import executed_commands
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.lock_files.lock_file_contents import (
    locked_package,
    requirements_compiled_by_pip_compile,
    requirements_compiled_by_uv,
)
from tests.update_time.manifests.manifest_contents import pyproject, pyproject_per_line
from tests.update_time.package_managers.python.uv.uv_settings import UV_BEFORE_ITS_MINIMUM
from tests.update_time.updaters.scanning import PYPROJECT_TOML
from tests.update_time.updaters.uv_lock import NEW_VERSION, UV_VERSION, uv_locks

from .pyproject_toml_test_cases import (
    MEMBER,
    PDM_LOCK,
    PDM_ROOT,
    PDM_TABLE,
    POETRY_LOCK,
    POETRY_TABLE,
    ROOT_SOURCING_OTHER,
    UV_LOCK,
    PyprojectTomlTestCase,
    UpdatedPyprojectTomlTestCase,
    forked_uv_lock,
    locked_project,
    scan_from_the_member,
    uv_lock_contents,
    workspace_above_the_scan,
)

# A requirements file that uv compiled from the pyproject.toml at the scan root, pinning `package==1.0`, and its path.
_COMPILED_FROM_PYPROJECT: Final[str] = requirements_compiled_by_uv("pyproject.toml", pin="package==1.0")
_COMPILED_FILE: Final[Path] = SCAN_ROOT / "requirements.txt"
_DEV_COMPILED_FILE: Final[Path] = SCAN_ROOT / "requirements-dev.txt"

# A uv.lock before the run that leaves out `package`, since it locks another package.
_LOCK_WITHOUT_THE_PACKAGE: Final[str] = uv_lock_contents("1.0", "other")


class MarkerTest(UpdatedPyprojectTomlTestCase):
    """Unit tests for the markers that steer the versions uv locks for a pyproject.toml."""

    @kills.delete(LockBeforeUpdate.steered_update, "member.warn_about_redundant_bounds(self.log)")
    @kills.replace(
        _Member.warn_about_redundant_bounds, "current_version=version", "current_version=declaration.current_version"
    )
    def test_a_bound_that_decides_nothing_at_the_current_version_is_redundant(self):
        """Test that a bound blocking every update at the version locked before is warned about."""
        directive = "ignore[update>=1.0]"
        self.files_after_update(locked_project(pyproject("package>=0.9", marker=directive)), uv_lock_contents("1.0"))
        reason = RedundantBound(BoundRedundancy.BLOCKS_ALL, "1.0")
        location = Location(PYPROJECT_TOML, 2)
        self.assert_redundant_directive_logged(reason, "package", location, directive, among_others=True)

    @kills.replace(
        _versions_locked_for,
        "by_name.get(normalized_python_name(declaration.dependency), [])",
        "by_name.get(declaration.dependency, [])",
    )
    def test_a_level_on_a_name_spelled_its_own_way_narrows_the_requirement_uv_locks(self):
        """Test that a level on a name the file spells its own way joins the requirement uv locks.

        The level is anchored at the version uv locks for the file as written, and the file keeps the text it wrote.
        """
        contents = pyproject("Package>=0.9", marker="set[max-update-level=patch]")
        left = self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("Package>=0.9", "Package==1.0.*,>=0.9"))
        self.assertEqual(left[PYPROJECT_TOML], contents)

    def test_a_level_narrows_the_requirement_uv_locks(self):
        """Test that a level joins the requirement uv locks, together with a bound beside it."""
        cases = {
            "set[max-update-level=minor]": "package==1.*,>=0.9",
            "set[max-update-level=minor] allow[update<1.5]": "package<1.5,==1.*,>=0.9",
            "set[max-update-level=minor] ignore[update>=1.2,<1.4]": "package==1.0,>=0.9",
        }
        for directives, locked_spec in cases.items():
            with self.subTest(directives=directives):
                contents = pyproject("package>=0.9", marker=directives)
                self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
                self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=0.9", locked_spec))

    def test_a_bound_that_cannot_narrow_the_requirement_holds_the_declaration_on_its_current_version(self):
        """Test that uv locks the current version where a bound leaves it out or a specifier cannot carry the bound."""
        cases = {
            "exact pin left out": ("package==1.0", "allow[update<1]", "package==1.0,>=1.0"),
            "version locked before left out": ("package>=0.9", "allow[update<1]", "package==1.0,>=0.9"),
            "bound without an allow form": ("package==1.0", "ignore[update>=1.1,<1.3]", "package==1.0,>=1.0"),
        }
        for case, (spec, bound, locked) in cases.items():
            with self.subTest(case):
                contents = pyproject(spec, marker=bound)
                left = self.files_after_update(locked_project(contents), uv_lock_contents("1.0"))
                self.assertEqual(self.text_locked_with_upgrade(), contents.replace(spec, locked))
                self.assertEqual(left[PYPROJECT_TOML], contents)

    def test_an_ignore_update_holds_a_dependency_on_the_version_a_lock_of_the_file_as_written_records(self):
        """Test that an `ignore[update]` holds the version uv locks for the file as written, not a stale lock's."""
        contents = pyproject("package>=1.1", marker="ignore[update]")
        left = self.files_after_update(
            locked_project(contents), uv_lock_contents("1.2"), lock_as_written=uv_lock_contents("1.2")
        )
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=1.1", "package==1.2,>=1.1"))
        self.assertEqual(left[PYPROJECT_TOML], contents)
        location = Location(PYPROJECT_TOML, 2)
        self.assert_recognised_marker_logged("package", location, Marker(ignored_scopes=Scope.UPDATE))
        self.assert_ignored_logged("package", location, "ignore[update]", among_others=True)

    def test_a_marker_holds_the_update_back(self):
        """Test that a pin whose marker holds its update back keeps its version, and is reported as held back."""
        left = self.updated_pin(marker="ignore[update]")
        location = Location(PYPROJECT_TOML, 2)
        self.assertNotIn(PYPROJECT_TOML, left.written_paths)
        self.mock_get.assert_not_called()  # a pin nothing updates costs no request for its changelog
        self.assert_no_new_version_logged()
        self.assert_recognised_marker_logged("package", location, Marker(ignored_scopes=Scope.UPDATE))
        self.assert_ignored_logged("package", location, "ignore[update]", among_others=True)

    def test_a_name_declared_twice_and_held_back_once_stays_on_the_held_back_version(self):
        """Test that a name declared twice is relaxed on the line its marker leaves, and stays where uv locks it."""
        held_back = '[project]\ndependencies = ["package==1.0"]  # update-time: ignore[update]\n[dependency-groups]\n'
        contents = f'{held_back}dev = ["package==1.0"]\n'
        # uv locks the name at the version the held-back pin names, since the held-back line allows that version alone.
        lock_text = uv_lock_contents("1.0")
        left = self.files_after_update({PYPROJECT_TOML: contents, UV_LOCK: lock_text}, lock_text)
        self.assertEqual(self.text_locked_with_upgrade(), f'{held_back}dev = ["package>=1.0"]\n')
        self.assertEqual(left[PYPROJECT_TOML], contents)
        self.assert_no_new_version_logged()

    def test_an_invalid_bracket_item_is_warned_about_and_the_pin_updates(self):
        """Test that an item the marker language cannot read warns, and the pin updates as usual."""
        for directive, item in {"ignore[stlae]": "stlae", "ignore[update": "[update"}.items():
            with self.subTest(directive=directive):
                left = self.updated_pin(marker=directive)
                self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.1", marker=directive))
                self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))
                self.assert_invalid_bracket_item_logged("package", Location(PYPROJECT_TOML, 2), item)
                self.assert_no_ignored_logged()


class RedundantDirectiveTest(PyprojectTomlTestCase):
    """Unit tests for the directives a run reports as redundant in a pyproject.toml."""

    def test_a_directive_steering_the_lock_is_not_reported_as_redundant(self):
        """Test that an `ignore[update]` and a bound on a dependency without an exact pin go unreported."""
        for directive in ("ignore[update]", "allow[update<2]"):
            with self.subTest(directive=directive):
                contents = pyproject("package>=0.9", marker=f"{directive} set[cooldown=30]")
                self.files_after_update(locked_project(contents), uv_lock_contents("1.0"))
                self.assert_cooldown_per_run_logged()

    def assert_cooldown_per_run_logged(self) -> None:
        """Assert that the `set[cooldown=30]` on the dependency `pyproject()` declares was warned about as redundant."""
        self.assert_redundant_directive_logged(
            Cause.COOLDOWN_PER_RUN, "package", Location(PYPROJECT_TOML, 2), "set[cooldown=30]"
        )

    @kills.replace(
        _bound_redundancy,
        "Cause.BUILD_REQUIREMENT_NOT_LOCKED",
        "Cause.MANAGER_RESOLVES_THE_VERSION",
        case="build requirement",
    )
    @kills.replace(
        _bound_redundancy, "Cause.URL_RATHER_THAN_VERSION", "Cause.MANAGER_RESOLVES_THE_VERSION", case="direct URL"
    )
    @kills.replace(
        _bound_redundancy,
        "Cause.ENVIRONMENT_MARKER_PIN",
        "Cause.MANAGER_RESOLVES_THE_VERSION",
        case="exact pin with an environment marker",
    )
    @kills.replace(
        _bound_redundancy,
        "Cause.UPDATE_HELD_BACK",
        "Cause.MANAGER_RESOLVES_THE_VERSION",
        case="exact pin beside an ignore[update]",
    )
    def test_a_bound_update_time_does_not_narrow_by_is_reported_as_deciding_nothing(self):
        """Test that a bound stays out of the lock and is reported where Update-time does not narrow the requirement."""
        build_requirement = (
            '[project]\ndependencies = ["package>=0.9"]\n'
            '[build-system]\nrequires = ["hatchling>=1.0"]  # update-time: allow[update<2]\n'
        )
        url = "other @ https://example.com/other-1.0.tar.gz"
        cases: dict[str, tuple[str, str, int, Reason]] = {
            "build requirement": (
                build_requirement,
                "hatchling",
                4,
                bound_decides_nothing(Cause.BUILD_REQUIREMENT_NOT_LOCKED),
            ),
            "direct URL": (
                pyproject_per_line(url, "package>=0.9", marker="allow[update<2]"),
                "other",
                3,
                bound_decides_nothing(Cause.URL_RATHER_THAN_VERSION),
            ),
            "exact pin with an environment marker": (
                pyproject_per_line("other==1.0; python_version < '3.13'", marker="allow[update<2]"),
                "other",
                3,
                bound_decides_nothing(Cause.ENVIRONMENT_MARKER_PIN),
            ),
            "exact pin beside an ignore[update]": (
                pyproject_per_line("other==1.0", marker="ignore[update] allow[update<2]"),
                "other",
                3,
                bound_decides_nothing(Cause.UPDATE_HELD_BACK),
            ),
        }
        for case, (contents, dependency, line, reason) in cases.items():
            with self.subTest(case):
                self.files_after_update(locked_project(contents), uv_lock_contents("1.0"))
                self.assertEqual(self.text_locked_with_upgrade(), contents)
                self.assert_redundant_directive_logged(
                    reason, dependency, Location(PYPROJECT_TOML, line), "allow[update<2]"
                )

    def test_an_ignore_update_in_a_file_uv_does_not_manage_is_reported(self):
        """Test that an `ignore[update]` in a file uv does not manage is reported."""
        contents = pyproject("package==1.0", marker="ignore[update]")
        self.assertEqual(dict(self.files_after_update({PYPROJECT_TOML: contents}, None)), {PYPROJECT_TOML: contents})
        self.assert_redundant_directive_logged(
            Cause.UNMANAGED_FILE, "package", Location(PYPROJECT_TOML, 2), "ignore[update]"
        )
        self.assert_no_ignored_logged()

    @kills.replace(
        RequirementsCompiler.steering_policy,
        "policy.hold_back_redundancy(reference) if reference.current_version else None",
        "policy.hold_back_redundancy(reference)",
        case="ignore[update]",
    )
    @kills.replace(
        RequirementsCompiler.steering_policy,
        "policy.bound_redundancy(reference) if reference.current_version else None",
        "policy.bound_redundancy(reference)",
        case="allow[update<2]",
    )
    def test_a_directive_steering_the_update_is_not_redundant_in_a_source_of_a_recompiled_file(self):
        """Test that a directive steering the recompile is not redundant in a pyproject.toml uv does not manage."""
        for directive in ("ignore[update]", "allow[update<2]"):
            with self.subTest(directive):
                self.update_a_source(pyproject("package>=1", marker=directive))
                location = Location(PYPROJECT_TOML, 2)
                self.assert_recognised_marker_logged("package", location, parse_directives(directive))
                self.assert_no_redundant_directive_logged()

    def update_a_source(
        self, source: str, compiled_text: str = _COMPILED_FROM_PYPROJECT, *, uv_lock: str | None = None
    ) -> None:
        """Run the update over the pyproject.toml holding the source, the file compiled from it, and any uv.lock."""
        files = {PYPROJECT_TOML: source, _COMPILED_FILE: compiled_text}
        if uv_lock is not None:
            files[UV_LOCK] = uv_lock
        self.files_after_update(files, uv_lock, discovered=[PYPROJECT_TOML, _COMPILED_FILE])

    @kills.replace(
        _RequirementsTxtFiles.updates_the_pin,
        "declaration.location.path in self.pyproject_tomls_without_a_manager",
        "declaration.location.path in self.compiler_of()",
    )
    def test_an_exact_pin_in_a_source_of_a_file_update_time_does_not_recompile_is_neither_checked_nor_logged(self):
        """Test that the updater leaves an exact pin in a source unchecked, and logs nothing about the compiled file."""
        compiled_text = _COMPILED_FROM_PYPROJECT.replace("-o requirements.txt", "-o other.txt")
        self.update_a_source(pyproject("package==1.0", marker="ignore[yanked]"), compiled_text)
        self.assert_recognised_marker_logged("package", Location(PYPROJECT_TOML, 2), parse_directives("ignore[yanked]"))
        self.mock_get.assert_not_called()
        self.assert_none_logged(Logger.compiled_file_left_as_it_is, "compiled file left as it is")

    @kills.replace(
        requirements_txt_files,
        "path for path in sources_left_alone if is_pyproject_toml(path) and names_no_manager(path)",
        "path for path in sources_left_alone if is_pyproject_toml(path)",
    )
    def test_a_source_uv_manages_is_updated_where_the_tool_of_its_compiled_file_cannot_run(self):
        """Test that uv locks a pyproject.toml it manages where pip-compile, which compiles from it, is missing."""
        self.leave_off_the_path("pip-compile")
        pip_compiled = requirements_compiled_by_pip_compile("pyproject.toml", output=None)
        self.update_a_source(pyproject("package==1.0"), pip_compiled, uv_lock=uv_lock_contents("1.0"))
        self.assertTrue(uv_locks(self.mock_run))

    @kills.force_false(
        _update_pyproject_tomls, "path in requirements_txts.pyproject_tomls_left_alone", case="uv not on the path"
    )
    @kills.replace(manager_version, "(0, 9, 17)", "(0, 9, 16)", case="uv too old")
    def test_a_source_of_a_compiled_file_whose_tool_cannot_run_is_not_checked(self):
        """Test that a pyproject.toml source of a file whose uv is missing or too old is not checked or reported."""
        cases = {"uv not on the path": (("uv",), self.printed_uv_version), "uv too old": ((), UV_BEFORE_ITS_MINIMUM)}
        for case, (missing, printed_uv_version) in cases.items():
            with self.subTest(case):
                self.leave_off_the_path(*missing)
                self.printed_uv_version = printed_uv_version
                self.mock_get.reset_mock()
                self.update_a_source(pyproject("package==1.0", marker="ignore[yanked]"))
                self.mock_get.assert_not_called()
                self.assert_none_logged(Logger.recognised_marker, "recognised marker")

    @kills.force_false(
        requirements_txt_files, "compiled_from is not None and not any(map(compiled_from, compiled.sources))"
    )
    @kills.delete(_update_pyproject_tomls, ", compiled_from=is_pyproject_toml")
    def test_only_the_tool_of_a_file_compiled_from_a_pyproject_toml_is_asked_its_version(self):
        """Test that the pyproject.toml updater asks uv, which compiles from it, its version, and not pip-compile."""
        files = {
            PYPROJECT_TOML: pyproject("package==1.0"),
            _COMPILED_FILE: requirements_compiled_by_pip_compile("requirements.in"),
            SCAN_ROOT / "requirements.in": "flask==1.0\n",
            _DEV_COMPILED_FILE: requirements_compiled_by_uv("pyproject.toml", output="requirements-dev.txt"),
        }
        self.files_after_update(files, None, discovered=[PYPROJECT_TOML, _COMPILED_FILE, _DEV_COMPILED_FILE])
        commands = executed_commands(self.mock_run)
        self.assertIn(UV_VERSION, commands)
        self.assertNotIn(Command("pip-compile", "--version"), commands)

    @kills.replace(
        _RequirementsTxtFiles.source_policy,
        "None if self.updates_the_pin(declaration) else policy.hold_back_redundancy(declaration)",
        "policy.hold_back_redundancy(declaration)",
    )
    def test_an_ignore_update_on_an_exact_pin_in_a_source_is_logged_as_holding_the_update_back(self):
        """Test that an `ignore[update]` on an exact pin the requirements updater updates holds the update back."""
        self.update_a_source(pyproject("package==1.0", marker="ignore[update]"))
        self.assert_ignored_logged("package", Location(PYPROJECT_TOML, 2), among_others=True)
        self.assert_no_redundant_directive_logged()

    @kills.delete(_RequirementsTxtFiles.source_policy, "versions_checked_elsewhere=self._checks_the_versions_of,")
    @kills.delete(redundant_warning_directives, " and not versions_checked_elsewhere")
    def test_a_yank_directive_on_a_requirement_without_an_exact_pin_in_a_source_is_not_judged_here(self):
        """Test that the pyproject.toml updater leaves a yank directive in a source to the requirements updater."""
        self.update_a_source(pyproject("package>=1", marker="ignore[yanked]"))
        self.assert_recognised_marker_logged("package", Location(PYPROJECT_TOML, 2), parse_directives("ignore[yanked]"))
        self.assert_no_redundant_directive_logged()

    @kills.replace(
        _RequirementsTxtFiles._checks_the_versions_of,
        "return declaration.location.path in sources and",
        "return declaration.location.path in self.declaring_files and",
    )
    def test_a_yank_directive_in_a_source_of_a_file_missing_another_source_lacks_a_version(self):
        """Test that a yank directive is reported as lacking a version where the compiled file is not checked."""
        compiled_text = f"{_COMPILED_FROM_PYPROJECT}humanize==4.15.0\n    # via -r extra.in\n"
        self.update_a_source(pyproject("package>=1", marker="ignore[yanked]"), compiled_text)
        self.assert_redundant_directive_logged(
            Cause.NO_VERSION_TO_CHECK_FOR_A_YANK, "package", Location(PYPROJECT_TOML, 2), "ignore[yanked]"
        )

    @kills.replace(
        RequirementsCompiler.steering_policy,
        "cooldown_cause = None if self.package_cooldown_option else Cause.COOLDOWN_PER_RUN",
        "cooldown_cause = Cause.COOLDOWN_PER_RUN",
    )
    def test_a_cooldown_in_a_source_uv_manages_is_not_redundant_where_uv_recompiles_the_file(self):
        """Test that a `set[cooldown=…]` on a requirement without an exact pin steers uv's recompile of the source."""
        self.update_a_source(pyproject("package>=1", marker="set[cooldown=30]"), uv_lock=uv_lock_contents("1.0"))
        marker = parse_directives("set[cooldown=30]")
        self.assert_recognised_marker_logged("package", Location(PYPROJECT_TOML, 2), marker)
        self.assert_no_redundant_directive_logged()

    @kills.replace(
        RequirementsCompiler.steering_policy,
        "policy.level_redundancy_of(reference) if reference.current_version else None",
        "policy.level_redundancy_of(reference)",
    )
    def test_a_level_in_a_source_uv_manages_is_not_redundant_where_uv_recompiles_the_file(self):
        """Test that a level on a requirement uv locks at several versions steers uv's recompile of the source."""
        self.update_a_source(
            pyproject("package>=1", marker="set[max-update-level=minor]"), uv_lock=forked_uv_lock("1.1", "1.4")
        )
        self.assert_no_redundant_directive_logged()

    @kills.replace(
        requirements_txt_files,
        "for compiled in compiled_files if compiled.recompile_command)",
        "for compiled in compiled_files)",
        case="a header without a command",
    )
    @kills.replace(
        RequirementsCompiler.steering_policy,
        "if reference.current_version else cooldown_cause",
        "if reference.current_version else None",
        case="a cooldown where pip-compile recompiles",
    )
    @kills.force_none(
        RequirementsCompiler.steering_policy,
        "policy.hold_back_redundancy(reference) if reference.current_version else None",
        case="an exact pin in [build-system] requires",
    )
    def test_a_directive_is_redundant_in_a_source_where_it_does_not_steer_the_recompile(self):
        """Test that a directive in a pyproject.toml uv does not manage is redundant where the recompile ignores it."""
        pip_compiled = requirements_compiled_by_pip_compile("pyproject.toml", output=None)
        command_line = "#    uv pip compile pyproject.toml -o requirements.txt\n"
        build_requirement = (
            '[project]\ndependencies = []\n[build-system]\nrequires = ["package==1.0"]  # update-time: ignore[update]\n'
        )
        cases = {
            "a header without a command": (
                _COMPILED_FROM_PYPROJECT.replace(command_line, ""),
                pyproject("package>=1", marker="ignore[update]"),
                2,
                "ignore[update]",
                Cause.UNMANAGED_FILE,
            ),
            "a cooldown where pip-compile recompiles": (
                pip_compiled.replace("flask==1.0", "package==1.0"),
                pyproject("package>=1", marker="set[cooldown=30]"),
                2,
                "set[cooldown=30]",
                Cause.COOLDOWN_PER_RUN,
            ),
            "an exact pin in [build-system] requires": (
                _COMPILED_FROM_PYPROJECT,
                build_requirement,
                4,
                "ignore[update]",
                Cause.BUILD_REQUIREMENT_KEPT,
            ),
        }
        for case, (compiled_text, source, line, directive, reason) in cases.items():
            with self.subTest(case):
                self.update_a_source(source, compiled_text)
                self.assert_redundant_directive_logged(reason, "package", Location(PYPROJECT_TOML, line), directive)

    def test_a_cooldown_in_a_project_poetry_manages_is_reported_as_applied_per_run(self):
        """Test that a `set[cooldown=…]` in a project Poetry manages is redundant: Poetry takes one cooldown per run."""
        contents = pyproject("package==1.0", marker="set[cooldown=30]")
        self.files_after_update({PYPROJECT_TOML: contents, POETRY_LOCK: locked_package("package", "1.0")}, None)
        self.assertIn("poetry", [command.executable for command in executed_commands(self.mock_run)])
        self.assert_cooldown_per_run_logged()

    def test_a_cooldown_for_pdm_is_not_reported(self):
        """Test that a `set[cooldown=…]` goes unreported for PDM, which takes a cooldown per package."""
        contents = pyproject("package==1.0", marker="set[cooldown=30]")
        self.files_after_update({PYPROJECT_TOML: contents, PDM_LOCK: locked_package("package", "1.0")}, None)
        self.assertIn(("pdm", "lock"), [command[:2] for command in executed_commands(self.mock_run)])
        self.assert_no_redundant_directive_logged()

    @kills.force_false(package_cooldown_redundancy, "declaration.build_requirement", case="build requirement")
    @kills.force_true(package_cooldown_redundancy, "declaration.names_a_release", case="URL dependency")
    def test_a_cooldown_pdm_has_no_package_to_apply_to_is_reported(self):
        """Test that a `set[cooldown=…]` on a build requirement or a URL dependency is redundant for PDM."""
        cases = {
            "build requirement": ("[build-system]\nrequires", "hatchling", "==1.0", Cause.BUILD_REQUIREMENT_NOT_LOCKED),
            "URL dependency": (
                "[dependency-groups]\ndev",
                "other",
                " @ https://example.org/o.tar.gz",
                Cause.NO_PYPI_RELEASE,
            ),
        }
        for case, (array, name, specifier, cause) in cases.items():
            with self.subTest(case):
                marked = f'{array} = ["{name}{specifier}"]  # update-time: set[cooldown=30]\n'
                files = {PYPROJECT_TOML: pyproject("package==1.0") + marked, PDM_LOCK: locked_package("package", "1.0")}
                self.files_after_update(files, None)
                self.assert_redundant_directive_logged(cause, name, Location(PYPROJECT_TOML, 4), "set[cooldown=30]")

    @kills.force_false(_hold_back_redundancy, "declaration.poetry_table", case="ignore[update]")
    @kills.force_false(_bound_redundancy, "declaration.poetry_table", case="allow[update<9]")
    def test_a_directive_steering_the_update_of_a_dependency_poetrys_own_table_declares_is_reported(self):
        """Test that a directive steering the update of a dependency in Poetry's own table is redundant and ignored."""
        cases = {
            "ignore[update]": Cause.POETRY_TABLE,
            "allow[update<9]": bound_decides_nothing(Cause.POETRY_TABLE),
        }
        lock = locked_package("package", "1.0") + locked_package("pytest", "8.0")
        for directive, reason in cases.items():
            with self.subTest(directive=directive):
                table = f'[tool.poetry.group.dev.dependencies]\npytest = ">=8.0"  # update-time: {directive}\n'
                contents = pyproject("package>=1.0") + table
                self.files_after_update({PYPROJECT_TOML: contents, POETRY_LOCK: lock}, lock)
                self.assertEqual({files[PYPROJECT_TOML] for _command, files in self.locks}, {contents})
                self.assert_redundant_directive_logged(reason, "pytest", Location(PYPROJECT_TOML, 4), directive)

    @kills.delete(_unchecked_scopes, "Scope.YANKED: Cause.POETRY_TABLE, ", case="ignore[yanked]")
    @kills.delete(_unchecked_scopes, ", Scope.VULNERABLE: Cause.POETRY_TABLE", case="set[vulnerability-level=none]")
    def test_a_version_check_on_a_dependency_poetrys_own_table_declares_is_reported(self):
        """Test that a directive about the version of a dependency in Poetry's own table is redundant."""
        lock = locked_package("package", "1.0") + locked_package("pytest", "8.0")
        for directive in ("ignore[yanked]", "set[vulnerability-level=none]"):
            with self.subTest(directive=directive):
                table = f'[tool.poetry.group.dev.dependencies]\npytest = "8.0"  # update-time: {directive}\n'
                self.files_after_update({PYPROJECT_TOML: pyproject("package>=1.0") + table, POETRY_LOCK: lock}, lock)
                location = Location(PYPROJECT_TOML, 4)
                self.assert_redundant_directive_logged(Cause.POETRY_TABLE, "pytest", location, directive)

    def test_an_ignore_update_on_a_build_requirement_of_a_poetry_project_that_declares_nothing_is_reported(self):
        """Test that the `ignore[update]` is redundant because Update-time keeps the build requirement's pin."""
        requirement = 'requires = ["poetry-core==2.1.0"]  # update-time: ignore[update]'
        contents = f'[tool.poetry.dependencies]\npython = "^3.12"\n\n[build-system]\n{requirement}\n'
        self.files_after_update({PYPROJECT_TOML: contents, POETRY_LOCK: ""}, None)
        location = Location(PYPROJECT_TOML, 5)
        self.assert_redundant_directive_logged(Cause.BUILD_REQUIREMENT_KEPT, "poetry-core", location, "ignore[update]")

    def test_a_directive_steering_the_update_of_a_pdm_project_without_a_pdm_lock_is_reported(self):
        """Test that an `ignore[update]` in a file PDM does not run for, for want of a pdm.lock, is reported."""
        contents = pyproject("package==1.0", marker="ignore[update]") + PDM_TABLE
        self.assertEqual(dict(self.files_after_update({PYPROJECT_TOML: contents}, None)), {PYPROJECT_TOML: contents})
        self.assert_warnings_logged(
            (
                Logger.redundant_directive,
                {
                    "directive": "ignore[update]",
                    "dependency": "package",
                    "location": Location(PYPROJECT_TOML, 2),
                    "reason": Cause.UNMANAGED_FILE,
                },
            ),
        )
        self.assert_no_ignored_logged()

    @kills.replace(_other_manager_choice, '"uv" in managers', "len(managers) > 1")
    def test_an_ignore_update_in_a_file_whose_tables_name_two_managers_other_than_uv_is_reported(self):
        """Test that an `ignore[update]` beside a `[tool.poetry]` and a `[tool.pdm]` table is reported."""
        contents = pyproject("package==1.0", marker="ignore[update]") + POETRY_TABLE + PDM_TABLE
        self.files_after_update({PYPROJECT_TOML: contents}, None)
        self.assert_redundant_directive_logged(
            Cause.UNMANAGED_FILE, "package", Location(PYPROJECT_TOML, 2), "ignore[update]", among_others=True
        )

    @kills.replace(
        manager_choice,
        "NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)\n        return LATER_RUN_POLICY",
        "NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)\n        return MARKER_POLICY",
        case="a workspace root outside the scan",
    )
    @kills.force_false(
        manager_choice,
        "UvLock.beside(root).path.is_file()",
        case="a workspace root outside the scan",
    )
    @kills.replace(
        _other_manager_choice,
        'return LATER_RUN_POLICY if "uv" in managers',
        'return MARKER_POLICY if "uv" in managers',
        case="the lock files of two managers",
    )
    @kills.replace(
        _pdm_choice,
        "NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)\n        return LATER_RUN_POLICY",
        "NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)\n        return UNMANAGED_FILE_POLICY",
        case="a PDM workspace root outside the scan",
    )
    def test_an_ignore_update_on_a_range_where_no_manager_runs_is_not_reported(self):
        """Test that an `ignore[update]` on a range goes unreported where the run leaves the file as it is."""
        marked = pyproject("package>=1", marker="ignore[update]")
        lock = {UV_LOCK: uv_lock_contents("1.0")}
        two_managers = {PYPROJECT_TOML: marked, **lock, POETRY_LOCK: ""}
        cases = {
            "a workspace root outside the scan": (
                scan_from_the_member(),
                workspace_above_the_scan(marked) | lock,
                MEMBER,
            ),
            "a PDM workspace root outside the scan": (
                scan_from_the_member(),
                {PYPROJECT_TOML: PDM_ROOT, PDM_LOCK: locked_package("package", "1.0"), MEMBER: marked},
                MEMBER,
            ),
            "the lock files of two managers": (nullcontext(), two_managers, PYPROJECT_TOML),
        }
        for case, (scan_root, files, path) in cases.items():
            with self.subTest(case), scan_root:
                self.files_after_update(files, None, discovered=[path])
                self.assert_recognised_marker_logged("package", Location(path, 2), Marker(ignored_scopes=Scope.UPDATE))
                self.assert_no_redundant_directive_logged()

    @kills.replace(_read_workspace, "files=tuple(members)", "files=()", case="uv")
    @kills.replace(
        LockNotRead.report_markers_for_a_later_run, "dict.fromkeys(self.files, LATER_RUN_POLICY)", "{}", case="uv"
    )
    @kills.replace(_read_poetry_project, "files=(pyproject_toml,)", "files=()", case="Poetry")
    @kills.replace(_read_pdm_workspace, "files=tuple(projects)", "files=()", case="PDM")
    def test_the_markers_of_a_project_whose_lock_cannot_be_read_are_reported_as_for_a_later_run(self):
        """Test that an invalid item warns beside an unreadable lock, while an `ignore[update]` on a range does not."""
        for case, lock in {"uv": UV_LOCK, "Poetry": POETRY_LOCK, "PDM": PDM_LOCK}.items():
            with self.subTest(case):
                files = FakeFiles({PYPROJECT_TOML: pyproject("package>=1", marker="ignore[update, yankd]"), lock: ""})
                error = PermissionError(13, "Permission denied", str(lock))
                files.read_errors[lock] = error
                self.files_after_update(files, None)
                self.assert_invalid_bracket_item_logged("package", Location(PYPROJECT_TOML, 2), "yankd")
                self.assert_errors_logged((Logger.lock_not_read, {"location": Location(lock), "error": str(error)}))

    @kills.force_true(manager_choice, "UvLock.beside(root).path.is_file()")
    def test_an_ignore_update_on_a_range_in_a_member_of_a_workspace_without_a_lock_is_reported(self):
        """Test that an `ignore[update]` on a range is reported in a member of an unlocked workspace scanned alone."""
        files = workspace_above_the_scan(pyproject("package>=1", marker="ignore[update]"))
        with scan_from_the_member():
            self.files_after_update(files, None, discovered=[MEMBER])
            self.assert_redundant_directive_logged(
                Cause.MANAGER_RESOLVES_THE_VERSION, "package", Location(MEMBER, 2), "ignore[update]"
            )

    @kills.replace(warn_about_pins, "declarations_of(file)", "file.declarations()")
    def test_a_scope_on_a_dependency_the_workspace_root_sources_is_reported(self):
        """Test that a warning scope on a member's dependency that the workspace root sources is reported."""
        lock_text = uv_lock_contents("1.0", "other", project_source="member")
        member = pyproject("other>=1.0", marker="ignore[archived]")
        files = {PYPROJECT_TOML: ROOT_SOURCING_OTHER, MEMBER: member, UV_LOCK: lock_text}
        self.files_after_update(files, lock_text, discovered=[MEMBER])
        self.assert_redundant_directive_logged(Cause.NO_PYPI_RELEASE, "other", Location(MEMBER, 2), "ignore[archived]")

    @kills.force_false(
        kept_lock_policy, "declaration.marker.ignores(Scope.UPDATE) and hold_back_redundancy(declaration) is None"
    )
    def test_a_bound_beside_an_ignore_update_keeping_the_locked_version_is_reported_as_deciding_nothing(self):
        """Test that a bound beside an `ignore[update]` on a dependency without an exact pin is reported."""
        contents = pyproject("package>=0.9", marker="ignore[update] allow[update<2]")
        self.files_after_update(locked_project(contents), uv_lock_contents("1.0"))
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=0.9", "package==1.0,>=0.9"))
        self.assert_redundant_directive_logged(
            bound_decides_nothing(Cause.UPDATE_HELD_BACK), "package", Location(PYPROJECT_TOML, 2), "allow[update<2]"
        )

    @kills.delete(kept_lock_policy, " and hold_back_redundancy(declaration) is None")
    def test_a_bound_beside_an_ignore_update_without_a_locked_version_narrows_the_lock_and_goes_unreported(self):
        """Test that a bound narrows the lock where the `ignore[update]` beside it does not have a version to keep."""
        contents = pyproject("package>=0.9", marker="ignore[update] allow[update<2]")
        files = {PYPROJECT_TOML: contents, UV_LOCK: _LOCK_WITHOUT_THE_PACKAGE}
        self.files_after_update(files, _LOCK_WITHOUT_THE_PACKAGE)
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=0.9", "package<2,>=0.9"))
        self.assert_redundant_directive_logged(
            Cause.NO_LOCKED_VERSION, "package", Location(PYPROJECT_TOML, 2), "ignore[update]"
        )

    @kills.delete(LockBeforeUpdate._versions_to_anchor_at, " if locked else None")
    @kills.replace(
        kept_lock_policy,
        "if (reason := MARKER_POLICY.bound_redundancy(declaration)) or locked_as_written is None:",
        "if reason := MARKER_POLICY.bound_redundancy(declaration):",
    )
    def test_a_directive_needing_a_locked_version_is_not_judged_where_uv_fails_to_lock_the_file_as_written(self):
        """Test that a failed lock of the file as written leaves its markers unjudged by the uv.lock before the run."""
        contents = pyproject("package>=0.9", marker="ignore[update] allow[update<2]")
        self.updated_with_failing_lock(contents, _LOCK_WITHOUT_THE_PACKAGE)
        self.assert_no_redundant_directive_logged()
        self.assert_dependencies_not_updated_logged(PYPROJECT_TOML, "uv lock")

    def test_an_ignore_update_on_a_direct_url_keeps_nothing(self):
        """Test that an `ignore[update]` on a direct URL is reported, and holds nothing back."""
        contents = pyproject_per_line("other @ https://example.com/other-1.0.tar.gz", marker="ignore[update]")
        lock_text = uv_lock_contents("1.0", "other")
        self.files_after_update({PYPROJECT_TOML: contents, UV_LOCK: lock_text}, lock_text)
        self.assert_redundant_directive_logged(
            Cause.MANAGER_RESOLVES_THE_VERSION, "other", Location(PYPROJECT_TOML, 3), "ignore[update]"
        )
        self.assert_no_ignored_logged()

    @kills.delete(_hold_back_redundancy, "Cause.ENVIRONMENT_MARKER_PIN if declaration.environment_marker else ")
    def test_an_ignore_update_on_a_pin_with_an_environment_marker_is_reported_and_the_pin_left_as_it_is(self):
        """Test that an `ignore[update]` on a pin with an environment marker is reported, as the pin stays anyway."""
        contents = pyproject("package==1.0; python_version < '3.13'", marker="ignore[update]")
        self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
        location = Location(PYPROJECT_TOML, 2)
        self.assert_redundant_directive_logged(Cause.ENVIRONMENT_MARKER_PIN, "package", location, "ignore[update]")
        self.assert_logged(Logger.pin_with_environment_marker_left_as_is, dependency="package", location=location)
        self.assert_no_ignored_logged()

    def test_a_directive_takes_the_version_a_lock_of_the_file_as_written_records(self):
        """Test that an `ignore[update]` and a level take the version uv locks, though the uv.lock had none."""
        locked_specs = {"ignore[update]": "package==1.0,>=0.9", "set[max-update-level=patch]": "package==1.0.*,>=0.9"}
        for directive, locked_spec in locked_specs.items():
            with self.subTest(directive=directive):
                contents = pyproject("package>=0.9", marker=f"{directive} set[cooldown=30]")
                files = {PYPROJECT_TOML: contents, UV_LOCK: _LOCK_WITHOUT_THE_PACKAGE}
                self.files_after_update(files, uv_lock_contents("1.0"), lock_as_written=uv_lock_contents("1.0"))
                self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=0.9", locked_spec))
                self.assert_cooldown_per_run_logged()

    @kills.replace(
        current_version,
        'return versions.pop() if len(versions) == 1 else ""',
        'return versions.pop() if versions else ""',
        case="a level alone",
    )
    @kills.replace(
        _current_version_redundancy,
        "return Cause.SEVERAL_LOCKED_VERSIONS if several else",
        "return Cause.NO_LOCKED_VERSION if several else",
        case="a level alone",
    )
    @kills.delete(
        kept_lock_policy, " or _current_version_redundancy(declaration, locked_as_written)", case="a level alone"
    )
    @kills.prepend(
        MarkerPolicy._redundant_hold_back_directives,
        "(level := marker.max_update_level.directive)",
        "not bound and ",
        case="a bound beside the level",
    )
    def test_a_level_on_a_dependency_locked_at_several_versions_narrows_nothing_and_is_reported(self):
        """Test that a level leaves a dependency the lock records at two versions to uv, and is reported.

        A bound beside the level narrows the lock all the same.
        """
        forked = forked_uv_lock("1.1", "1.4")
        level = "set[max-update-level=patch]"
        for case, (directives, locked) in {
            "a level alone": (level, "package>=1.0"),
            "a bound beside the level": (f"allow[update<5] {level}", "package<5,>=1.0"),
        }.items():
            with self.subTest(case):
                contents = pyproject("package>=1.0", marker=directives)
                self.files_after_update({PYPROJECT_TOML: contents, UV_LOCK: forked}, forked, lock_as_written=forked)
                self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package>=1.0", locked))
                self.assert_redundant_directive_logged(
                    Cause.SEVERAL_LOCKED_VERSIONS, "package", Location(PYPROJECT_TOML, 2), level
                )

    @kills.replace(current_version, "if declaration.current_version:", "if False:")
    def test_a_bound_on_an_exact_pin_takes_the_pinned_version_where_the_lock_records_several(self):
        """Test that a level on an exact pin narrows from the pinned version, though the lock records two."""
        contents = pyproject("package==1.1", marker="set[max-update-level=patch] set[cooldown=30]")
        forked = forked_uv_lock("1.1", "1.4")
        self.files_after_update({PYPROJECT_TOML: contents, UV_LOCK: forked}, forked, lock_as_written=forked)
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("package==1.1", "package==1.1.*,>=1.1"))
        self.assert_cooldown_per_run_logged()
