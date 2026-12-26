"""Unit tests for the pins the pyproject.toml updater moves, and the new versions it reports."""

from unittest.mock import ANY, Mock, patch
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.version import is_another_build
from update_time.io.log import Logger
from update_time.lock_files.uv_lock import _dependencies, _Dependency
from update_time.manifests.python_dependency_toml import PythonDependencyToml
from update_time.package_managers.python.lock_update import _locked_pin, _LockUpdate
from update_time.package_managers.python.uv.uv import _LOG
from update_time.primitives.location import Location
lazy from update_time.sources.pypi import _ReleaseMetadata  # simplint: ignore[private-import-path] # annotates with it

from tests.http_mocks import mock_response, respond_per_url
from tests.update_time.fixtures import CHANGELOG
from tests.update_time.io.log_fields import published_version
from tests.update_time.lock_files.lock_file_contents import locked_package
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.sources.pypi_answers import (
    UPLOAD_TIME_WITH_CHANGELOG,
    UPLOAD_TIME_WITHOUT_CHANGELOG,
    dated_pypi_index,
)
from tests.update_time.updaters.scanning import PYPROJECT_TOML
from tests.update_time.updaters.uv_lock import NEW_VERSION

from .pyproject_toml_test_cases import (
    MEMBER,
    ROOT_SOURCING_OTHER,
    UV_LOCK,
    UpdatedPyprojectTomlTestCase,
    forked_uv_lock,
    locked_project,
    uv_lock_contents,
)


