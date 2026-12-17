"""Unit tests for the pyproject.toml updater locking workspaces and the projects they source by path."""

import tomllib
from pathlib import Path
from typing import Final
from unittest.mock import Mock, call, patch
lazy from collections.abc import Mapping

from mutation_time.mutation import kills
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

from update_time.io.log import Logger
from update_time.package_managers.lock_update import _LockUpdate, _update_together
from update_time.package_managers.uv.lock import _read_workspace
from update_time.primitives.location import Location
lazy from update_time.primitives.command import Command

from tests.file_mocks import FakeFiles
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_fields import dependencies_not_updated, published_version
from tests.update_time.manifests.manifest_contents import pyproject, uv_path_source
from tests.update_time.package_managers.uv_settings import CONFIGURED_EXCLUDE_NEWER
from tests.update_time.sources.pypi_answers import UPLOAD_TIME_WITHOUT_CHANGELOG, pypi_answer
from tests.update_time.updaters.scanning import PYPROJECT_TOML
from tests.update_time.updaters.uv_lock import NEW_VERSION, failing_uv_lock, uv_locks
lazy from tests.process_mocks import RunStub

from .pyproject_toml_test_cases import (
    MEMBER,
    UV_LOCK,
    UV_TABLE,
    UpdatedPyprojectTomlTestCase,
    root_declaring,
    uv_lock_contents,
)

# Two projects, each the root of a workspace of its own. `app` sources `lib` by path, and both pin `package` exactly.
_LIB: Final[Path] = SCAN_ROOT / "lib/pyproject.toml"
_APP: Final[Path] = SCAN_ROOT / "app/pyproject.toml"
_LIB_AND_APP: Final[frozendict[Path, str]] = frozendict(
    {
        _LIB: pyproject("package==1.0"),
        _LIB.with_name("uv.lock"): uv_lock_contents("1.0"),
        _APP: pyproject("lib", "package==1.0") + uv_path_source("lib"),
        _APP.with_name("uv.lock"): uv_lock_contents("1.0"),
    }
)


