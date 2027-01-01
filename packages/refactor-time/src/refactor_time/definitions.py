"""Find where this repository's Python files define a name."""

import ast
import re
from collections import Counter
from dataclasses import dataclass
from typing import cast
lazy from collections.abc import Collection, Iterable, Iterator
lazy from pathlib import Path

from .files import listed_files, text_lines
from .language_server import Position


def definitions(files: Iterable[SourceFile]) -> dict[str, Position]:
    """Return the position of each name the files define, by its qualified name."""
    found: dict[str, Position] = {}
    for file in files:
        defined = {f"{file.module}.{name}": position for name, position in _named(file)}
        for name in sorted(found.keys() & defined.keys()):
            complaint = f"{found[name].path} and {file.path} both define {name}"
            raise UnresolvedNameError(complaint)
        found |= defined
    return found


def _named(file: SourceFile) -> Iterator[tuple[str, Position]]:
    """Yield the name and the position of each definition in the file, qualified by the classes around it."""
    for prefix, node in statements(file.tree.body):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield f"{prefix}{node.name}", file.definition_position(node)
        for target in _targets(node):
            if isinstance(target, ast.Name):
                yield f"{prefix}{target.id}", file.name_position(target)
        if isinstance(node, ast.FunctionDef) and node.name == "__init__":
            yield from _instance_attributes(node, prefix, file)


def statements(nodes: list[ast.stmt], prefix: str = "") -> Iterator[tuple[str, ast.stmt]]:
    """Yield each statement of a module or a class body, and of the classes in it, after the classes around it."""
    for node in nodes:
        yield prefix, node
        if isinstance(node, ast.ClassDef):
            yield from statements(node.body, f"{prefix}{node.name}.")


def _targets(node: ast.AST) -> list[ast.expr]:
    """Return what the node assigns to: each target of an assignment, tuples unpacked, or the name of a type alias."""
    match node:
        case ast.Assign(targets=targets):
            return [part for target in targets for part in (target.elts if isinstance(target, ast.Tuple) else [target])]
        case ast.AnnAssign(target=target) | ast.TypeAlias(name=target):
            return [target]
    return []


def _instance_attributes(init: ast.FunctionDef, prefix: str, file: SourceFile) -> Iterator[tuple[str, Position]]:
    """Yield the name and the position of each attribute `__init__` assigns on `self`, qualified by its class."""
    for node in ast.walk(init):
        for target in _targets(node):
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
                yield f"{prefix}{target.attr}", file.name_position(target)


class UnresolvedNameError(Exception):
    """A name that does not lead to one definition, or a file that does not parse, so its definitions are unknown."""


def source_files() -> list[SourceFile]:
    """Return each Python file the repository holds, parsed."""
    return [source_file(path, module) for path, module in _module_names().items()]


def source_file(path: Path, module: str) -> SourceFile:
    """Return the file at the path, parsed, as the module of that name."""
    source = path.read_text()
    try:
        return SourceFile(path=path, module=module, tree=ast.parse(source), lines=text_lines(source))
    except SyntaxError as error:
        complaint = f"{path}:{error.lineno} does not parse: {error.msg}"
        raise UnresolvedNameError(complaint) from error


@dataclass(frozen=True, slots=True, kw_only=True)
class SourceFile:
    """A Python file, parsed."""

    path: Path
    module: str
    tree: ast.Module
    lines: list[str]

    def definition_position(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> Position:
        """Return where a definition writes its name."""
        line = node.lineno - 1
        # The keyword can hold the name itself, as `def f` does:
        definition = re.compile(rf"(?:class|def)\s+({node.name})")
        name = cast("re.Match[str]", definition.search(self.lines[line], node.col_offset))
        return Position(path=self.path, line=line, column=name.start(1))

    def name_position(self, node: ast.Name | ast.Attribute) -> Position:
        """Return where a name, or the attribute at the end of an expression, is written."""
        if isinstance(node, ast.Name):  # Python can normalize the name, so its length can differ from what is written
            return self.position(node.lineno, node.col_offset)
        return self.position(cast("int", node.end_lineno), cast("int", node.end_col_offset) - len(node.attr.encode()))

    def position(self, line_number: int, offset: int) -> Position:
        """Return the position of a place that `ast` gives, which counts lines from one and columns in UTF-8 bytes."""
        line = line_number - 1
        return Position(path=self.path, line=line, column=len(self.lines[line].encode()[:offset].decode()))


def _module_names() -> dict[Path, str]:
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


def qualified_name(name: str, defined: Collection[str]) -> str:
    """Return the one qualified name that the name, given in full or by its end, stands for."""
    matches = matching_names(name, defined)
    if not matches:
        complaint = f"nothing defines {name}; check the spelling"
        raise UnresolvedNameError(complaint)
    if len(matches) > 1:
        complaint = f"{name} names {', '.join(matches)}; give one of them in full"
        raise UnresolvedNameError(complaint)
    return matches[0]


def matching_names(name: str, defined: Collection[str]) -> list[str]:
    """Return the qualified names that the name can stand for: the name itself, or else each one that ends in it."""
    return [name] if name in defined else [qualified for qualified in defined if qualified.endswith(f".{name}")]
