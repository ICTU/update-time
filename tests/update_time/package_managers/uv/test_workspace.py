"""Unit tests for the uv workspace a project belongs to."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mutation_time.mutation import kills
from update_time.formats.toml import read
from update_time.io.log import Logger
from update_time.manifests import pyproject_config
from update_time.manifests.pyproject_config import UvWorkspace
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.package_managers.uv.workspace import (
    _ordered_workspaces,
    _path_sourced_projects,
    _path_sourced_roots,
    _workspace_table,
    by_workspace,
    workspace_root,
)
from update_time.primitives.location import Location

from tests.file_mocks import FakeFiles, mock_path
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.io.log_messages import message_of
from tests.update_time.manifests.manifest_contents import pyproject, uv_path_source


class WorkspaceRootTest(unittest.TestCase):
    """Unit tests for resolving a project's uv workspace root, with the pyproject.toml reads mocked."""

    def test_a_project_resolves_to_the_root_of_the_workspace_that_includes_it(self):
        """Test that a project resolves to the root of the workspace including it, and to itself outside one."""
        root = Path("/ws/pyproject.toml")
        workspace = UvWorkspace(members=("packages/*",), exclude=("packages/vendor",))
        for case, (project, expected) in {
            "a member": (Path("/ws/packages/lib/pyproject.toml"), root),
            "the root": (root, root),
            "a project in no workspace": (Path("/elsewhere/pyproject.toml"),) * 2,
            "an excluded member": (Path("/ws/packages/vendor/pyproject.toml"),) * 2,
            "a project outside the members globs": (Path("/ws/tools/lib/pyproject.toml"),) * 2,
        }.items():
            with (
                self.subTest(case=case),
                patch(
                    "update_time.package_managers.uv.workspace._workspace_table",
                    side_effect=lambda pyproject_toml: workspace if pyproject_toml == root else None,
                ),
            ):
                self.assertEqual(workspace_root(project), expected)


class WorkspaceTableTest(unittest.TestCase):
    """Unit tests for reading the `[tool.uv.workspace]` table, with the pyproject.toml contents mocked."""

    def test_returns_the_workspace_table(self):
        """Test that a declared `[tool.uv.workspace]` table is returned."""
        contents = '[project]\nname = "root"\n\n[tool.uv.workspace]\nmembers = ["packages/*"]\n'
        self.assertEqual(_workspace_table(mock_path(contents)), UvWorkspace(members=("packages/*",)))

    def test_no_workspace_table(self):
        """Test that a pyproject.toml without a workspace table yields None."""
        self.assertIsNone(_workspace_table(mock_path('[project]\nname = "solo"\n')))

    def test_unreadable_file(self):
        """Test that a missing/unreadable pyproject.toml (e.g. an ancestor with none) yields None, not an error."""
        self.assertIsNone(_workspace_table(Mock(read_text=Mock(side_effect=OSError))))

    @kills.replace(
        pyproject_config,
        '"workspace"), _is_table',
        '"workspace"), bool',
        "a pyproject.toml whose workspace is not a table stops the walk up the tree with a traceback",
        raises="AttributeError: 'str' object has no attribute 'get'",
        case="a workspace that is not a table",
    )
    @kills.delete(
        read,
        ", ValueError",
        "a pyproject.toml that is not valid TOML stops the walk up the tree with a traceback",
        raises="tomllib.TOMLDecodeError: Expected '=' after a key in a key/value pair (at line 1, column 6)",
        case="not valid TOML",
    )
    def test_malformed_pyproject_toml(self):
        """Test that an unrelated, malformed pyproject.toml up the tree yields None instead of crashing."""
        for case, contents in (
            ("not valid TOML", "this is not valid toml ="),
            ("a workspace that is not a table", '[tool.uv]\nworkspace = "x"\n'),
        ):
            with self.subTest(case):
                self.assertIsNone(_workspace_table(mock_path(contents)))


class ByWorkspaceTest(LoggingTestCase):
    """Unit tests for grouping the projects by uv workspace, in the order uv locks the workspaces."""

    LIB = SCAN_ROOT / "lib/pyproject.toml"
    APP = SCAN_ROOT / "app/pyproject.toml"
    MEMBER = SCAN_ROOT / "app/member/pyproject.toml"

    @kills.replace(
        _path_sourced_roots,
        "_sourcing_files(project)",
        "[project.path]",
        "the order passes over the path sources of a workspace root, which its members inherit",
        case="a member inheriting the source of its workspace root",
    )
    @kills.delete(
        _path_sourced_projects,
        "if source.dependency in declared",
        "the order counts a source that uv passes over, so it finds a cycle uv does not have",
        case="a project sourcing a dependency it does not declare",
    )
    @kills.delete(
        _ordered_workspaces,
        "_LOG.path_source_cycle(root for root in workspaces if root in cycle)",
        "a cycle of path sources has its workspaces updated together without saying why",
        case="projects sourcing each other",
    )
    def test_a_workspace_comes_after_the_workspaces_it_sources_by_path(self):
        """Test that each group comes after the groups it sources by path, and that a cycle forms one group."""
        workspace = '[tool.uv.workspace]\nmembers = ["member"]\n'
        cases = {
            "a member inheriting the source of its workspace root": (
                {self.LIB: pyproject(), self.APP: workspace + uv_path_source("lib"), self.MEMBER: pyproject("lib")},
                [self.MEMBER, self.LIB],
                [[self.LIB], [self.APP]],
                (),
            ),
            "projects sourcing each other": (
                {
                    self.LIB: pyproject("app") + uv_path_source("app"),
                    self.APP: pyproject("lib") + uv_path_source("lib"),
                },
                [self.LIB, self.APP],
                [[self.LIB, self.APP]],
                (self.LIB, self.APP),
            ),
            "a project sourcing a dependency it does not declare": (
                {self.LIB: pyproject() + uv_path_source("app"), self.APP: pyproject("lib") + uv_path_source("lib")},
                [self.APP, self.LIB],
                [[self.LIB], [self.APP]],
                (),
            ),
        }
        message = message_of(Logger.path_source_cycle)
        for case, (files, projects, groups, cycle) in cases.items():
            with self.subTest(case):
                self.assertEqual(self.groups(files, projects), groups)
                logged = self.records_of(message, workspace_roots=tuple(Location(root) for root in cycle))
                self.assertEqual(self.records_of(message), logged if cycle else [])
                self.assertEqual(len(logged), 1 if cycle else 0)

    def groups(self, files: dict[Path, str], projects: list[Path]) -> list[list[Path]]:
        """Return the workspace roots of each group `by_workspace` returns for the projects, found in that order."""
        with FakeFiles(files).patched():
            return [list(group) for group in by_workspace(PyprojectToml(path) for path in projects)]
