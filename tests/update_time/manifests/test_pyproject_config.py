"""Unit tests for the config of a pyproject.toml or of inline script metadata."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mutation_time.mutation import kills

from update_time.manifests import pyproject_config
from update_time.manifests.pyproject_config import (
    PyprojectConfig,
    _PathSource,
    _pdm_table,
    _pdm_workspace,
    _poetry_dependency_tables,
    _uv_workspace_table,
    _UvTable,
    _WorkspaceTable,
    parse,
    uv_workspace_root,
)

from tests.file_mocks import mock_path


class UvTableTest(unittest.TestCase):
    """Unit tests for the `[tool.uv]` table."""

    @kills.delete(
        _UvTable.from_mapping,
        "isinstance(source, dict) and ",
        raises="AttributeError: 'str' object has no attribute 'get'",
    )
    @kills.replace(_UvTable.from_mapping, 'isinstance(source.get("path"), str)', '"path" in source')
    def test_a_source_or_a_path_of_another_type_is_passed_over(self):
        """Test that a source path comes from a table that names its path in a string, and the rest are passed over."""
        sources = 'string = "../string"\nnumber = {path = 5}\nlisted = [{path = "../listed"}, "../string"]\n'
        config = parse(f"[tool.uv.sources]\n{sources}") or PyprojectConfig()
        self.assertEqual(config.uv.path_sources, (_PathSource(dependency="listed", path="../listed"),))


class PoetryTablesTest(unittest.TestCase):
    """Unit tests for the packages that Poetry's own dependency tables declare."""

    @kills.force_false(
        _poetry_dependency_tables,
        "not is_table(poetry)",
        case="Poetry's table",
        raises="AttributeError: 'int' object has no attribute 'get'",
    )
    @kills.force_true(
        _poetry_dependency_tables,
        "is_table(groups)",
        case="the table of the groups",
        raises="AttributeError: 'int' object has no attribute 'items'",
    )
    @kills.delete(
        _poetry_dependency_tables,
        " if is_table(group)",
        case="a group's table",
        raises="TypeError: argument of type 'int' is not a container or iterable",
    )
    @kills.delete(
        _poetry_dependency_tables,
        " if is_table(dependencies)",
        case="the dependencies table",
        raises="TypeError: 'int' object is not iterable",
    )
    def test_a_poetry_table_of_another_type_declares_no_package(self):
        """Test that a Poetry table of another type than a table is passed over, and a group's table is read."""
        group_dependencies = parse('[tool.poetry.group.dev.dependencies]\npackage = "1.0"\n') or PyprojectConfig()
        self.assertTrue(group_dependencies.declares_a_poetry_dependency)
        cases = {
            "Poetry's table": "[tool]\npoetry = 5\n",
            "the table of the groups": "[tool.poetry]\ngroup = 5\n",
            "a group's table": "[tool.poetry.group]\ndev = 5\n",
            "the dependencies table": "[tool.poetry]\ndependencies = 5\n",
        }
        for case, contents in cases.items():
            with self.subTest(case):
                config = parse(contents)
                self.assertIsNotNone(config)
                self.assertFalse((config or PyprojectConfig()).declares_a_poetry_dependency)

    @kills.replace(_poetry_dependency_tables, 'name.lower() != "python"', 'name != "python"')
    def test_the_python_version_is_not_a_package_however_the_key_is_spelled(self):
        """Test that the `python` key of a Poetry table, whatever its case, does not name a package, as for Poetry."""
        config = parse('[tool.poetry.dependencies]\nPython = "^3.12"\n') or PyprojectConfig()
        self.assertFalse(config.declares_a_poetry_dependency)


class PdmTableTest(unittest.TestCase):
    """Unit tests for PDM's `[tool.pdm]` table: the keys of its resolution table, and the workspace it roots."""

    @kills.force_true(_pdm_table, "is_table(resolution)", raises="TypeError: 'int' object is not iterable")
    def test_a_resolution_table_of_another_type_names_no_resolution_key(self):
        """Test that the keys of the resolution table are read, and a resolution of another type is passed over."""
        resolution = parse('[tool.pdm.resolution]\nexclude-newer = "7d"\n') or PyprojectConfig()
        self.assertEqual(resolution.pdm.resolution, frozenset({"exclude-newer"}))
        config = parse("[tool.pdm]\nresolution = 5\n")
        self.assertIsNotNone(config)
        self.assertEqual((config or PyprojectConfig()).pdm.resolution, frozenset())

    @kills.force_true(
        _pdm_table,
        "is_table(workspace)",
        case="the workspace table",
        raises="AttributeError: 'int' object has no attribute 'get'",
    )
    @kills.force_true(
        _pdm_workspace,
        "is_array_of_strings(members)",
        case="the members",
        raises="TypeError: 'int' object is not iterable",
    )
    def test_a_pdm_workspace_of_another_type_names_no_member(self):
        """Test that the members of the workspace table are read, and a workspace or members of another type are not."""
        workspace = parse('[tool.pdm.workspace]\nmembers = ["packages/*"]\n') or PyprojectConfig()
        self.assertEqual(workspace.pdm.workspace, _WorkspaceTable(members=("packages/*",)))
        cases = {
            "the workspace table": ("[tool.pdm]\nworkspace = 5\n", None),
            "the members": ("[tool.pdm.workspace]\nmembers = 5\n", _WorkspaceTable()),
        }
        for case, (contents, expected) in cases.items():
            with self.subTest(case):
                config = parse(contents)
                self.assertIsNotNone(config)
                self.assertEqual((config or PyprojectConfig()).pdm.workspace, expected)


class WorkspaceRootTest(unittest.TestCase):
    """Unit tests for resolving a project's uv workspace root, with the pyproject.toml reads mocked."""

    def test_a_project_resolves_to_the_root_of_the_workspace_that_includes_it(self):
        """Test that a project resolves to the root of the workspace including it, and to itself outside one."""
        root = Path("/ws/pyproject.toml")
        workspace = _WorkspaceTable(members=("packages/*",), exclude=("packages/vendor",))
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
                    "update_time.manifests.pyproject_config._uv_workspace_table",
                    side_effect=lambda pyproject_toml: workspace if pyproject_toml == root else None,
                ),
            ):
                self.assertEqual(uv_workspace_root(project), expected)


class WorkspaceTableTest(unittest.TestCase):
    """Unit tests for reading the `[tool.uv.workspace]` table, with the pyproject.toml contents mocked."""

    def test_returns_the_workspace_table(self):
        """Test that a declared `[tool.uv.workspace]` table is returned."""
        contents = '[project]\nname = "root"\n\n[tool.uv.workspace]\nmembers = ["packages/*"]\n'
        self.assertEqual(_uv_workspace_table(mock_path(contents)), _WorkspaceTable(members=("packages/*",)))

    def test_no_workspace_table(self):
        """Test that a pyproject.toml without a workspace table yields None."""
        self.assertIsNone(_uv_workspace_table(mock_path('[project]\nname = "solo"\n')))

    def test_unreadable_file(self):
        """Test that a missing/unreadable pyproject.toml (e.g. an ancestor with none) yields None, not an error."""
        self.assertIsNone(_uv_workspace_table(Mock(read_text=Mock(side_effect=OSError))))

    @kills.replace(
        pyproject_config,
        '"workspace"), is_table',
        '"workspace"), bool',
        raises="AttributeError: 'str' object has no attribute 'get'",
        case="a workspace that is not a table",
    )
    @kills.delete(
        pyproject_config.read,
        ", ValueError",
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
                self.assertIsNone(_uv_workspace_table(mock_path(contents)))