class WorkspaceTest(UpdatedPyprojectTomlTestCase):
    """Unit tests for locking each workspace once, at its root, with or without an earlier lock."""

    @kills.force_true(_read_workspace, "target.keeps_the_lock")
    def test_without_an_earlier_lock_the_pin_moves_the_cooldown_goes_to_uv_alone_and_the_uv_lock_goes(self):
        """Test that an exact pin moves to the locked version, the cooldown goes to uv alone, and the uv.lock goes."""
        contents = (
            '[project]\nname = "a"\ndependencies = ["package>=1.0"]\n[dependency-groups]\ndev = ["package==1.0"]\n'
            f"{UV_TABLE}"
        )
        with (
            patch("update_time.package_managers.uv.lock.cooldown_cutoff", Mock(return_value="cutoff")),
            patch("update_time.package_managers.uv.lock.configure_cooldown") as configure_cooldown,
        ):
            left = self.files_after_update({PYPROJECT_TOML: contents}, uv_lock_contents("1.2"))
        configure_cooldown.assert_not_called()
        self.assertEqual(left[PYPROJECT_TOML], contents.replace("package==1.0", "package==1.2"))
        self.assertNotIn(UV_LOCK, left)
        self.assert_none_logged(Logger.path, "path of the removed lock", location=Location(UV_LOCK))
        self.assertEqual(self.flag_passed_per_lock("--upgrade"), [False, True])
        self.assertEqual(self.flag_passed_per_lock("--exclude-newer"), [True, True])
        cutoffs = [command[command.index("--exclude-newer") + 1] for command in uv_locks(self.mock_run)]
        self.assertEqual(cutoffs, ["cutoff", "cutoff"])
        version = published_version("1.2", UPLOAD_TIME_WITHOUT_CHANGELOG)
        self.assert_new_version_logged("package", version, Location(PYPROJECT_TOML, 5))

    def test_without_an_earlier_lock_uv_locks_without_a_cutoff_where_uvs_settings_hold_an_exclude_newer(self):
        """Test that uv locks with the exclude-newer the project's settings hold, rather than with a cutoff."""
        self.configured_exclude_newer = CONFIGURED_EXCLUDE_NEWER
        left = self.files_after_update({PYPROJECT_TOML: pyproject("package==1.0") + UV_TABLE}, uv_lock_contents("1.1"))
        self.assertEqual(left[PYPROJECT_TOML], pyproject("package==1.1") + UV_TABLE)
        self.assertEqual(self.flag_passed_per_lock("--exclude-newer"), [False, False])
        self.assert_project_cooldown_logged(PYPROJECT_TOML, "uv exclude-newer")

    def test_the_locked_version_of_a_workspace_members_dependency_is_read_from_the_workspace_root(self):
        """Test that a member's dependency is reported with the version the root's lock moved, and that lock logged."""
        files = {
            PYPROJECT_TOML: '[tool.uv.workspace]\nmembers = ["member"]\n',
            MEMBER: pyproject("package>=1.0"),
            UV_LOCK: uv_lock_contents("1.0", project_source="member"),
        }
        self.files_after_update(files, uv_lock_contents("1.1", project_source="member"), discovered=[MEMBER])
        self.assert_new_version_logged("package", NEW_VERSION, Location(MEMBER, 2))
        self.assert_path_logged(UV_LOCK)

    def test_each_workspace_gets_the_cooldown_and_one_upgrade_at_its_root(self):
        """Test that each workspace gets the cooldown and one upgrade at its root, however many projects it holds."""
        other = SCAN_ROOT / "other/pyproject.toml"
        cases = {
            "one workspace": (
                {
                    PYPROJECT_TOML: root_declaring("package>=1.0"),
                    MEMBER: pyproject("package>=1.0"),
                    UV_LOCK: uv_lock_contents("1.0"),
                },
                [SCAN_ROOT],
            ),
            "two projects": (
                {
                    PYPROJECT_TOML: pyproject("package>=1.0"),
                    other: pyproject("package>=1.0"),
                    UV_LOCK: uv_lock_contents("1.0"),
                    other.with_name("uv.lock"): uv_lock_contents("1.0"),
                },
                [SCAN_ROOT, other.parent],
            ),
        }
        for case, (files, roots) in cases.items():
            with self.subTest(case):
                self.mock_run.reset_mock()
                discovered = [path for path in files if path.name == "pyproject.toml"]
                with patch("update_time.package_managers.uv.lock.configure_cooldown") as configure_cooldown:
                    self.files_after_update(files, uv_lock_contents("1.0"), discovered=discovered)
                self.assertEqual(configure_cooldown.call_args_list, [call(root / "pyproject.toml") for root in roots])
                upgrades = [command for command in uv_locks(self.mock_run) if "--upgrade" in command]
                directories = [command[command.index("--directory") + 1] for command in upgrades]
                self.assertEqual(directories, [str(root) for root in roots])
                logged = [self.records_of(Logger.path, location=Location(root / "uv.lock")) for root in roots]
                self.assertEqual([len(records) for records in logged], [1] * len(roots))
                self.mock_get.assert_not_called()

    def test_a_dependent_found_first_moves_the_pin_it_shares_with_its_path_dependency_along_with_it(self):
        """Test that a dependent found before a project it sources by path moves the pin they share along with it."""
        files = self.updated_lib_and_app({}, [_APP, _LIB])
        self.assertEqual(files[_LIB], pyproject("package==1.1"))
        self.assertEqual(files[_APP], pyproject("lib", "package==1.1") + uv_path_source("lib"))

    def updated_lib_and_app(
        self,
        changed: Mapping[Path, str],
        discovered: list[Path],
        *,
        unreachable_index: Path | None = None,
    ) -> FakeFiles:
        """Update `lib` and `app`, with the changed files replacing theirs, and return the files.

        The scan finds the files in the order `discovered` gives. The uv stub fails to upgrade the lock in the
        directory `unreachable_index`, and records each lock in `locks`.
        """
        files = FakeFiles({**_LIB_AND_APP, **changed})
        self.locks = []
        self.mock_run.side_effect = _uv_lock_resolving_path_sources(files, self.locks, unreachable_index)
        self.mock_get.side_effect = pypi_answer
        self.mock_glob.return_value = discovered
        with files.patched():
            self.update()
        return files

    @kills.delete_statement(_update_together, "lock_update.relax()")
    @kills.delete(_update_together, "(lock_update, lock_update.lock) for lock_update in lock_updates[:-1]")
    def test_workspaces_whose_projects_source_each_other_by_path_move_the_pin_they_share_together(self):
        """Test that projects sourcing each other by path move a shared pin together, and that each lock records it."""
        lib = pyproject("app", "package==1.0") + uv_path_source("app")
        files = self.updated_lib_and_app({_LIB: lib}, [_LIB, _APP])
        app = pyproject("lib", "package==1.1") + uv_path_source("lib")
        self.assertEqual(files[_LIB], lib.replace("package==1.0", "package==1.1"))
        self.assertEqual(files[_APP], app)
        self.assertEqual([locked for command, locked in self.locks if str(_LIB.parent) in command][-1][_APP], app)

    def test_a_cycle_of_path_sources_is_rolled_back_where_a_later_workspace_cannot_be_locked(self):
        """Test that a workspace whose cycle partner cannot be locked gets its files back and is reported."""
        changed = {_LIB: (pyproject("app", "package==1.0") + uv_path_source("app"))}
        files = self.updated_lib_and_app(changed, [_LIB, _APP], unreachable_index=_APP.parent)
        self.assertEqual(dict(files), {**_LIB_AND_APP, **changed})
        self.assert_no_new_version_logged()
        self.assert_errors_logged(
            (Logger.tool_failed, dependencies_not_updated(_APP, "uv lock")),
            (Logger.rolled_back_with_cycle, {"location": Location(_LIB), "failed": (Location(_APP),)}),
        )

    @kills.replace(
        _LockUpdate.move_pins,
        "if not self.lock_as_written_succeeded:\n            return False",
        "if not self.lock_as_written_succeeded:\n            return True",
    )
    def test_a_cycle_of_path_sources_whose_files_as_written_cannot_be_locked_stays_as_it_was(self):
        """Test that a cycle stays as it was where uv cannot lock the files of its workspaces as written."""
        changed = {
            _LIB: pyproject("app", "package==1.0") + uv_path_source("app"),
            _APP: pyproject("lib", "package==1.1") + uv_path_source("lib"),
        }
        self.assertEqual(dict(self.updated_lib_and_app(changed, [_LIB, _APP])), {**_LIB_AND_APP, **changed})
        self.assert_errors_logged(
            (Logger.tool_failed, dependencies_not_updated(_LIB, "uv lock")),
            (Logger.tool_failed, dependencies_not_updated(_APP, "uv lock")),
            (Logger.rolled_back_with_cycle, {"location": Location(_APP), "failed": (Location(_LIB),)}),
        )

    def test_a_dependent_holding_back_the_pin_its_path_dependency_moves_is_reported_as_not_updated(self):
        """Test that where a dependent's marker keeps a pin its path dependency moves, uv cannot lock the dependent."""
        app = pyproject("lib", "package==1.0", marker="ignore[update]") + uv_path_source("lib")
        files = self.updated_lib_and_app({_APP: app}, [_LIB, _APP])
        self.assertEqual(files[_LIB], pyproject("package==1.1"))
        self.assertEqual(files[_APP], app)
        self.assert_dependencies_not_updated_logged(_APP, "uv lock")


