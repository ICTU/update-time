"""Find where this repository's Python files define a name."""

import ast
from pathlib import Path
from typing import Final, cast
lazy from collections.abc import Iterator

from .language_server import Position

# The roots holding this repository's Python, which is where one of its own names is used.
_ROOTS: Final[tuple[str, ...]] = ("src", "tests", "tools")


def definitions() -> dict[str, Position]:
    """Return the position of each name the repository defines, by its qualified name."""
    return {name: position for file in _python_files() for name, position in _defined_in(file).items()}


def _python_files() -> list[Path]:
    """Return every Python file the repository holds, so a definition outside the package is found too."""
    return [*Path(root).rglob("*.py") for root in _ROOTS]


def _defined_in(file: Path) -> dict[str, Position]:
    """Return the position of each name the file defines: where its definition writes it."""
    source, module = file.read_text(), module_name(file)
    try:
        nodes = ast.parse(source).body
    except SyntaxError as error:
        complaint = f"{file}:{error.lineno} does not parse: {error.msg}"
        raise UnresolvedNameError(complaint) from error
    return {f"{module}.{name}": position for name, position in _named(nodes, "", file, source.splitlines())}


def module_name(path: Path) -> str:
    """Return the import path of the module the file holds, such as `update_time.io.log` for its file under src.

    A package's `__init__.py` holds the package, so `src/update_time/__init__.py` is `update_time`.
    """
    parts = path.with_suffix("").parts
    parts = parts[:-1] if parts[-1] == "__init__" else parts
    return ".".join(parts[1:] if parts[0] == "src" else parts)


class UnresolvedNameError(Exception):
    """A name that does not lead to one definition, or a file that does not parse, so its definitions are unknown."""


def _named(nodes: list[ast.stmt], prefix: str, path: Path, lines: list[str]) -> Iterator[tuple[str, Position]]:
    """Yield the name and the position of each definition among the nodes, qualified by the classes around it."""
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            line = node.lineno - 1
            # The keyword can hold the name itself, as `def f` does:
            keyword = "class " if isinstance(node, ast.ClassDef) else "def "
            column = lines[line].index(f"{keyword}{node.name}", node.col_offset) + len(keyword)
            yield f"{prefix}{node.name}", Position(path=path, line=line, column=column)
        for target in _targets(node):
            if isinstance(target, ast.Name):
                yield f"{prefix}{target.id}", Position(path=path, line=target.lineno - 1, column=target.col_offset)
        if isinstance(node, ast.ClassDef):
            yield from _named(node.body, f"{prefix}{node.name}.", path, lines)
        if isinstance(node, ast.FunctionDef) and node.name == "__init__":
            yield from _instance_attributes(node, prefix, path)


def _targets(node: ast.AST) -> list[ast.expr]:
    """Return what the node assigns to: each target of an assignment, tuples unpacked, or the name of a type alias."""
    match node:
        case ast.Assign(targets=targets):
            return [part for target in targets for part in (target.elts if isinstance(target, ast.Tuple) else [target])]
        case ast.AnnAssign(target=target) | ast.TypeAlias(name=target):
            return [target]
    return []


def _instance_attributes(init: ast.FunctionDef, prefix: str, path: Path) -> Iterator[tuple[str, Position]]:
    """Yield the name and the position of each attribute `__init__` assigns on `self`, qualified by its class."""
    for node in ast.walk(init):
        for target in _targets(node):
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
                line = cast("int", target.end_lineno) - 1
                column = cast("int", target.end_col_offset) - len(target.attr)
                yield f"{prefix}{target.attr}", Position(path=path, line=line, column=column)


def qualified_name(name: str, defined: dict[str, Position]) -> str:
    """Return the qualified name of the one definition that the name, qualified or the end of one, stands for."""
    if name in defined:
        return name
    matches = [qualified for qualified in defined if qualified.endswith(f".{name}")]
    if not matches:
        complaint = f"nothing defines {name}; check the spelling"
        raise UnresolvedNameError(complaint)
    if len(matches) > 1:
        complaint = f"{name} names {', '.join(matches)}; give one of them in full"
        raise UnresolvedNameError(complaint)
    return matches[0]
