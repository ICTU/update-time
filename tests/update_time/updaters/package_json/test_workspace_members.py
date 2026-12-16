"""Unit tests for the package.json updater checking a dependency linked to a member of its workspace."""

import json
from typing import Final
from unittest.mock import Mock, patch
lazy from collections.abc import Mapping
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.redundancy import Cause
from update_time.formats.yaml import parse_last
from update_time.io.log import FileContent, Logger
from update_time.lock_files.bun_lock import BunLock
from update_time.lock_files.locked_versions import yaml_lock
from update_time.lock_files.package_lock_json import PackageLock
from update_time.lock_files.pnpm_lock_yaml import PnpmLock
from update_time.lock_files.yarn_lock import _ClassicYarnLock, _is_classic, _YarnLock
from update_time.package_managers.node.marker_policy import CheckedFile
from update_time.package_managers.node.package_manager import ManagerLock, _linking_lock, _Workspace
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
    WORKSPACE_ROOT_WITHOUT_DEPENDENCIES,
    NoUpdateTestCase,
    PackageJsonFilesTestCase,
    npm_unmoved,
    pnpm_unmoved,
    yarn_runs,
)


class WorkspaceMemberDependencyTest(PackageJsonFilesTestCase, NoUpdateTestCase):
    """Unit tests for a dependency on a member of its own workspace, which the package manager links."""

    lock_file_name = "package-lock.json"

    def test_a_dependency_on_a_member_is_not_checked_against_the_registry(self):
        """Test that a pin the lock links to a member is looked up neither on the registry nor on OSV."""
        mock_post = self.run_checked_by_osv()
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

        The root holds the locks. The manager updates the workspace from its root without moving a version. The
        registry dates the newest release of every package as stale. Return the path of the first dependent.
        """
        self.files.replace_all(_npm_package_lock({}) if locks is None else locks)
        self.write_package_json(WORKSPACE_ROOT_WITHOUT_DEPENDENCIES)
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
        "or (path := self.manager.lock.path(self.root)) is None",
        "or (path := self.manager.lock.path(self.root)) is False",
        raises="AttributeError: 'NoneType' object has no attribute 'read_text'",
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
        self.assert_unreadable_file_logged(
            lock, FileContent.WORKSPACE_LINKS, ValueError("its packages are not objects")
        )
        assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(ManagerLock.path, "reversed(self.files)", "self.files")
    def test_npm_reads_the_shrinkwrap_beside_a_package_lock(self):
        """Test that npm-shrinkwrap.json decides what is linked, beside a package-lock.json that fetches `a`."""
        locks = {**_npm_package_lock(_REGISTRY_COPY_OF_A), **_npm_package_lock({}, "npm-shrinkwrap.json")}
        package_json = self.run_in_workspace(_A_AND_CLIPBOARD, locks)
        self.assert_stale_dependency_logged("clipboard", "2.0.11", Location(package_json, 4))

    @kills.replace(PnpmLock.links, '.startswith("link:")', '.startswith("file:")', case="link")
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
        cases = {
            "link": (_pnpm_lock_yaml("link:../a"), [clipboard]),
            "link after pnpm's env document": (env + _pnpm_lock_yaml("link:../a"), [clipboard]),
            "registry release": (_pnpm_lock_yaml("0.1.0"), [("a", "0.1.0"), clipboard]),
        }
        for case, (pnpm_lock, looked_up) in cases.items():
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
        cases = {
            "link": (member_link, [clipboard]),
            "registry release": ({**member_link, "b/a": "a@0.1.0"}, [("a", "0.1.0"), clipboard]),
        }
        workspaces = {
            "": {"name": "root"},
            "packages/a": {"name": "a", "version": "0.1.0"},
            "packages/b": {"name": "b", "dependencies": {"a": "0.1.0", "clipboard": "2.0.11"}},
        }
        for case, (packages, looked_up) in cases.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "bun.lock": bun_lock_contents(workspaces, packages)}
                assert_osv_asked_about(self.run_checked_by_osv(locks, [Mock(stdout="")]), *looked_up, ecosystem="npm")

    @kills.replace(
        _is_classic,
        "OSError",
        "FileNotFoundError",
        raises="PermissionError: [Errno 13] Permission denied: '/yarn.lock'",
        case="a yarn.lock without read permission",
    )
    @kills.delete(
        _is_classic,
        ", ValueError",
        raises="UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
        case="a yarn.lock that is not UTF-8",
    )
    @staleness_disabled()
    def test_an_unreadable_yarn_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a yarn lock that cannot be read is warned about, and a pin on a member's name is looked up."""
        lock = SCAN_ROOT / "yarn.lock"
        for case, error in {
            "a yarn.lock without read permission": PermissionError(13, "Permission denied", str(lock)),
            "a yarn.lock that is not UTF-8": UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
        }.items():
            with self.subTest(case):
                self.files.read_errors[lock] = error
                mock_post = self.run_checked_by_osv({lock: ""}, yarn_runs(Mock(stdout="")))
                self.assert_unreadable_file_logged(lock, FileContent.WORKSPACE_LINKS, error)
                assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(
        _Workspace.links,
        "WorkspaceLinks(lock.links(checked.file).names & members)",
        "lock.links(checked.file)",
        case="link",
    )
    @kills.delete(_ClassicYarnLock.read, ".strip('\"')", case="registry release")
    @staleness_disabled()
    def test_classic_yarn_links_a_member_where_its_lock_lacks_the_range(self):
        """Test that a pin missing from yarn 1's lock is linked where it names a member, and looked up otherwise."""
        clipboard = ("clipboard", "2.0.11")
        # yarn 1 quotes a key that starts with a scope, as it writes `"@acme/a@0.1.0":`.
        fetched = '"@acme/a@0.1.0":\n  version "0.1.0"\n'
        cases = {"link": ("", [clipboard]), "registry release": (fetched, [("@acme/a", "0.1.0"), clipboard])}
        dependent = '{"dependencies": {"@acme/a": "0.1.0", "clipboard": "2.0.11"}}'
        for case, (entries, looked_up) in cases.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "yarn.lock": f"# yarn lockfile v1\n\n\n{entries}"}
                runs = [Mock(stdout="1.22.22\n")]
                mock_post = self.run_checked_by_osv(locks, runs, dependent=dependent, member="@acme/a")
                assert_osv_asked_about(mock_post, *looked_up, ecosystem="npm")
                self.assert_none_logged(Logger.unreadable_file, "unreadable lock")

    @kills.replace(_YarnLock.links, '.startswith(f"{name}@workspace:")', '.startswith(f"{name}@file:")', case="link")
    @kills.delete(_YarnLock._resolved, ".endswith(locator_end)", case="link")
    @kills.replace(
        _YarnLock.links, '.startswith(f"{name}@workspace:")', '.startswith(f"{name}@")', case="registry release"
    )
    @staleness_disabled()
    def test_yarn_links_a_member_where_its_lock_says_so(self):
        """Test that a pin yarn's lock links to a member is not looked up, while one it locks a release of is."""
        clipboard = ("clipboard", "2.0.11")
        cases = {
            "link": ('"a@npm:0.1.0, a@workspace:packages/a"', "a@workspace:packages/a", [clipboard]),
            "registry release": ('"a@npm:0.1.0"', "a@npm:0.1.0", [("a", "0.1.0"), clipboard]),
        }
        for case, (key, resolution, looked_up) in cases.items():
            with self.subTest(case):
                locks = {SCAN_ROOT / "yarn.lock": _yarn_lock(key, resolution)}
                mock_post = self.run_checked_by_osv(locks, yarn_runs(Mock(stdout="")))
                assert_osv_asked_about(mock_post, *looked_up, ecosystem="npm")

    @kills.replace(
        yaml_lock,
        "(document := parse_last(read_text(path))) is None",
        "(document := parse_last(read_text(path))) is False",
        raises="TypeError: 'NoneType' object is not subscriptable",
    )
    @staleness_disabled()
    def test_an_unreadable_pnpm_lock_is_warned_about_and_a_pin_on_a_member_looked_up(self):
        """Test that a pnpm lock that does not parse is warned about, and a pin on a member's name is looked up."""
        mock_post = self.run_in_pnpm_workspace("[")
        error = "it does not hold the YAML pnpm writes"
        self.assert_unreadable_file_logged(SCAN_ROOT / "pnpm-lock.yaml", FileContent.WORKSPACE_LINKS, error)
        assert_osv_asked_about(mock_post, ("a", "0.1.0"), ("clipboard", "2.0.11"), ecosystem="npm")

    @kills.replace(CheckedFile.linked_to, "links.holds,", "lambda _declaration: False,")
    def test_a_warning_scope_on_a_dependency_on_a_member_is_reported(self):
        """Test that a warning scope on a dependency the package manager links to a member is reported."""
        dependent = {"dependencies": {"a": "*"}, "update-time": {"dependencies": {"a": "ignore[yanked]"}}}
        package_json = self.run_in_workspace(json.dumps(dependent, indent=2))
        self.assert_redundant_directive_logged(Cause.WORKSPACE_MEMBER, "a", Location(package_json, 3), "ignore[yanked]")


def _npm_package_lock(registry_copies: dict[str, JSON], name: str = "package-lock.json") -> dict[Path, str]:
    """Return an npm lock at the workspace root, linking the member `a`, with the registry copies besides."""
    member_link = {"resolved": "packages/a", "link": True}
    packages = {"": {"workspaces": ["packages/*"]}, "node_modules/a": member_link, **registry_copies}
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
