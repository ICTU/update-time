"""Unit tests for the pyproject.toml file format, with file I/O mocked."""

import unittest
from typing import Final

from mutation_time.mutation import kills

from update_time.formats.toml import (
    CommentedValue,
    _add_table,
    _expand_inline_tables,
    _last_table,
    _remove_root_key,
    set_sub_table_value,
    without_nested_value,
)
from update_time.manifests.pyproject_toml import PyprojectToml

from tests.file_mocks import mock_path

# The `[tool.uv]` table `SetToolKeyTest` writes, and a table for a file to declare after its tool tables.
_UV_TABLE: Final[str] = '[tool.uv]\nexclude-newer = "7 days"\n'
_NEXT_TABLE: Final[str] = '[dependency-groups]\ndev = ["a"]\n'


class ToolKeyTest(unittest.TestCase):
    """Unit tests for reading a `[tool.<table>]` key and its trailing comment."""

    def test_value_with_comment(self):
        """Test that both the value and its trailing comment are returned."""
        commented_value = CommentedValue("7 days", "# a note")
        contents = '[tool.uv]\nexclude-newer = "7 days" # a note\n'
        self.assertEqual(PyprojectToml(mock_path(contents)).tool_key("uv", "exclude-newer"), commented_value)

    def test_value_without_comment(self):
        """Test that a key without a trailing comment returns an empty comment string."""
        commented_value = CommentedValue("7 days", "")
        self.assertEqual(PyprojectToml(mock_path(_UV_TABLE)).tool_key("uv", "exclude-newer"), commented_value)

    def test_an_absent_key_yields_none(self):
        """Test that a key yields None where the file lacks its `[tool.<table>]` table, or the table lacks the key."""
        for case, contents in {
            "an absent table": "[tool.other]\nx = 1\n",
            "an absent key": "[tool.uv]\nmanaged = true\n",
        }.items():
            with self.subTest(case):
                self.assertIsNone(PyprojectToml(mock_path(contents)).tool_key("uv", "exclude-newer"))


