"""Read the dependencies a Python script declares in a PEP 723 inline script metadata block."""

from dataclasses import dataclass, replace
from typing import override
lazy from collections.abc import Mapping

from update_time.formats.inline_script_metadata import replace_toml_block, toml_block

from .python_dependency_toml import PythonDependencyToml
lazy from .pyproject_config import PyprojectConfig


@dataclass(frozen=True)
class InlineScript(PythonDependencyToml):
    """A Python script that declares its dependencies in a PEP 723 `# /// script` block."""

    @override
    def toml(self, contents: str) -> str:
        """Return the TOML the script's block comments out, or the contents when the block is never closed."""
        block = toml_block(contents)
        return contents if block is None else block

    @override
    def config(self, toml_table: Mapping) -> PyprojectConfig | None:
        """Return the config the script's TOML declares, without Poetry's own tables, which uv does not read there."""
        config = super().config(toml_table)
        return None if config is None else replace(config, poetry_dependency_tables=())

    @override
    def with_toml(self, contents: str, /, toml_text: str) -> str:
        """Return the script with the TOML of its block replaced, or the TOML when the block is never closed."""
        if toml_block(contents) is None:
            return toml_text
        return replace_toml_block(contents, toml_text)
