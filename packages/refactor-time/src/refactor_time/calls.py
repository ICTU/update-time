"""Find the calls in Python files, and the names they pass arguments by."""

import ast
from dataclasses import dataclass
lazy from collections.abc import Iterable

lazy from .definitions import SourceFile
lazy from .language_server import Position


def calls(files: Iterable[SourceFile]) -> list[Call]:
    """Return each call in the files."""
    return [Call(node=node, file=file) for file in files for node in ast.walk(file.tree) if isinstance(node, ast.Call)]


@dataclass(frozen=True, slots=True, kw_only=True)
class Call:
    """A call, and the file that holds it."""

    node: ast.Call
    file: SourceFile

    @property
    def called_at(self) -> Position | None:
        """Return where the call writes the name it calls, if it calls one."""
        function = self.node.func
        return self.file.name_position(function) if isinstance(function, (ast.Name, ast.Attribute)) else None

    @property
    def called_name(self) -> str | None:
        """Return the name that the call calls, if any, without what comes before a dot."""
        return _name(self.node.func)

    @property
    def passed_names(self) -> set[str | None]:
        """Return the names that the call passes as an argument, such as the function that `partial` gets."""
        return {_name(value) for value in (*self.node.args, *(keyword.value for keyword in self.node.keywords))}

    def keywords(self, name: str) -> list[Position]:
        """Return the position of the keyword in the call that has the name, if any."""
        return [
            self.file.position(keyword.lineno, keyword.col_offset)
            for keyword in self.node.keywords
            if keyword.arg == name
        ]

    def holding(self, name: str) -> list[Position]:
        """Return where the call holds the name: as a keyword, also of a `dict` it passes, or as a whole string."""
        nodes = list(ast.walk(self.node))
        strings = [node for node in nodes if isinstance(node, ast.Constant) and node.value == name]
        calls = [Call(node=node, file=self.file) for node in nodes if isinstance(node, ast.Call)]
        dicts = [call for call in calls if isinstance(call.node.func, ast.Name) and call.node.func.id == "dict"]
        return [
            *(self.file.position(string.lineno, string.col_offset) for string in strings),
            *(keyword for call in (self, *dicts) for keyword in call.keywords(name)),
        ]


def _name(node: ast.expr) -> str | None:
    """Return the name that the expression is, or ends in, if any."""
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
    return None