class SetToolKeyTest(unittest.TestCase):
    """Unit tests for setting a `[tool.<table>]` key while preserving the rest of the file."""

    def test_creates_tool_and_table_when_absent(self):
        """Test that a `[tool.uv]` added to a file that does not have a `[tool]` section ends the file on its key."""
        self.assertEqual(self.written('[project]\nname = "x"\n'), f'[project]\nname = "x"\n\n{_UV_TABLE}')

    def written(self, contents: str, *, comment: str = "") -> str:
        """Set `[tool.uv] exclude-newer = "7 days"` on the contents and return what was written back."""
        pyproject_file = mock_path(contents)
        self.assertTrue(PyprojectToml(pyproject_file).set_tool_key("uv", "exclude-newer", "7 days", comment=comment))
        return pyproject_file.write_text.call_args.args[0]

    def test_creates_table_in_existing_tool(self):
        """Test that a `[tool.uv]` table is added alongside an existing, different tool table."""
        written = self.written("[tool.other]\nx = 1\n")
        self.assertIn("x = 1", written)
        self.assertIn('exclude-newer = "7 days"', written)

    def test_preserves_other_keys_in_the_table(self):
        """Test that other keys in an existing `[tool.uv]`, and the blank line after it, are preserved."""
        other_key = "exclude-newer-package = { msgpack = false }\n"
        written = self.written(f"[tool.uv]\n{other_key}\n{_NEXT_TABLE}")
        self.assertEqual(written, f'[tool.uv]\n{other_key}exclude-newer = "7 days"\n\n{_NEXT_TABLE}')

    @kills.delete_statement(_add_table, "table.add(tomlkit.nl())")
    def test_separates_an_inserted_table_from_a_next_table_written_without_blank_line(self):
        """Test that a blank line separates the inserted `[tool.uv]` from a next table the file wrote without one."""
        written = self.written(f"[tool.ruff]\nx = 1\n{_NEXT_TABLE}")
        self.assertEqual(written, f"[tool.ruff]\nx = 1\n\n{_UV_TABLE}\n{_NEXT_TABLE}")

    def test_keeps_one_blank_line_between_an_inserted_table_and_a_next_table_after_dotted_tool_keys(self):
        """Test that the blank line after dotted tool keys stays the one blank line before the next table."""
        written = self.written(f"tool.ruff.x = 1\n\n{_NEXT_TABLE}")
        self.assertEqual(written, f"tool.ruff.x = 1\n\n{_UV_TABLE}\n{_NEXT_TABLE}")

    @kills.replace(
        _add_table,
        'cast("tomlkit.items.Table", document.body[index][1])',
        "document[super_table]",
        raises="AttributeError: 'dict' object has no attribute 'body'",
    )
    def test_separates_a_table_inserted_between_out_of_order_tool_tables_from_the_next_table(self):
        """Test that a blank line separates a `[tool.uv]` added to the first of split tool tables from what follows."""
        written = self.written(f"[tool.ruff]\nx = 1\n\n{_NEXT_TABLE}\n[tool.black]\ny = 2\n")
        self.assertEqual(written, f"[tool.ruff]\nx = 1\n\n{_UV_TABLE}\n{_NEXT_TABLE}\n[tool.black]\ny = 2\n")

    @kills.replace(_last_table, "table = last", "return last", case="[tool.ruff.lint]")
    @kills.delete_statement(_last_table, "last = last.body[-1]", case="[[tool.foo]]")
    def test_keeps_a_comment_above_the_next_table(self):
        """Test that a comment above the table after the tool tables stays above that table."""
        for header in ("[tool.ruff.lint]", "[[tool.foo]]"):
            with self.subTest(header=header):
                written = self.written(f"{header}\nx = 1\n\n# groups\n{_NEXT_TABLE}")
                self.assertEqual(written, f"{header}\nx = 1\n\n{_UV_TABLE}\n# groups\n{_NEXT_TABLE}")

    @kills.delete_statement(_remove_root_key, "return", case="inline tool after a root key")
    @kills.delete(_expand_inline_tables, ", expanding=table", case="inline uv in inline tool")
    @kills.replace(
        _expand_inline_tables,
        "del parent[table]\n        _add_table(document, super_table, table, _table_from(child))",
        "parent[table] = _table_from(child)",
        case="inline uv under tool",
    )
    def test_turns_inline_tool_tables_into_tables(self):
        """Test that an inline `[tool]` or `[tool.uv]` becomes a table, leaving the other tools as they were."""
        uv_table = '[tool.uv]\npackage = false\nexclude-newer = "7 days"\n'
        project = '[project]\nname = "x"\n'
        for name, contents, expected in (
            (
                "inline tool after a root key",
                f"top = 1\ntool = {{ ruff = {{ x = 1 }} }}\n\n{project}",
                f"top = 1\n\n{project}\n[tool]\nruff = {{ x = 1 }}\n\n{_UV_TABLE}",
            ),
            (
                "inline uv in inline tool",
                f"tool = {{ uv = {{ package = false }} }}\n\n{project}",
                f"{project}\n{uv_table}",
            ),
            (
                "inline uv under tool",
                f"[tool]\nuv = {{ package = false }}\n\n{_NEXT_TABLE}",
                f"[tool]\n\n{uv_table}\n{_NEXT_TABLE}",
            ),
        ):
            with self.subTest(name):
                self.assertEqual(self.written(contents), expected)

    def test_leaves_a_file_whose_tool_tables_cannot_hold_a_commented_key(self):
        """Test that nothing is written to a file whose `[tool]` or `[tool.uv]` is not a table."""
        for name, contents in (("tool not a table", 'tool = "x"\n'), ("array of uv tables", "[[tool.uv]]\nx = 1\n")):
            with self.subTest(name):
                pyproject_file = mock_path(contents)
                self.assertFalse(PyprojectToml(pyproject_file).set_tool_key("uv", "exclude-newer", "7 days"))
                pyproject_file.write_text.assert_not_called()

    def test_with_comment(self):
        """Test that a trailing comment is attached when given."""
        self.assertIn('exclude-newer = "7 days" # a note', self.written('[project]\nname = "x"\n', comment="a note"))

    def test_without_comment(self):
        """Test that no trailing comment is attached when none is given."""
        written = self.written('[project]\nname = "x"\n')
        self.assertIn('exclude-newer = "7 days"\n', written)
        self.assertNotIn("#", written)


