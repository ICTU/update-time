"""Unit tests for the config of a pyproject.toml or of inline script metadata."""

import unittest

from mutation_time.mutation import kills

from update_time.manifests.pyproject_config import (
    PyprojectConfig,
    WorkspaceTable,
    _PathSource,
    _pdm_table,
    _pdm_workspace,
    _poetry_dependency_tables,
    _UvTable,
    parse,
)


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
        "_is_array_of_strings(members)",
        case="the members",
        raises="TypeError: 'int' object is not iterable",
    )
    def test_a_pdm_workspace_of_another_type_names_no_member(self):
        """Test that the members of the workspace table are read, and a workspace or members of another type are not."""
        workspace = parse('[tool.pdm.workspace]\nmembers = ["packages/*"]\n') or PyprojectConfig()
        self.assertEqual(workspace.pdm.workspace, WorkspaceTable(members=("packages/*",)))
        cases = {
            "the workspace table": ("[tool.pdm]\nworkspace = 5\n", None),
            "the members": ("[tool.pdm.workspace]\nmembers = 5\n", WorkspaceTable()),
        }
        for case, (contents, expected) in cases.items():
            with self.subTest(case):
                config = parse(contents)
                self.assertIsNotNone(config)
                self.assertEqual((config or PyprojectConfig()).pdm.workspace, expected)
