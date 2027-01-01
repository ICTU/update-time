"""Find where this repository's Python files define a name."""

import ast
import re
from collections import Counter
from typing import cast
lazy from collections.abc import Iterator
lazy from pathlib import Path

from .files import listed_files, text_lines
from .language_server import Position


def definitions() -> dict[str, Position]:
    """Return the position of each name the repository defines, by its qualified name."""
    found: dict[str, Position] = {}
    for file, module in module_names().items():
        defined = _defined_in(file, module)
        for name in sorted(found.keys() & defined.keys()):
            complaint = f"{found[name].path} and {file} both define {name}"
            raise UnresolvedNameError(complaint)
        found |= defined
    return found


def module_names() -> dict[Path, str]:
    """Return the import path of the module in each Python file the repository holds.

    Files that would share an import path, such as `packages/a/src/cli.py` and `packages/b/src/cli.py`, are named by
    their whole paths instead.
    """
    whole_paths = {file: _module_path(file) for file in _python_files()}
    packages = {path for file, path in whole_paths.items() if file.name == "__init__.py"}
    import_paths = {file: _import_path(path, packages) for file, path in whole_paths.items()}
    files_per_path = Counter(import_paths.values())
    return {
        file: ".".join(path if files_per_path[path] == 1 else whole_paths[file]) for file, path in import_paths.items()
    }


def _module_path(file: Path) -> tuple[str, ...]:
    """Return the path of the module that the file holds, where a package's `__init__.py` holds the package."""
    *folders, module = file.with_suffix("").parts
    return tuple(folders) if module == "__init__" else (*folders, module)


def _python_files() -> list[Path]:
    """Return every Python file the repository holds, so a definition outside the package is found too."""
    return listed_files("*.py")


def _import_path(path: tuple[str, ...], packages: set[tuple[str, ...]]) -> tuple[str, ...]:
    """Return the path after the first `src` folder, such as `pkg.mod` for the module `packages.tool.src.pkg.mod`.

    Imports name a `src` folder that is a package itself, so a module in it keeps its whole path.
    """
    if "src" not in path[:-1]:
        return path
    root = path.index("src") + 1
    return path if path[:root] in packages else path[root:]


def _defined_in(file: Path, module: str) -> dict[str, Position]:
    """Return the position of each name the file defines: where its definition writes it."""
    source = file.read_text()
    try:
        nodes = ast.parse(source).body
    except SyntaxError as error:
        complaint = f"{file}:{error.lineno} does not parse: {error.msg}"
        raise UnresolvedNameError(complaint) from error
    return {f"{module}.{name}": position for name, position in _named(nodes, "", file, text_lines(source))}


def _named(nodes: list[ast.stmt], prefix: str, path: Path, lines: list[str]) -> Iterator[tuple[str, Position]]:
    """Yield the name and the position of each definition among the nodes, qualified by the classes around it."""
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            line = node.lineno - 1
            # The keyword can hold the name itself, as `def f` does:
            definition = re.compile(rf"(?:class|def)\s+({node.name})")
            name = cast("re.Match[str]", definition.search(lines[line], node.col_offset))
            yield f"{prefix}{node.name}", Position(path=path, line=line, column=name.start(1))
        for target in _targets(node):
            if isinstance(target, ast.Name):
                yield f"{prefix}{target.id}", _position(path, lines, target.lineno, target.col_offset)
        if isinstance(node, ast.ClassDef):
            yield from _named(node.body, f"{prefix}{node.name}.", path, lines)
        if isinstance(node, ast.FunctionDef) and node.name == "__init__":
            yield from _instance_attributes(node, prefix, path, lines)


def _targets(node: ast.AST) -> list[ast.expr]:
    """Return what the node assigns to: each target of an assignment, tuples unpacked, or the name of a type alias."""
    match node:
        case ast.Assign(targets=targets):
            return [part for target in targets for part in (target.elts if isinstance(target, ast.Tuple) else [target])]
        case ast.AnnAssign(target=target) | ast.TypeAlias(name=target):
            return [target]
    return []


def _position(path: Path, lines: list[str], line_number: int, offset: int) -> Position:
    """Return the position of a place that `ast` gives, which counts lines from one and columns in bytes of UTF-8."""
    line = line_number - 1
    return Position(path=path, line=line, column=len(lines[line].encode()[:offset].decode()))


def _instance_attributes(
    init: ast.FunctionDef, prefix: str, path: Path, lines: list[str]
) -> Iterator[tuple[str, Position]]:
    """Yield the name and the position of each attribute `__init__` assigns on `self`, qualified by its class."""
    for node in ast.walk(init):
        for target in _targets(node):
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
                offset = cast("int", target.end_col_offset) - len(target.attr.encode())
                yield f"{prefix}{target.attr}", _position(path, lines, cast("int", target.end_lineno), offset)


class UnresolvedNameError(Exception):
    """A name that does not lead to one definition, or a file that does not parse, so its definitions are unknown."""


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
