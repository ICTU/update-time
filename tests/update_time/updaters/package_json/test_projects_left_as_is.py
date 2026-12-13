"""Unit tests for the projects the package.json updater leaves as they are, checking their dependencies alone."""

from typing import Final
from unittest.mock import Mock
lazy from pathlib import Path

from mutation_time.mutation import kills
from update_time.domain.redundancy import Cause
from update_time.io.log import (
    Logger,
    NotRunCause,
    _binary_lock_reason,
    _FieldValue,  # simplint: ignore[private-import-path] # annotates with it
    _LogMethod,  # simplint: ignore[private-import-path] # annotates with it
    _node_managers_reason,
    _old_yarn_reason,
)
from update_time.package_managers.node import marker_policy, npm, yarn
from update_time.package_managers.node.manager_choice import manager_choice
from update_time.package_managers.node.package_manager import PackageManager, _binary_lock_policy, _matches, _Workspace
from update_time.primitives.location import Location
from update_time.updaters.update_package_json import _update_package_jsons

from tests.update_time.fixtures import SCAN_ROOT, STALE_DATE
from tests.update_time.io.log_fields import not_run
lazy from tests.process_mocks import RunAnswer

from .package_json_test_cases import (
    YARN_VERSION,
    NoUpdateTestCase,
    PackageJsonFilesTestCase,
    bun_lock_at,
    yarn_call,
)

# A package.json naming pnpm as its package manager, and declaring clipboard with the range ^2.0.11, on line 4.
_PNPM_CLIPBOARD: Final[str] = (
    '{\n  "packageManager": "pnpm@9.15.0",\n  "dependencies": {\n    "clipboard": "^2.0.11"\n  }\n}\n'
)


# The tests below update a package.json in this member of a workspace, whose root sits in the directory above it.
_MEMBER: Final[Path] = SCAN_ROOT / "ws/a"


class _ProjectLeftAsItIsTestCase(PackageJsonFilesTestCase, NoUpdateTestCase):
    """Base for the tests of a package.json its package manager does not update, while its dependency is checked."""

    lock_file_name = "package-lock.json"

    def assert_left_as_it_is(
        self,
        *,
        files: dict[Path, str],
        contents: str,
        log_method: _LogMethod[...],
        **fields: _FieldValue,
    ) -> None:
        """Assert that the run leaves the member's package.json as it is, running nothing, and checks its dependency."""
        self.files.replace_all(files)
        package_json = self.write_package_json(contents, _MEMBER)
        self.mock_run.reset_mock()
        self.fail_on_any_command()
        self.serve_clipboard(STALE_DATE)
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.assert_debug_logged_after_path(package_json, log_method, **fields)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))


class ProjectWithoutALockFileTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose workspace root does not hold a lock file that Update-time reads."""

    def test_npm_not_run(self):
        """Test that npm does not update a project whose workspace root does not hold a lock, and the checks run."""
        cases = {
            "no lock file": ({}, _MEMBER),
            "a lock file beside a workspace member alone": (
                {**self.lock_file(_MEMBER), _MEMBER.parent / "package.json": '{"workspaces": ["a"]}'},
                _MEMBER.parent,
            ),
        }
        for case, (files, workspace_root) in cases.items():
            with self.subTest(case):
                self.assert_left_as_it_is(
                    files=files,
                    contents=self.clipboard_contents(),
                    log_method=Logger.manager_not_run,
                    **not_run("npm", NotRunCause.NO_LOCK_FILE, workspace_root / "package-lock.json"),
                )

    @kills.delete(
        _matches,
        "not excluded and ",
        raises="StopIteration",
        case="excluded by a negated pattern of the root's workspaces",
    )
    @kills.replace(
        _matches,
        'any(member.full_match(pattern) for pattern in patterns if not pattern.startswith("!"))',
        "bool(patterns)",
        raises="StopIteration",
        case="left out of the root's workspaces",
    )
    def test_bun_not_run(self):
        """Test that bun does not update a project whose workspace root does not hold a lock, and the checks run."""
        root = _MEMBER.parent
        cases = {
            "excluded by a negated pattern of the root's workspaces": (
                {root / "package.json": '{"workspaces": ["*", "!a"]}', root / "bun.lock": ""},
                _MEMBER,
            ),
            "left out of the root's workspaces": (
                {root / "package.json": '{"workspaces": ["b"]}', root / "bun.lock": ""},
                _MEMBER,
            ),
        }
        for case, (files, workspace_root) in cases.items():
            with self.subTest(case):
                self.assert_left_as_it_is(
                    files=files,
                    contents=self.clipboard_contents(),
                    log_method=Logger.manager_not_run,
                    **not_run("bun", NotRunCause.NO_LOCK_FILE, workspace_root / "bun.lock"),
                )

    @kills.replace(
        _binary_lock_policy,
        "_LOG.binary_lock(workspace.root_file(), binary_lock, workspace.root / workspace.manager.lock.files[0])",
        "del binary_lock",
    )
    @kills.replace(
        _Workspace.policy_for_a_project_left_as_it_is,
        "(binary_lock := self.root / manager.lock.binary)",
        "(binary_lock := path.parent / manager.lock.binary)",
    )
    @kills.uncache(_binary_lock_policy)
    def test_bun_not_run_for_a_binary_lock(self):
        """Test that bun does not update a member of a workspace locked in a binary bun.lockb, warned about once."""
        root = _MEMBER.parent
        self.files.replace_all({root / "bun.lockb": "", root / "package.json": '{"workspaces": ["a"]}'})
        package_json = self.write_package_json(self.clipboard_contents(), _MEMBER)
        self.mock_glob.return_value = [path for path in self.files if path.name == "package.json"]
        self.serve_clipboard(STALE_DATE)
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.assertEqual(len(self.records_of(Logger.manager_cannot_run)), 1)
        self.assert_logged_among_others(
            Logger.manager_cannot_run,
            location=Location(root / "package.json"),
            manager="bun",
            reason=_binary_lock_reason(root / "bun.lockb", root / "bun.lock"),
        )
        left_with_the_root = not_run("bun", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root / "package.json")
        pointers = self.records_of(Logger.manager_not_run, location=Location(package_json), **left_with_the_root)
        self.assertEqual(len(pointers), 1)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    def test_pnpm_not_run(self):
        """Test that pnpm does not update a project whose workspace root does not hold a lock, and the checks run."""
        cases = {
            "no lock file": ({}, _MEMBER),
            "a lock file beside a workspace member alone": (
                {_MEMBER.parent / "pnpm-workspace.yaml": "packages:\n  - a\n", _MEMBER / "pnpm-lock.yaml": ""},
                _MEMBER.parent,
            ),
        }
        for case, (files, workspace_root) in cases.items():
            with self.subTest(case):
                self.assert_left_as_it_is(
                    files=files,
                    contents=_PNPM_CLIPBOARD,
                    log_method=Logger.manager_not_run,
                    **not_run("pnpm", NotRunCause.NO_LOCK_FILE, workspace_root / "pnpm-lock.yaml"),
                )


class FilesOfMoreThanOneManagerTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose directory holds the files of more than one package manager."""

    @kills.force_false(
        _update_package_jsons, "choice.names_more_than_one_manager()", case="npm's shrinkwrap file and pnpm's lock"
    )
    @kills.replace(npm, "(PACKAGE_LOCK, SHRINKWRAP)", "(PACKAGE_LOCK,)", case="npm's shrinkwrap file and pnpm's lock")
    @kills.replace(
        manager_choice,
        "choice_in_directory(ancestor):\n            return choice",
        "choice_in_directory(ancestor):\n            return _ManagerChoice(name=choice.name)",
        case="pnpm's and bun's locks at the workspace root",
    )
    def test_no_manager_runs(self):
        """Test that no manager runs where the files of the package.json's project name two, which are warned about."""
        cases = {
            "npm's shrinkwrap file and pnpm's lock": (_MEMBER, ("npm-shrinkwrap.json", "pnpm-lock.yaml")),
            "pnpm's and bun's locks at the workspace root": (_MEMBER.parent, ("pnpm-lock.yaml", "bun.lock")),
        }
        for case, (directory, names) in cases.items():
            with self.subTest(case):
                self.files.replace_all(dict.fromkeys((directory / name for name in names), ""))
                package_json = self.write_package_json(self.clipboard_contents(), _MEMBER)
                self.mock_run.reset_mock()
                self.mock_run.return_value = Mock(stdout="", stderr="")
                self.serve_clipboard(STALE_DATE)
                _update_package_jsons()
                self.mock_run.assert_not_called()
                self.assert_logged_among_others(
                    Logger.manager_cannot_run,
                    location=Location(package_json),
                    manager="a package manager",
                    reason=_node_managers_reason([directory / name for name in names]),
                )
                self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    def test_a_package_json_without_dependencies_is_not_warned_about(self):
        """Test that a package.json beside two managers' locks gets the usual debug line where it declares nothing."""
        self.files.replace_all({_MEMBER / "pnpm-lock.yaml": "", _MEMBER / "bun.lockb": ""})
        package_json = self.write_package_json('{"name": "fixture"}', _MEMBER)
        _update_package_jsons()
        self.mock_run.assert_not_called()
        self.get.assert_not_called()
        self.assert_logged_among_others(
            Logger.manager_not_run,
            location=Location(package_json),
            **not_run("pnpm", NotRunCause.NO_DEPENDENCIES_TO_INSTALL),
        )
        self.assert_no_warnings_logged()

    def test_the_manager_runs_where_one_is_named(self):
        """Test that bun runs without a warning where a packageManager field or the files beside it name bun alone."""
        cases = {
            "a packageManager field beside pnpm's lock": (
                '"name": "app", "packageManager": "bun@1.4.4"',
                {_MEMBER / "pnpm-lock.yaml": "", _MEMBER / "bun.lock": bun_lock_at()},
            ),
            "bun's text and binary locks": (
                '"name": "app"',
                {_MEMBER / "bun.lock": bun_lock_at(), _MEMBER / "bun.lockb": ""},
            ),
        }
        for case, (name_field, files) in cases.items():
            with self.subTest(case):
                self.files.replace_all(files)
                self.write_package_json(self.clipboard_contents().replace('"name": "app"', name_field), _MEMBER)
                self.mock_run.reset_mock()
                self.mock_run.return_value = Mock(stdout="")
                self.serve_clipboard()
                _update_package_jsons()
                self.assert_bun_updated(directory=_MEMBER)
                self.assert_no_warnings_logged()


class WorkspaceRootOutsideTheScanTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose workspace root lies outside the scan root."""

    working_directory = _MEMBER

    def test_npm_not_run(self):
        """Test that npm does not update a project whose workspace root lies outside the scan, and the checks run."""
        self.assert_left_as_it_is(
            files={**self.lock_file(_MEMBER.parent), _MEMBER.parent / "package.json": '{"workspaces": ["a"]}'},
            contents=self.clipboard_contents(),
            log_method=Logger.manager_not_run,
            **not_run("npm", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, _MEMBER.parent / "package.json"),
        )

    @kills.delete(_Workspace.policy_for_a_project_left_as_it_is, ".policy_for_a_workspace_root_outside_the_scan")
    def test_an_ignore_update_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` in a member whose workspace root lies outside the scan is redundant."""
        workspace_root = _MEMBER.parent
        self.files.replace_all(
            {**self.lock_file(workspace_root), workspace_root / "package.json": '{"workspaces": ["a"]}'}
        )
        package_json = self.write_package_json(self.clipboard_contents("ignore[update]"), _MEMBER)
        self.fail_on_any_command()
        self.serve_clipboard()
        _update_package_jsons()
        self.assert_redundant_directive_logged(
            Cause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, "clipboard", Location(package_json, 4), "ignore[update]"
        )

    @kills.delete(PackageManager.checked_catalogs, " if is_scanned(workspace.root) else Catalogs()")
    def test_a_warning_scope_on_a_catalog_dependency_is_reported_where_the_catalog_lies_outside_the_scan(self):
        """Test that an `ignore[yanked]` on a `catalog:` dependency is reported where the scan misses its catalog."""
        workspace_root = _MEMBER.parent
        self.files.replace_all(
            {
                workspace_root / "bun.lock": "",
                workspace_root / "package.json": '{"workspaces": ["a"], "catalog": {"clipboard": "2.0.11"}}',
            }
        )
        package_json = self.write_package_json(self.clipboard_contents("ignore[yanked]", "catalog:"), _MEMBER)
        _update_package_jsons()
        location = Location(package_json, 4)
        self.assert_redundant_directive_logged(Cause.CATALOG_ENTRY_NOT_FOUND, "clipboard", location, "ignore[yanked]")

    def test_pnpm_not_run(self):
        """Test that pnpm does not update a project whose workspace root lies outside the scan, and the checks run."""
        workspace_file = _MEMBER.parent / "pnpm-workspace.yaml"
        self.assert_left_as_it_is(
            files={workspace_file: "packages:\n  - a\n", _MEMBER.parent / "pnpm-lock.yaml": ""},
            contents=_PNPM_CLIPBOARD,
            log_method=Logger.manager_not_run,
            **not_run("pnpm", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, workspace_file),
        )