class PinTest(UpdatedPyprojectTomlTestCase):
    """Unit tests for moving the pins of a pyproject.toml to the versions uv locks, and for reporting them."""

    def test_an_exact_pin_takes_the_version_uv_lock_records(self):
        """Test that an exact pin moves to the version uv lock records, with the cooldown left to the config."""
        self.assertEqual(self.updated_pin()[PYPROJECT_TOML], pyproject("package==1.1"))
        self.assert_path_logged(UV_LOCK)
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))
        self.assert_no_cli_cooldown()
        self.assert_no_warnings_logged()

    def assert_no_cli_cooldown(self) -> None:
        """Assert that the three uv locks run without an `--exclude-newer` flag, since the cooldown lives in config."""
        self.assertEqual(self.flag_passed_per_lock("--exclude-newer"), [False, False, False])

    @kills.append(PythonDependencyToml.text, "return read_text(self.path)", '.replace("\\r\\n", "\\n")')
    def test_an_exact_pin_moves_in_a_file_with_crlf_line_endings_that_it_keeps(self):
        """Test that an exact pin moves in a pyproject.toml with CRLF line endings, and the file keeps its endings."""
        files = locked_project(pyproject("package==1.0").replace("\n", "\r\n"))
        left = self.files_after_update(files, uv_lock_contents("1.1"))
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.1").replace("\n", "\r\n"))

    def test_uv_lock_runs_on_the_file_as_written_before_upgrading_and_again_on_the_rewritten_pins(self):
        """Test that uv locks without `--upgrade` before and after the `--upgrade` lock, on the text the file holds."""
        self.updated_pin()
        self.assertEqual(self.flag_passed_per_lock("--upgrade"), [False, True, False])
        (_, files_at_the_first_lock), *_, (_, files_at_the_last_lock) = self.locks
        self.assertEqual(files_at_the_first_lock[PYPROJECT_TOML], pyproject("package==1.0"))
        self.assertEqual(files_at_the_last_lock[PYPROJECT_TOML], pyproject("package==1.1"))

    def test_a_build_requirement_keeps_its_pin_where_a_dependency_of_the_same_name_moves(self):
        """Test that a build requirement, which uv does not lock, keeps its pin while a dependency of its name moves."""
        contents = '[project]\ndependencies = ["package==1.0"]\n[build-system]\nrequires = ["package==1.0"]\n'
        left = self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
        self.assertEqual(self.text_locked_with_upgrade(), contents.replace("==1.0", ">=1.0", 1))
        self.assertEqual(left[PYPROJECT_TOML], contents.replace("==1.0", "==1.1", 1))
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))

    @kills.replace(
        _LockUpdate._report_new_pins, "served = declarations_naming_a_release(moved_pins)", "served = list(moved_pins)"
    )
    @kills.delete_statement(
        _LockUpdate._report_new_pins,
        'log.new_version(Reference(pin.name, "", declaration.location), DependencyVersion(pin.version))',
    )
    def test_a_pin_uv_sources_from_elsewhere_than_pypi_moves_and_is_reported_without_asking_pypi(self):
        """Test that a pin the workspace root sources takes the locked version, reported without a PyPI lookup."""
        files = {
            PYPROJECT_TOML: ROOT_SOURCING_OTHER,
            MEMBER: pyproject("other==0.1"),
            UV_LOCK: uv_lock_contents("0.1", "other", project_source="member"),
        }
        left = self.files_after_update(
            files, uv_lock_contents("0.2", "other", project_source="member"), discovered=[MEMBER]
        )
        self.assertEqual(left[MEMBER], pyproject("other==0.2"))
        self.mock_get.assert_not_called()
        self.assert_new_version_logged("other", "0.2", Location(MEMBER, 2))

    @kills.delete(_LockUpdate._report_moved_versions, "if manager.locks(declaration)")
    def test_a_version_the_lock_moves_is_reported_at_the_dependency_and_not_at_a_build_requirement(self):
        """Test that a version uv lock moves is reported at the dependency, as uv does not lock a build requirement."""
        contents = '[project]\ndependencies = ["package>=1.0"]\n[build-system]\nrequires = ["package>=1.0"]\n'
        self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))

    def test_a_pin_with_an_environment_marker_is_left_as_it_is_and_reported(self):
        """Test that a pin with an environment marker keeps its version, and that Update-time reports that at info."""
        contents = pyproject("package==1.0; python_version < '3.13'")
        left = self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
        self.assertEqual(self.text_locked_with_upgrade(), contents)
        self.assertEqual(left[PYPROJECT_TOML], contents)
        self.assert_logged(
            Logger.pin_with_environment_marker_left_as_is, dependency="package", location=Location(PYPROJECT_TOML, 2)
        )

    @kills.delete(
        _LockUpdate._report_pins_with_environment_markers, "and self.before.target.manager.locks(declaration)"
    )
    def test_a_build_requirement_with_an_environment_marker_is_not_reported(self):
        """Test that a pinned build requirement with an environment marker goes without the report."""
        marked = "package==1.0; python_version < '3.13'"
        contents = f'[project]\ndependencies = ["other"]\n[build-system]\nrequires = ["{marked}"]\n'
        self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
        self.assert_path_logged(UV_LOCK)
        self.assert_none_logged(Logger.pin_with_environment_marker_left_as_is, "pin left as it is")

    def test_a_pin_with_a_local_version_moves_to_the_local_version_uv_locks(self):
        """Test that uv locks a pin with a local version as a minimum without its label, and that the pin moves."""
        files = {PYPROJECT_TOML: pyproject("package==1.0rc1+local"), UV_LOCK: uv_lock_contents("1.0rc1+local")}
        left = self.files_after_update(files, uv_lock_contents("1.1+local"))
        self.assertEqual(self.text_locked_with_upgrade(), pyproject("package>=1.0rc1"))
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.1+local"))
        self.assert_new_version_logged("package", "1.1+local", Location(PYPROJECT_TOML, 2))

    @kills.replace(_locked_pin, "lowest(same_build)", "lowest(versions)")
    def test_pins_with_two_labels_of_one_package_each_move_to_the_version_with_their_label(self):
        """Test that each pin of a package takes the version uv locks with its label, and that both are reported."""
        contents = '[project]\ndependencies = ["package=={}+cpu"]\n[dependency-groups]\ndev = ["package=={}+cu1"]\n'
        files = {PYPROJECT_TOML: contents.format("1.0", "1.0"), UV_LOCK: forked_uv_lock("1.0+cpu", "1.0+cu1")}
        left = self.files_after_update(files, forked_uv_lock("2.0+cpu", "2.0+cu1"))
        self.assertEqual(left[PYPROJECT_TOML], contents.format("2.0", "2.0"))
        self.assert_new_version_logged_among_others("package", "2.0+cpu", Location(PYPROJECT_TOML, 2))
        self.assert_new_version_logged_among_others("package", "2.0+cu1", Location(PYPROJECT_TOML, 4))

    @kills.replace(_LockUpdate._upgrade, "return staying <= held or self._upgrade(held | staying)", "return True")
    def test_uv_upgrades_again_with_a_pin_held_where_it_locks_another_build_of_it(self):
        """Test that another pin takes the version uv locks beside the pin that stays, not beside its other build."""
        lock_before, beside_another_build, beside_the_pin = (
            _lock_with_other(uv_lock_contents(package), locked_package("other", other))
            for package, other in (("1.0+local", "1.0"), ("1.1", "2.0"), ("1.0+local", "1.5"))
        )
        files = {PYPROJECT_TOML: pyproject("package==1.0+local", "other==1.0"), UV_LOCK: lock_before}
        left = self.files_after_update(files, (beside_another_build, beside_the_pin, beside_the_pin))
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.0+local", "other==1.5"))
        self.assertEqual(self.flag_passed_per_lock("--upgrade"), [False, True, True, False])
        self.assertEqual(self.locks[2][1][PYPROJECT_TOML], pyproject("package==1.0+local,>=1.0", "other>=1.0"))

    @kills.delete(is_another_build, "label is not None and ")
    def test_a_pin_without_a_label_moves_to_the_local_version_uv_locks(self):
        """Test that a pin without a label moves to the local version uv locks for it."""
        self.assertEqual(self.updated_pin(latest="1.1+local")[PYPROJECT_TOML], pyproject("package==1.1+local"))

    def test_a_name_pinned_twice_is_reported_at_each_line_pinning_it(self):
        """Test that a name pinned in two arrays has its new version logged at each line pinning it."""
        contents = '[project]\ndependencies = ["package==1.0"]\n[dependency-groups]\ndev = ["package==1.0"]\n'
        self.files_after_update(locked_project(contents), uv_lock_contents("1.1"))
        self.assert_new_version_logged_among_others("package", NEW_VERSION, Location(PYPROJECT_TOML, 2), ANY)
        self.assert_new_version_logged_among_others("package", NEW_VERSION, Location(PYPROJECT_TOML, 4), ANY)

    @kills.replace(_dependencies, 'entry.get("optional-dependencies", {})', "{}", case="an extra")
    @kills.replace(_dependencies, 'entry.get("dev-dependencies", {})', "{}", case="a dependency group")
    def test_the_locked_version_of_a_dependency_without_an_exact_pin_is_reported_where_it_moved_up(self):
        """Test that a dependency without an exact pin is reported at its line with the version uv lock moved it to."""
        spec = '"package>=1.0,<1.2"'
        cases = {
            "an extra": (
                f'[project]\nname = "a"\n[project.optional-dependencies]\ncli = [{spec}]\n',
                ("optional-dependencies", "cli"),
            ),
            "a dependency group": (
                f'[project]\nname = "a"\n[dependency-groups]\ndev = [{spec}]\n',
                ("dev-dependencies", "dev"),
            ),
        }
        for case, (contents, group) in cases.items():
            with self.subTest(case):
                files = {PYPROJECT_TOML: contents, UV_LOCK: uv_lock_contents("1.0", group=group)}
                self.assertEqual(
                    self.files_after_update(files, uv_lock_contents("1.1", group=group))[PYPROJECT_TOML], contents
                )
                self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 4))
                self.assert_no_warnings_logged()

    def test_a_dependency_the_file_spells_its_own_way_is_reported_at_its_lines_and_keeps_its_spelling(self):
        """Test that a name uv spells otherwise is reported at its exact pin and its range, and keeps its spelling."""
        version = published_version("1.2", UPLOAD_TIME_WITHOUT_CHANGELOG)
        for spelling, reported in (("Jinja2", "jinja2"), ("typing_extensions", "typing-extensions")):
            with self.subTest(spelling=spelling):
                contents = (
                    f'[project]\ndependencies = ["{spelling}==1.0"]\n[dependency-groups]\ndev = ["{spelling}>=1.0"]\n'
                )
                files = {PYPROJECT_TOML: contents, UV_LOCK: uv_lock_contents("1.0", reported)}
                left = self.files_after_update(files, uv_lock_contents("1.2", reported))
                self.assertEqual(left[PYPROJECT_TOML], contents.replace("==1.0", "==1.2"))
                self.assert_new_version_logged_among_others(reported, version, Location(PYPROJECT_TOML, 2), ANY)
                self.assert_new_version_logged_among_others(reported, version, Location(PYPROJECT_TOML, 4), ANY)
                self.assertEqual(len(self.new_version_records()), 2)

    @kills.replace(_dependencies, 'entry.get("dependency-groups", {})', "{}")
    def test_the_locked_version_of_a_dependency_group_of_a_workspace_root_without_a_project_is_reported(self):
        """Test that a group of a workspace root without `[project]`, which uv.lock lists in `[manifest]`, is read."""
        manifest = '[manifest]\nmembers = ["member"]\n\n[manifest.dependency-groups]\n'
        manifest += 'dev = [{ name = "package", specifier = ">=1.0" }]\n\n'
        member = '[[package]]\nname = "member"\nversion = "0"\nsource = { virtual = "member" }\n\n'
        lock_before, lock_after = (
            f"version = 1\n\n{manifest}{member}{locked_package('package', v)}" for v in ("1.0", "1.1")
        )
        root = '[tool.uv.workspace]\nmembers = ["member"]\n\n[dependency-groups]\ndev = ["package>=1.0"]\n'
        self.files_after_update({PYPROJECT_TOML: root, UV_LOCK: lock_before}, lock_after)
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 5))

    @kills.delete(_Dependency.versions, "[self.version] if self.version is not None else ")
    def test_a_dependency_locked_at_several_versions_is_pinned_and_reported_at_the_lowest_the_project_uses(self):
        """Test that a dependency uv locks per Python version is pinned and reported at the lowest the project uses."""
        contents = '[project]\ndependencies = ["package>=1.0"]\n[dependency-groups]\ndev = ["package==1.1"]\n'
        left = self.files_after_update(
            {PYPROJECT_TOML: contents, UV_LOCK: forked_uv_lock("1.1", "1.4")},
            forked_uv_lock("1.2", "1.5"),
        )
        self.assertEqual(left[PYPROJECT_TOML], contents.replace("==1.1", "==1.2"))
        version = published_version("1.2", UPLOAD_TIME_WITHOUT_CHANGELOG)
        self.assert_new_version_logged_among_others("package", version, Location(PYPROJECT_TOML, 2), ANY)
        self.assert_new_version_logged_among_others("package", version, Location(PYPROJECT_TOML, 4), ANY)
        self.assertEqual(len(self.new_version_records()), 2)

    def test_a_dependency_pypi_does_not_serve_is_not_reported(self):
        """Test that a dependency PyPI does not serve, such as one from a git URL, is not reported."""
        contents = pyproject("other @ git+https://github.com/org/other", "package>=1.0")
        other = '[[package]]\nname = "other"\nversion = "{}"\nsource = {{ git = "https://github.com/org/other" }}\n'
        locks = [
            _lock_with_other(uv_lock_contents(package), other.format(other_version))
            for other_version, package in (("0.1", "1.0"), ("0.2", "1.1"))
        ]
        self.files_after_update({PYPROJECT_TOML: contents, UV_LOCK: locks[0]}, locks[1])
        self.assert_new_version_logged("package", NEW_VERSION, Location(PYPROJECT_TOML, 2))

    def test_a_sibling_member_the_workspace_root_sources_is_not_reported(self):
        """Test that a member's dependency on a sibling, sourced by the workspace root, is not reported."""
        root = ROOT_SOURCING_OTHER
        other = '[[package]]\nname = "other"\nversion = "{}"\nsource = {{ editable = "other" }}\n'
        locks = [
            _lock_with_other(uv_lock_contents(package, project_source="member"), other.format(other_version))
            for other_version, package in (("0.1", "1.0"), ("0.2", "1.1"))
        ]
        files = {PYPROJECT_TOML: root, MEMBER: pyproject("other", "package>=1.0"), UV_LOCK: locks[0]}
        self.files_after_update(files, locks[1], discovered=[MEMBER])
        self.assert_new_version_logged("package", NEW_VERSION, Location(MEMBER, 2))

    def test_a_dependency_the_lock_records_no_version_for_is_passed_over(self):
        """Test that a newly locked dependency without a version, such as a dynamic sibling member, is not reported."""
        root = ROOT_SOURCING_OTHER
        lock_before = uv_lock_contents("1.0", project_source="member")
        other = '[[package]]\nname = "other"\nsource = { editable = "other" }\n'
        lock_after = _lock_with_other(uv_lock_contents("1.1", project_source="member"), other)
        files = {PYPROJECT_TOML: root, MEMBER: pyproject("other", "package>=1.0"), UV_LOCK: lock_before}
        self.files_after_update(files, lock_after, discovered=[MEMBER])
        self.assert_new_version_logged("package", NEW_VERSION, Location(MEMBER, 2))

    def test_a_version_the_lock_of_the_file_as_written_moves_is_reported_against_the_uv_lock_before_the_run(self):
        """Test that a version a stale uv.lock is moved to is reported, though the upgrade does not move it further."""
        files = locked_project(pyproject("package>=1.1"))
        self.files_after_update(files, uv_lock_contents("1.2"), lock_as_written=uv_lock_contents("1.2"))
        version = published_version("1.2", UPLOAD_TIME_WITHOUT_CHANGELOG)
        self.assert_new_version_logged("package", version, Location(PYPROJECT_TOML, 2))

    def test_a_version_uv_lock_moves_back_is_reported_as_moved_back(self):
        """Test that a version uv lock moves back for the cooldown is reported as moved back, without a changelog."""
        self.files_after_update(
            {PYPROJECT_TOML: pyproject("package>=1.0"), UV_LOCK: uv_lock_contents("1.1")}, uv_lock_contents("1.0")
        )
        self.mock_get.assert_not_called()
        self.assert_moved_back_logged("uv", "package", "1.1", "1.0", Location(PYPROJECT_TOML, 2))

    def test_a_pyproject_toml_is_logged_as_checked_before_any_other_line_about_it(self):
        """Test that the line saying the pyproject.toml is checked comes before the cooldown the run sets in it."""

        def configure_cooldown(root: Path) -> None:
            _LOG.configured_cooldown(root, root, "7 days", "uv exclude-newer")

        with patch("update_time.package_managers.python.uv.lock.configure_cooldown", side_effect=configure_cooldown):
            self.updated_pin()
        self.assert_path_logged_first(PYPROJECT_TOML)

    def test_update_with_changelog(self):
        """Test updating a pyproject.toml with changelog."""
        respond_per_url(
            self.mock_get,
            {
                "https://pypi.org/simple/package-with-changelog/": dated_pypi_index(
                    "1.1", upload_time=UPLOAD_TIME_WITH_CHANGELOG
                ),
                "https://pypi.org/pypi/package_with_changelog/1.1/json": mock_response(self.pypi_metadata()),
                "https://changelog": Mock(headers={"Content-Type": "text"}, text=CHANGELOG),
            },
        )
        left = self.updated_pin(package="package_with_changelog")
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package_with_changelog==1.1"))
        self.assert_path_logged(UV_LOCK)
        self.assert_new_version_logged(
            "package_with_changelog",
            published_version("1.1", UPLOAD_TIME_WITH_CHANGELOG),
            Location(PYPROJECT_TOML, 2),
            changes=CHANGELOG,
        )
        self.assert_no_warnings_logged()

    @staticmethod
    def pypi_metadata() -> _ReleaseMetadata:
        """Create PyPI release metadata fixture."""
        return {"info": {"description": "Package description", "project_urls": {"Changelog": "https://changelog"}}}

    @kills.replace(
        _LockUpdate._moved_pins,
        "PEP_440.order(pin.version) != PEP_440.order(declaration.current_version)",
        "pin.version != declaration.current_version",
    )
    def test_a_pin_uv_lock_keeps_leaves_the_pyproject_toml_as_it_was(self):
        """Test that a pin uv lock keeps, spelled more precisely, leaves the file as it was, and goes unlogged."""
        self.assertEqual(self.updated_pin(latest="1.0.0")[PYPROJECT_TOML], pyproject("package==1.0"))
        self.assert_no_changelog_requested()
        self.assert_path_logged(UV_LOCK)
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()


def _lock_with_other(lock: str, other: str) -> str:
    """Return the uv.lock of a project that depends on `package`, with the entry of its second dependency, `other`."""
    return f"{lock.replace('[{ name = "package" }]', '[{ name = "package" }, { name = "other" }]')}\n{other}"