class ToolTableKeyTest(unittest.TestCase):
    """Unit tests for setting and removing a `[tool.<table>.<sub-table>]` key while preserving the rest of the file."""

    def test_setting_a_key_and_removing_it_leaves_the_file_as_it_was(self):
        """Test that the key gets a table of its own after the table's others, and that both go again."""
        sources = f"{_UV_TABLE}\n[tool.uv.sources]\na = 1\n"
        split_tool = f"[tool.ruff]\nx = 1\n\n{_NEXT_TABLE}\n{_UV_TABLE}"
        added = '[tool.uv.exclude-newer-package]\nx = "2026" # a note\n'
        for case, (before, after) in {
            "at the end of the file": (_UV_TABLE, f"{_UV_TABLE}\n{added}"),
            "above a comment leading into the next table": (
                f"{_UV_TABLE}\n# groups\n{_NEXT_TABLE}",
                f"{_UV_TABLE}\n{added}\n# groups\n{_NEXT_TABLE}",
            ),
            "after another table within it": (f"{sources}\n{_NEXT_TABLE}", f"{sources}\n{added}\n{_NEXT_TABLE}"),
            "among tool tables around another": (
                f"{split_tool}\n[other]\n\n[tool.black]\n",
                f"{split_tool}\n{added}\n[other]\n\n[tool.black]\n",
            ),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.with_key(before), after)
                self.assertEqual(self.without_key(after), before)

    def with_key(self, contents: str, key: str = "x") -> str:
        """Set the key in the contents and return what was written back."""
        pyproject_file = mock_path(contents)
        PyprojectToml(pyproject_file).set_tool_table_key("uv", "exclude-newer-package", key, "2026", comment="a note")
        return pyproject_file.write_text.call_args.args[0]

    def without_key(self, contents: str) -> str:
        """Remove the key from the contents and return what was written back."""
        pyproject_file = mock_path(contents)
        PyprojectToml(pyproject_file).remove_tool_table_key("uv", "exclude-newer-package", "x")
        return pyproject_file.write_text.call_args.args[0]

    @kills.delete(without_nested_value, "header and ")
    def test_removing_the_only_key_of_the_table_that_opens_the_file_removes_the_table(self):
        """Test that the header on the first line goes with its last key, and that the next table stays."""
        self.assertEqual(self.without_key(f'[tool.uv.exclude-newer-package]\nx = "2026"\n{_NEXT_TABLE}'), _NEXT_TABLE)

    @kills.delete_statement(set_sub_table_value, "existing.add(decoration)")
    def test_a_key_goes_after_the_others_of_its_table_and_above_what_follows(self):
        """Test that a second key comes right below the first, above a comment leading into the next table."""
        followed = f"\n# groups\n{_NEXT_TABLE}"
        table = '[tool.uv.exclude-newer-package]\nx = "2025"\n'
        self.assertEqual(self.with_key(f"{table}{followed}", "y"), f'{table}y = "2026" # a note\n{followed}')

    @kills.replace(set_sub_table_value, "parts.get(True) or parts[False]", "parts.get(False) or parts[True]")
    def test_a_key_goes_into_the_part_of_the_tool_tables_that_holds_its_table(self):
        """Test that a key joins its table where the `[tool.uv]` tables are split around another table."""
        contents = f"{_UV_TABLE}\n{_NEXT_TABLE}\n{'[tool.uv.exclude-newer-package]\nx = "2025"\n'}"
        self.assertEqual(self.with_key(contents, "y"), f'{contents}y = "2026" # a note\n')

    @kills.replace(set_sub_table_value, "dotted_tables[-1]", "dotted_tables[0]")
    def test_a_key_joins_the_dotted_keys_of_its_table(self):
        """Test that a key goes below the last dotted key of `uv` in a `[tool]` table, and that it goes again."""
        dotted_keys = "[tool]\nuv.package = false\nuv.managed = true\n"
        before = f"{dotted_keys}\n{_NEXT_TABLE}"
        after = f'{dotted_keys}uv.exclude-newer-package.x = "2026" # a note\n\n{_NEXT_TABLE}'
        self.assertEqual(self.with_key(before), after)
        self.assertEqual(self.without_key(after), before)

    @kills.force_true(set_sub_table_value, "existing is None or isinstance(existing, tomlkit.items.InlineTable)")
    def test_a_key_joins_its_own_table_beside_dotted_keys(self):
        """Test that a key goes into the `[tool.uv.exclude-newer-package]` table where dotted keys declare `uv`."""
        contents = '[tool]\nuv.package = false\n\n[tool.uv.exclude-newer-package]\nx = "2025"\n'
        self.assertEqual(self.with_key(contents, "y"), f'{contents}y = "2026" # a note\n')

    @kills.replace(
        set_sub_table_value, "existing is None or isinstance(existing, tomlkit.items.InlineTable)", "existing is None"
    )
    def test_an_inline_table_among_dotted_keys_becomes_dotted_keys(self):
        """Test that the keys of an inline table stay beside the new key, which has a comment."""
        dotted_key = "[tool]\nuv.package = false\n"
        self.assertEqual(
            self.with_key(f'{dotted_key}uv.exclude-newer-package = {{ a = "2025", b = false }}\nuv.managed = true\n'),
            f'{dotted_key}uv.exclude-newer-package.a = "2025"\nuv.exclude-newer-package.b = false\n'
            'uv.exclude-newer-package.x = "2026" # a note\nuv.managed = true\n',
        )
