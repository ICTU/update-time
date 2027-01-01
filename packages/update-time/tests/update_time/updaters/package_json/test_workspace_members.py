"""Unit tests for the package.json updater checking a dependency linked to a member of its workspace."""

import json
from typing import Final
from unittest.mock import Mock, patch
lazy from collections.abc import Mapping
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.redundancy import Cause
from update_time.formats.yaml import parse_last
from update_time.io.filesystem import matching_paths
from update_time.io.log import FileContent
from update_time.lock_files.bun_lock import BunLock
from update_time.lock_files.node_lock import yaml_lock
from update_time.lock_files.package_lock_json import PackageLock
from update_time.lock_files.pnpm_lock_yaml import PnpmLock
from update_time.lock_files.yarn_lock import _YarnLock
from update_time.package_managers.node.package_manager import (
    ManagerLock,
    _linking_lock,
    _Workspace,
    _workspace_members,
)
from update_time.primitives.location import Location
from update_time.updaters.update_package_json import _update_package_jsons
lazy from update_time.formats.json import JSON

from tests.http_mocks import requested_urls
from tests.update_time.fixtures import SCAN_ROOT, STALE_DATE
from tests.update_time.lock_files.lock_file_contents import bun_lock_contents
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.osv_answers import assert_osv_asked_about, osv
from tests.update_time.updaters.scanning import PACKAGE_JSON

from .package_json_test_cases import (
    UNREADABLE,
    UNREADABLE_ERROR,
    NoUpdateTestCase,
    PackageJsonFilesTestCase,
    bun_runs,
    npm_unmoved,
    pnpm_unmoved,
    yarn_runs,
)