class YarnVersionTest(_ProjectLeftAsItIsTestCase):
    """Unit tests for a package.json whose workspace root runs a yarn that cannot update it, or does not say which."""

    lock_file_name = "yarn.lock"

    @kills.replace(
        yarn,
        "_FIRST_YARN_WITH_A_COOLDOWN: Final[tuple[int, ...]] = (4, 10)",
        "_FIRST_YARN_WITH_A_COOLDOWN: Final[tuple[int, ...]] = (2,)",
        raises="StopIteration",
    )
    def test_yarn_not_run(self):
        """Test that a yarn before 4.10 does not update the project, which is warned about, and checks run."""
        package_json = self.run_with_yarn_version(self.clipboard_contents(), Mock(stdout="4.9.0\n"))
        self.assert_logged_among_others(
            Logger.manager_cannot_run,
            location=Location(package_json),
            manager="yarn",
            reason=_old_yarn_reason(SCAN_ROOT, "4.9.0"),
        )
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    def run_with_yarn_version(self, contents: str, version: RunAnswer | None = None) -> Path:
        """Run the update of a package.json beside a yarn.lock, where `yarn --version` gives the answer."""
        package_json = self.write_package_json(contents)
        self.mock_run.reset_mock()
        self.mock_run.side_effect = [Mock(stdout="1.22.22\n") if version is None else version]
        self.serve_clipboard(STALE_DATE)
        _update_package_jsons()
        self.assertEqual(self.mock_run.call_args_list, [yarn_call(YARN_VERSION)])
        return package_json

    @kills.replace(
        yarn._yarn_version_policy,
        'if (version := tool_version("yarn", root)) is None:\n        return MARKER_POLICY',
        'if (version := tool_version("yarn", root)) is None:\n        return None',
    )
    def test_a_yarn_the_system_cannot_run_is_reported_once(self):
        """Test that a yarn whose interpreter is missing is reported once for the root and member it would run for."""
        root_contents = self.clipboard_contents().replace('"name": "app"', '"name": "app", "workspaces": ["a"]')
        self.files.replace_all({SCAN_ROOT / "yarn.lock": ""})
        self.write_package_json(root_contents)
        self.write_package_json(self.clipboard_contents(), SCAN_ROOT / "a")
        self.mock_run.side_effect = FileNotFoundError(2, "No such file or directory", "yarn")
        self.serve_clipboard(STALE_DATE)
        _update_package_jsons()
        self.assertEqual(self.mock_run.call_args_list, [yarn_call(YARN_VERSION)])
        self.assert_error_logged(Logger.command_not_run, command=YARN_VERSION, reason="is yarn installed?")

    def test_a_workspace_is_warned_about_once_at_its_root(self):
        """Test that a workspace of a yarn without a cooldown is warned about at its root, which each member names."""
        self.files.replace_all({SCAN_ROOT / "yarn.lock": ""})
        root = self.write_package_json(self.clipboard_contents().replace('"name": "app"', '"workspaces": ["a"]'))
        member = self.write_package_json(self.clipboard_contents(), SCAN_ROOT / "a")
        self.mock_run.side_effect = [Mock(stdout="1.22.22\n")]
        self.serve_clipboard(STALE_DATE)
        _update_package_jsons()
        warning = Logger.manager_cannot_run
        at_the_root = self.records_of(
            warning, location=Location(root), manager="yarn", reason=_old_yarn_reason(SCAN_ROOT, "1.22.22")
        )
        self.assertEqual(self.records_of(warning), at_the_root)
        self.assertEqual(len(at_the_root), 1)
        self.assert_logged_among_others(
            Logger.manager_not_run,
            location=Location(member),
            **not_run("yarn", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root),
        )

    @kills.replace(
        yarn._yarn_version_policy,
        "all(number.isdigit() for number in numbers)",
        "numbers",
        raises="ValueError: invalid literal for int() with base 10: 'yarn'",
    )
    @kills.delete(
        yarn._yarn_version_policy,
        '_LOG.tool_version_unknown("yarn", root, f"it printed {version}, which is not a version")',
    )
    def test_yarn_not_run_where_it_prints_what_is_not_a_version(self):
        """Test that yarn does not run where it prints what is not a version, which is warned about."""
        package_json = self.run_with_yarn_version(self.clipboard_contents(), Mock(stdout="yarn\n"))
        self.assert_logged_among_others(
            Logger.tool_version_unknown,
            executable="yarn",
            directory=Location(SCAN_ROOT),
            reason="it printed yarn, which is not a version",
        )
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4), among_others=True)

    @kills.replace(marker_policy, "Cause.YARN_WITHOUT_A_COOLDOWN", "Cause.BINARY_LOCK")
    def test_an_ignore_update_is_reported_as_deciding_nothing(self):
        """Test that an `ignore[update]` in a project whose yarn cannot apply a cooldown is redundant."""
        location = Location(self.run_with_yarn_version(self.clipboard_contents("ignore[update]")), 4)
        self.assert_redundant_directive_logged(
            Cause.YARN_WITHOUT_A_COOLDOWN, "clipboard", location, "ignore[update]", among_others=True
        )
