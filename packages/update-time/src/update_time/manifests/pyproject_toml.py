"""What only a pyproject.toml holds.

That is the `[tool]` tables, with Poetry's own dependencies among them, the `requires-python`, and the sources a
workspace root shares.
"""

from dataclasses import dataclass, replace
from typing import Final, override
lazy from pathlib import Path

from update_time.domain.name import normalized_python_name
from update_time.domain.reference import Reference
from update_time.formats.toml import (
    CommentedValue,
    Document,
    dumps,
    line_of,
    load_document,
    nested_value,
    set_nested_value,
    set_sub_table_value,
    without_nested_value,
)
from update_time.primitives.location import Location

from .dependency_spec import DependencySpec, poetry_specs
from .pyproject_config import PyprojectConfig, parse, read, uv_workspace_root
from .python_dependency_toml import Declaration, PythonDependencyToml
from .python_version import PYTHON

# What a pyproject.toml is called in a message about one that is not well formed.
FORMAT: Final[str] = "pyproject.toml"


def is_pyproject_toml(path: Path) -> bool:
    """Return whether the file at the path is a pyproject.toml, going by its name."""
    return path.name == "pyproject.toml"


def declarations_of(file: PythonDependencyToml) -> list[Declaration]:
    """Return the file's declarations, each uv-sourced where the file, or the root of its uv workspace, sources it."""
    inherited = frozenset().union(*(read(path).uv.sources for path in sourcing_files(file)))
    return [
        replace(declaration, sourced=True)
        if normalized_python_name(declaration.dependency) in inherited
        else declaration
        for declaration in file.declarations()
    ]


def sourcing_files(file: PythonDependencyToml) -> set[Path]:
    """Return the pyproject.toml whose `[tool.uv] sources` apply to the file: its own and its workspace root's.

    A workspace member inherits the sources of the root. `uv lock --script` locks a script on its own, so a script
    does not inherit the sources of a workspace root.
    """
    if not isinstance(file, PyprojectToml):
        return set()
    return {file.path, uv_workspace_root(file.path)}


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

    @override
    def specs(self, document: Document, config: PyprojectConfig) -> list[DependencySpec]:
        """Return the specs in the dependency arrays, and then those in Poetry's own tables."""
        return [*super().specs(document, config), *poetry_specs(document, config)]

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
