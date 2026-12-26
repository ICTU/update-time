"""What only a pyproject.toml holds: `[tool]` tables and the `requires-python`."""

from dataclasses import dataclass
from typing import Final, override

from update_time.domain.reference import Reference
from update_time.formats.toml import (
    CommentedValue,
    dumps,
    line_of,
    load_document,
    nested_value,
    set_nested_value,
    set_sub_table_value,
    without_nested_value,
)
from update_time.primitives.location import Location

from .pyproject_config import parse
from .python_dependency_toml import PythonDependencyToml
from .python_version import PYTHON

# What a pyproject.toml is called in a message about one that is not well formed.
FORMAT: Final[str] = "pyproject.toml"


@dataclass(frozen=True)
class PyprojectToml(PythonDependencyToml):
    """A file that is TOML throughout, so it declares its dependencies in the file itself."""

    @override
    def toml(self, contents: str) -> str:
        """Return the contents, which are TOML."""
        return contents

    @override
    def with_toml(self, _contents: str, /, toml_text: str) -> str:
        """Return the TOML, which is the whole file."""
        return toml_text

    def tool_key(self, table: str, key: str) -> CommentedValue | None:
        """Return the value of `[tool.<table>] <key>` and the comment trailing it, or None when it isn't set."""
        return nested_value(load_document(self.text()), "tool", table, key)

    def set_tool_key(self, table: str, key: str, value: str, *, comment: str = "") -> bool:
        """Set `[tool.<table>] <key> = value` (with an optional trailing comment), write the file back, and return True.

        Return False, leaving the file as it is, when its `tool` or `tool.<table>` is not a table.
        """
        document = load_document(self.text())
        if not set_nested_value(document, "tool", table, key, value=value, comment=comment):
            return False
        self.write(dumps(document))
        return True

    def set_tool_table_key(self, table: str, sub_table: str, key: str, value: str, *, comment: str) -> None:
        """Set `[tool.<table>.<sub-table>] <key> = value`, with the comment trailing it, and write the file back."""
        document = load_document(self.text())
        set_sub_table_value(document, "tool", table, sub_table, key, value=value, comment=comment)
        self.write(dumps(document))

    def remove_tool_table_key(self, table: str, sub_table: str, key: str) -> None:
        """Remove `[tool.<table>.<sub-table>] <key>`, and a sub-table that this empties, and write the file back."""
        self.write(without_nested_value(self.text(), "tool", table, sub_table, key))

    def requires_python(self) -> Reference | None:
        """Return the `requires-python` the file declares, as a reference to Python, or None if it declares none."""
        text = self.text()
        if (config := parse(text)) is None or config.requires_python is None:
            return None
        line = line_of(text, "project", "requires-python")
        return Reference(PYTHON, config.requires_python, Location(self.path, line))
