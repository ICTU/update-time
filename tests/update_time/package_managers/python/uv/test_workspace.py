"""Unit tests for the uv workspace a project belongs to."""

lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.io.log import Logger
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.package_managers.python.uv.workspace import (
    _ordered_workspaces,
    _path_sourced_projects,
    _path_sourced_roots,
    by_workspace,
)
from update_time.primitives.location import Location

from tests.file_mocks import FakeFiles
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.manifests.manifest_contents import pyproject, uv_path_source


class ByWorkspaceTest(LoggingTestCase):
    """Unit tests for grouping the projects by uv workspace, in the order uv locks the workspaces."""

    LIB = SCAN_ROOT / "lib/pyproject.toml"
    APP = SCAN_ROOT / "app/pyproject.toml"
    MEMBER = SCAN_ROOT / "app/member/pyproject.toml"

    @kills.replace(
        _path_sourced_roots,
        "_sourcing_files(project)",
        "[project.path]",
        case="a member inheriting the source of its workspace root",
    )
    @kills.delete(
        _path_sourced_projects,
        "if source.dependency in declared",
        case="a project sourcing a dependency it does not declare",
    )
    @kills.delete(
        _ordered_workspaces,
        "_LOG.path_source_cycle(root for root in workspaces if root in cycle)",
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
        path_source_cycle = Logger.path_source_cycle
        for case, (files, projects, groups, cycle) in cases.items():
            with self.subTest(case):
                self.assertEqual(self.groups(files, projects), groups)
                logged = self.records_of(path_source_cycle, workspace_roots=tuple(Location(root) for root in cycle))
                self.assertEqual(self.records_of(path_source_cycle), logged if cycle else [])
                self.assertEqual(len(logged), 1 if cycle else 0)

    def groups(self, files: dict[Path, str], projects: list[Path]) -> list[list[Path]]:
        """Return the workspace roots of each group `by_workspace` returns for the projects, found in that order."""
        with FakeFiles(files).patched():
            return [list(group) for group in by_workspace(PyprojectToml(path) for path in projects)]