class WorkspaceMemberDependencyTest(PackageJsonFilesTestCase, NoUpdateTestCase):
    """Unit tests for a dependency on a member of its own workspace, which the package manager links."""

    lock_file_name = "package-lock.json"
    workspace_patterns: tuple[str, ...] = ("packages/*",)  # What the workspace root names its members with

    @kills.delete(_Workspace._exemption_options, " if not self._links_a_member(each, [package_json])")
    def test_a_dependency_on_a_member_is_not_checked_against_the_registry(self):
        """Test that a pin the lock links to a member is looked up neither on the registry nor on OSV."""
        listing = Mock(stdout=json.dumps({"dependencies": {"b": {"resolved": "file:../packages/b"}}}))
        mock_post = self.run_checked_by_osv(runs=npm_unmoved(listing))
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(SCAN_ROOT / "packages/b/package.json", 4))
        urls = requested_urls(self.get)
        self.assertIn("https://registry.npmjs.org/clipboard", urls)
        self.assertNotIn("https://registry.npmjs.org/a", urls)
        assert_osv_asked_about(mock_post, ("clipboard", "2.0.11"), ecosystem="npm")

    def run_checked_by_osv(
        self,
        locks: Mapping[Path, str] | None = None,
        runs: list | None = None,
        *,
        dependent: str | None = None,
        member: str = "a",
    ) -> Mock:
        """Run Update-time on the workspace, by default with `b` pinning `a` and `clipboard`, and return OSV's mock."""
        with osv() as mock_post:
            self.run_in_workspace(_A_AND_CLIPBOARD if dependent is None else dependent, locks, runs, member=member)
        return mock_post

    def run_in_workspace(
        self,
        dependent: str,
        locks: Mapping[Path, str] | None = None,
        runs: list | None = None,
        dependents: tuple[str, ...] = ("b",),
        member: str = "a",
    ) -> Path:
        """Run Update-time on a workspace with a member at 0.1.0 in `packages/a`, and dependents holding the contents.

        The root is a package at 1.0.0, and holds the locks. The manager updates the workspace from its root without
        moving a version. The registry dates the newest release of every package as stale. Return the path of the first
        dependent.
        """
        self.files.replace_all(_npm_package_lock({}) if locks is None else locks)
        self.write_package_json(json.dumps({"name": "root", "version": "1.0.0", "workspaces": self.workspace_patterns}))
        self.write_package_json(json.dumps({"name": member, "version": "0.1.0"}), SCAN_ROOT / "packages/a")
        package_json, *_others = [
            self.write_package_json(dependent, SCAN_ROOT / "packages" / folder) for folder in dependents
        ]
        self.mock_run.side_effect = npm_unmoved(Mock(stdout="{}")) if runs is None else runs
        self.serve_clipboard(STALE_DATE)
        _update_package_jsons()
        return package_json

    @kills.replace(PackageLock.links, "reversed((project, *project.parents))", "(project, *project.parents)")
    def test_a_dependency_the_lock_fetches_from_the_registry_is_checked(self):
        """Test that a dependency on a member's name is looked up where the lock nests a registry copy under `b`."""
        locks = _npm_package_lock(_REGISTRY_COPY_OF_A)
        package_json = self.run_in_workspace('{\n  "dependencies": {\n    "a": "^3.0.0"\n  }\n}\n', locks)
        self.assert_stale_dependency_logged("a", "2.0.11", Location(package_json, 3))

    @kills.replace(
        _Workspace.links,
        "(path := self.manager.lock.path(self.root)) is None",
        "(path := self.manager.lock.path(self.root)) is False",
        raises=AttributeError,
    )
    def test_a_dependency_on_a_member_of_a_workspace_without_a_lock_is_checked(self):
        """Test that a dependency on a member's name is looked up where the workspace does not hold a lock."""
        package_json = self.run_in_workspace('{\n  "dependencies": {\n    "a": "*"\n  }\n}\n', locks={})
        self.assert_stale_dependency_logged("a", "2.0.11", Location(package_json, 3))

    @staleness_disabled()
    def test_a_dependency_on_a_member_the_scan_passes_over_is_not_checked_against_the_registry(self):
        """Test that a member the walk does not find, such as one under an excluded directory, still counts as one."""
        self.leave_out_of_the_walk(SCAN_ROOT / "packages/a/package.json")
        assert_osv_asked_about(self.run_checked_by_osv(), ("clipboard", "2.0.11"), ecosystem="npm")

    def leave_out_of_the_walk(self, package_json: Path) -> None:
        """Have the walk pass over the package.json, as it passes over one under an excluded directory."""
        walk = self.mock_glob.side_effect
        self.mock_glob.side_effect = lambda pattern, **options: [
            found for found in walk(pattern, **options) if found != package_json
        ]

    @kills.replace(
        _workspace_members, "[*without_braces(pattern) for pattern in workspace_patterns]", "workspace_patterns"
    )
    @staleness_disabled()
    def test_a_dependency_on_a_member_a_brace_pattern_names_is_not_checked_against_the_registry(self):
        """Test that a folder that the braces of a workspace pattern name counts as a member."""
        self.workspace_patterns = ("packages/{a,b}",)
        assert_osv_asked_about(self.run_checked_by_osv(), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(matching_paths, "[folder] if", "[] if")
    @staleness_disabled()
    def test_a_dependency_on_a_root_that_a_pattern_names_is_not_checked_against_the_registry(self):
        """Test that the root of the workspace counts as a member where a pattern names it."""
        self.workspace_patterns = (".", "packages/*")
        locks = _npm_package_lock({"node_modules/root": {"resolved": "", "link": True}})
        mock_post = self.run_checked_by_osv(
            locks, dependent=_A_AND_CLIPBOARD.replace('"a": "0.1.0"', '"root": "1.0.0"')
        )
        assert_osv_asked_about(mock_post, ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.uncache(_linking_lock)
    @staleness_disabled()
    def test_an_unreadable_lock_is_warned_about_once_however_many_members_depend_on_a_member(self):
        """Test that the lock is read once per workspace, so a lock that cannot be read is warned about once."""
        lock = SCAN_ROOT / "package-lock.json"
        self.run_in_workspace('{"dependencies": {"a": "0.1.0"}}', {lock: UNREADABLE}, dependents=("b", "c"))
        self.assert_unreadable_file_logged(lock, FileContent.WORKSPACE_LINKS, UNREADABLE_ERROR)

    @kills.replace(PackageLock.read, "raise ValueError(packages_not_objects)", "packages = {}")
    @staleness_disabled()
    def test_an_unreadable_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a lock that cannot be read is warned about, and a pin on a member's name is looked up after all."""
        lock = SCAN_ROOT / "package-lock.json"
        mock_post = self.run_checked_by_osv({lock: '{"packages": []}'})
        error = ValueError("its packages are not objects")
        self.assert_unreadable_file_logged(lock, FileContent.WORKSPACE_LINKS, error)
        assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(ManagerLock.path, "reversed(self.files)", "self.files")
    def test_npm_reads_the_shrinkwrap_beside_a_package_lock(self):
        """Test that npm-shrinkwrap.json decides what is linked, beside a package-lock.json that fetches `a`."""
        locks = {**_npm_package_lock(_REGISTRY_COPY_OF_A), **_npm_package_lock({}, "npm-shrinkwrap.json")}
        package_json = self.run_in_workspace(_A_AND_CLIPBOARD, locks)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))

    @kills.replace(
        PnpmLock.links,
        'if (importer[section][name]["version"].string() or "").startswith("link:")',
        "if importer[section][name]",
        case="registry release",
    )
    @kills.replace(
        parse_last,
        "next(reversed(documents), Document())",
        "next(iter(documents), Document())",
        case="link after pnpm's env document",
    )
    @staleness_disabled()
    def test_pnpm_links_a_member_where_its_lock_says_so(self):
        """Test that a pin pnpm's lock links to a member is not looked up, while one it locks a release of is."""
        clipboard = ("clipboard", "2.0.11")
        # The document pnpm 12 writes ahead of the lock where the package.json names pnpm as its package manager.
        env = "---\nlockfileVersion: '9.0'\nimporters:\n  .:\n    configDependencies: {}\n---\n"
        for case, (pnpm_lock, looked_up) in {
            "link after pnpm's env document": (env + _pnpm_lock_yaml("link:../a"), [clipboard]),
            "registry release": (_pnpm_lock_yaml("0.1.0"), [("a", "0.1.0"), clipboard]),
        }.items():
            with self.subTest(case):
                assert_osv_asked_about(self.run_in_pnpm_workspace(pnpm_lock), *looked_up, ecosystem="npm")

    def run_in_pnpm_workspace(self, pnpm_lock: str) -> Mock:
        """Run Update-time on a pnpm workspace whose lock holds the contents, and return the mock OSV was asked by."""
        workspace_file = {SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - packages/*\n"}
        listing = Mock(stdout="[]")
        locks = {**workspace_file, SCAN_ROOT / "pnpm-lock.yaml": pnpm_lock}
        return self.run_checked_by_osv(locks, pnpm_unmoved(listing))

    @kills.delete(_Workspace.links, " and is_scanned(self.root)")
    @staleness_disabled()
    def test_a_dependency_on_a_member_is_checked_where_the_workspace_root_lies_outside_the_scan(self):
        """Test that the lock of a workspace root outside the scan is not read, so a pin on a member is looked up."""
        self.enterContext(patch("pathlib.Path.cwd", Mock(return_value=SCAN_ROOT / "packages")))
        self.leave_out_of_the_walk(PACKAGE_JSON)
        assert_osv_asked_about(self.run_checked_by_osv(), ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(
        BunLock.links, '.startswith(f"{dependency}@workspace:")', '.startswith(f"{dependency}@file:")', case="link"
    )
    @kills.delete(BunLock.links, "workspace:", case="registry release")
    @staleness_disabled()
    def test_bun_links_a_member_where_its_lock_says_so(self):
        """Test that a pin bun's lock links to a member is not looked up, while one it nests a release of is."""
        clipboard = ("clipboard", "2.0.11")
        member_link = {"a": "a@workspace:packages/a"}
        workspaces = {
            "": {"name": "root"},
            "packages/a": {"name": "a", "version": "0.1.0"},
            "packages/b": {"name": "b", "dependencies": {"a": "0.1.0", "clipboard": "2.0.11"}},
        }
        for case, (packages, looked_up) in {
            "link": (member_link, [clipboard]),
            "registry release": ({**member_link, "b/a": "a@0.1.0"}, [("a", "0.1.0"), clipboard]),
        }.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "bun.lock": bun_lock_contents(workspaces, packages)}
                assert_osv_asked_about(
                    self.run_checked_by_osv(locks, bun_runs(Mock(stdout=""))), *looked_up, ecosystem="npm"
                )

    @kills.delete_statement(_YarnLock.read, "raise ValueError(yarn_1)")
    @staleness_disabled()
    def test_a_yarn_1_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a yarn lock that yarn 1 wrote is warned about, and a pin on a member's name is looked up."""
        lock = SCAN_ROOT / "yarn.lock"
        yarn_1_lock = '# yarn lockfile v1\n\n\n"a@0.1.0":\n  version "0.1.0"\n'
        mock_post = self.run_checked_by_osv({lock: yarn_1_lock}, yarn_runs(Mock(stdout="")))
        error = "it is the lock of yarn 1, which Update-time does not read"
        self.assert_unreadable_file_logged(lock, FileContent.WORKSPACE_LINKS, error)
        assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(_YarnLock.links, '.startswith(f"{name}@workspace:")', '.startswith(f"{name}@file:")', case="link")
    @kills.delete(_YarnLock._resolved, ".endswith(locator_end)", case="link")
    @kills.replace(_YarnLock.links, '.startswith(f"{name}@workspace:")', '.startswith(f"{name}@")', case="release")
    @staleness_disabled()
    def test_yarn_links_a_member_where_its_lock_says_so(self):
        """Test that a pin yarn's lock links to a member is not looked up, while one it locks a release of is."""
        clipboard = ("clipboard", "2.0.11")
        for case, (key, resolution, looked_up) in {
            "link": ('"a@npm:0.1.0, a@workspace:packages/a"', "a@workspace:packages/a", [clipboard]),
            "release": ('"a@npm:0.1.0"', "a@npm:0.1.0", [("a", "0.1.0"), clipboard]),
        }.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "yarn.lock": _yarn_lock(key, resolution)}
                mock_post = self.run_checked_by_osv(locks, yarn_runs(Mock(stdout="")))
                assert_osv_asked_about(mock_post, *looked_up, ecosystem="npm")

    @kills.replace(
        yaml_lock, "(document := parse_last(text)) is None", "(document := parse_last(text)) is False", raises=TypeError
    )
    @staleness_disabled()
    def test_an_unreadable_pnpm_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a pnpm lock that does not parse is warned about, and a pin on a member's name is looked up."""
        mock_post = self.run_in_pnpm_workspace("[")
        error = "it does not hold the YAML pnpm writes"
        self.assert_unreadable_file_logged(SCAN_ROOT / "pnpm-lock.yaml", FileContent.WORKSPACE_LINKS, error)
        assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    def test_a_warning_scope_on_a_dependency_on_a_member_is_reported(self):
        """Test that a warning scope on a dependency the package manager links to a member is reported."""
        dependent = {"dependencies": {"a": "*"}, "update-time": {"dependencies": {"a": "ignore[yanked]"}}}
        package_json = self.run_in_workspace(json.dumps(dependent, indent=2))
        self.assert_redundant_directive_logged(Cause.WORKSPACE_MEMBER, "a", Location(package_json, 3), "ignore[yanked]")

    @kills.delete(_Workspace.links, " & members")
    @kills.delete(_workspace_members, " if is_workspace_member(folder.relative_to(root), workspace_patterns)")
    def test_a_warning_scope_on_a_link_to_a_folder_that_is_not_a_member_is_reported_as_not_a_registry_release(self):
        """Test that a link to a folder outside the workspace, or to one a pattern excludes, does not name a member."""
        dependent = {
            "dependencies": {"a": "*", "outside": "link:../../outside", "excluded": "link:../c"},
            "update-time": {"dependencies": {"outside": "ignore[yanked]", "excluded": "ignore[yanked]"}},
        }
        importer = (
            "  packages/b:\n    dependencies:\n"
            "      a:\n        specifier: '*'\n        version: link:../a\n"
            "      outside:\n        specifier: link:../../outside\n        version: link:../../outside\n"
            "      excluded:\n        specifier: link:../c\n        version: link:../c\n"
        )
        locks = {
            SCAN_ROOT / "pnpm-workspace.yaml": "packages:\n  - packages/*\n  - '!packages/c'\n",
            SCAN_ROOT / "packages/c/package.json": '{"name": "excluded"}',
            SCAN_ROOT / "pnpm-lock.yaml": f"lockfileVersion: '9.0'\nimporters:\n{importer}",
        }
        package_json = self.run_in_workspace(json.dumps(dependent, indent=2), locks, pnpm_unmoved(Mock(stdout="[]")))
        outside, excluded = Location(package_json, 4), Location(package_json, 5)
        self.assert_redundant_directive_logged(Cause.NO_NPM_RELEASE, "outside", outside, among_others=True)
        self.assert_redundant_directive_logged(Cause.NO_NPM_RELEASE, "excluded", excluded, among_others=True)


def _npm_package_lock(entries: dict[str, JSON], name: str = "package-lock.json") -> dict[Path, str]:
    """Return an npm lock at the workspace root, linking the member `a`, with the other entries besides."""
    member_link = {"resolved": "packages/a", "link": True}
    packages = {"": {"workspaces": ["packages/*"]}, "node_modules/a": member_link, **entries}
    return {SCAN_ROOT / name: json.dumps({"lockfileVersion": 3, "packages": packages})}


def _pnpm_lock_yaml(version_of_a: str) -> str:
    """Return a pnpm-lock.yaml locking `a` for the member `b` at the version."""
    importer = (
        f"  packages/b:\n    dependencies:\n      a:\n        specifier: 0.1.0\n        version: {version_of_a}\n"
    )
    return f"lockfileVersion: '9.0'\nimporters:\n{importer}"


def _yarn_lock(key_of_a: str, resolution_of_a: str) -> str:
    """Return a yarn.lock of modern yarn, in which `b` depends on `a`, and the entry under the key resolves `a`.

    yarn sorts the entries by key, so the entry of `a` comes before the workspace entry of `b`.
    """
    member = '"b@workspace:packages/b":\n  resolution: "b@workspace:packages/b"\n  dependencies:\n    a: "npm:0.1.0"\n'
    return f'__metadata:\n  version: 10\n\n{key_of_a}:\n  resolution: "{resolution_of_a}"\n\n{member}'


# A package.json pinning the member `a` on line 3, and the registry's `clipboard` on line 4.
_A_AND_CLIPBOARD: Final[str] = '{\n  "dependencies": {\n    "a": "0.1.0",\n    "clipboard": "2.0.11"\n  }\n}\n'


# The entry of an npm lock installing a registry release of `a` for the member `b`.
_REGISTRY_COPY_OF_A: Final[dict[str, JSON]] = {
    "packages/b/node_modules/a": {"version": "3.0.1", "resolved": "https://registry.npmjs.org/a/-/a-3.0.1.tgz"}
}