def _uv_lock_resolving_path_sources(
    files: FakeFiles, locks: list[tuple[Command, dict[Path, str]]], unreachable_index: Path | None
) -> RunStub:
    """Return a stub of uv lock that locks `package` at a version every pin on it admits, as uv does.

    A lock admits what the pins of each project the locked project declares admit as well, since these tests source
    `lib` and `app` by path.
    """
    sourced_manifests = {"lib": _LIB, "app": _APP}

    def requirements(manifest: Path) -> list[Requirement]:
        return [Requirement(spec) for spec in tomllib.loads(files[manifest])["project"]["dependencies"]]

    def stub(command: Command, *_arguments: object, **_options: object) -> Mock:
        locks.append((command, dict(files)))
        directory = Path(command[command.index("--directory") + 1])
        locked_manifest = directory / "pyproject.toml"
        names = [requirement.name for requirement in requirements(locked_manifest)]
        declared_manifests = [sourced_manifests[name] for name in names if name in sourced_manifests]
        specifier = SpecifierSet()
        for manifest in [locked_manifest, *declared_manifests]:
            for requirement in requirements(manifest):
                if requirement.name == "package":
                    specifier &= requirement.specifier
        admitted = list(specifier.filter(["1.0", "1.1"]))
        if not admitted or (directory == unreachable_index and "--upgrade" in command):
            failing_uv_lock()
        lock = directory / "uv.lock"
        locked = tomllib.loads(files[lock])["package"][1]["version"]
        files[lock] = uv_lock_contents(locked if locked in admitted and "--upgrade" not in command else admitted[-1])
        return Mock(stdout="", stderr="")

    return stub
