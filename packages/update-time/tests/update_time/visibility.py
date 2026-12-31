"""The visibility checks: which names the modules make public or keep private, and which other modules use them."""

import ast
import pathlib
lazy from collections.abc import Callable, Iterator

from .source_code import module_level_assignments, syntax_nodes, syntax_tree


def privates_imported_elsewhere(files: list[pathlib.Path]) -> list[str]:
    """Return the private module-level names another module imports, which makes them public in fact.

    This is the converse of the checks on public names. A leading underscore says that only its own module uses a
    name, so an import elsewhere contradicts the spelling.
    """
    reported: list[str] = []
    for path in files:
        for node in syntax_nodes(path.read_text()):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            privates = [alias.name for alias in node.names if alias.name.startswith("_")]
            if not privates or _may_import_a_private(path, imported_module_file(path, node.module, node.level), files):
                continue
            reported += [f"{path}:{name}" for name in privates]
    return sorted(reported)


def _may_import_a_private(importer: pathlib.Path, module_file: str, files: list[pathlib.Path]) -> bool:
    """Return whether the importer may import a private name from the module, leaving it private.

    Three may: a module outside this project, whose privates are not ours to rename; a test of the very module
    defining it, which reads the code it covers from the inside; and any test importing from `src` or `tools`, for
    the same reason. Between two modules of the same kind the name is public in fact, whatever its spelling.
    """
    defining = [path for path in files if path.as_posix().endswith(module_file)]
    if not defining:
        return True
    if importer.name == f"test_{pathlib.PurePath(module_file).name}":
        return True
    return "tests" in importer.parts and any({"src", "tools"} & set(path.parts) for path in defining)


def imported_module_file(importer: pathlib.Path, module: str, level: int) -> str:
    """Return the path the imported module's file ends in, a relative import resolved from the importer's package."""
    module_file = f"{module.replace('.', '/')}.py"
    return (importer.parents[level - 1] / module_file).as_posix() if level else module_file


def python_files() -> list[pathlib.Path]:
    """Return the Python files the visibility check reads names and references from."""
    roots = ("src", "tests", "tools", "docs")
    return sorted(path for root in roots for path in pathlib.Path(root).rglob("*.py"))


def private_classes_named_like_public_ones(files: list[pathlib.Path]) -> list[str]:
    """Return the private classes whose name, without its underscore, is the name of a public class.

    The two names then stand for two concepts, and a reader takes the one for the other.
    """
    classes = [
        (path, node.name) for path in files for node in syntax_nodes(path.read_text()) if isinstance(node, ast.ClassDef)
    ]
    public_classes = {name for _path, name in classes if not name.startswith("_")}
    return sorted(f"{path}:{name}" for path, name in classes if name.startswith("_") and name[1:] in public_classes)


def module_local_constants(files: list[pathlib.Path]) -> list[str]:
    """Return the public module-level constants that no module other than the one assigning them refers to."""
    return _module_local_names(files, _public_constants)


def _module_local_names(
    files: list[pathlib.Path],
    public_names: Callable[[dict[pathlib.Path, ast.Module]], Iterator[tuple[pathlib.Path, str]]],
) -> list[str]:
    """Return the public names each module yields that no module other than the one defining them refers to.

    A name is taken to have an outside caller when another module imports it from the file defining it, reads it as
    an attribute, or names it in a string. The string counts because a name can be reached dynamically, through
    `getattr(module, "NAME")`, which a rename would break while leaving the string behind. Imports are matched by
    path rather than by module name, so modules of the same name in different packages are told apart. Attributes
    and strings are matched by name alone, which can only hide a name, never invent one.
    """
    sources = {path: path.read_text() for path in files}
    imported: dict[str, set[str]] = {}  # Each imported name, with the files it is imported from
    mentioned: set[str] = set()
    for path, source in sources.items():
        for node in syntax_nodes(source):
            if isinstance(node, ast.ImportFrom) and node.module:
                module_file = imported_module_file(path, node.module, node.level)
                for alias in node.names:
                    imported.setdefault(alias.name, set()).add(module_file)
            elif isinstance(node, ast.Attribute):
                mentioned.add(node.attr)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                mentioned.add(node.value)
    return sorted(
        f"{path}:{public_name}"
        for path, public_name in public_names({path: syntax_tree(source) for path, source in sources.items()})
        if public_name not in mentioned
        and not any(path.as_posix().endswith(module_file) for module_file in imported.get(public_name, ()))
    )


def _public_constants(trees: dict[pathlib.Path, ast.Module]) -> Iterator[tuple[pathlib.Path, str]]:
    """Yield the public module-level constants each module assigns."""
    for path, tree in trees.items():
        for targets, _value in module_level_assignments(tree):
            for target in targets:
                if isinstance(target, ast.Name) and not target.id.startswith("_") and target.id.isupper():
                    yield path, target.id


def module_local_definitions(files: list[pathlib.Path]) -> list[str]:
    """Return the public module-level definitions that no module other than the defining one refers to."""
    return _module_local_names(files, _public_definitions)


def _public_definitions(trees: dict[pathlib.Path, ast.Module]) -> Iterator[tuple[pathlib.Path, str]]:
    """Yield the public module-level definitions each module makes, bar those reached without a call.

    A class `unittest` discovers is found by scanning the module rather than by importing it, and an entry point
    is reached by running its file, so neither has a caller to find and reporting it would buy nothing.
    """
    discovered = _discovered_classes(trees)
    for path, tree in trees.items():
        reached = discovered.union(_entry_points(tree))
        for node in tree.body:
            if (name := _defined_name(node)) is not None and not name.startswith("_") and name not in reached:
                yield path, name


def _discovered_classes(trees: dict[pathlib.Path, ast.Module]) -> set[str]:
    """Return the names of the classes `unittest` discovers: `TestCase`, and all deriving from it.

    A test class commonly derives from another test class rather than from `unittest.TestCase` itself.
    """
    classes = [node for tree in trees.values() for node in tree.body if isinstance(node, ast.ClassDef)]
    discovered = {"TestCase"}
    previously = 0
    while len(discovered) != previously:
        previously = len(discovered)
        discovered |= {node.name for node in classes if discovered.intersection(_base_names(node))}
    return discovered


def _base_names(node: ast.ClassDef) -> Iterator[str]:
    """Yield the name of each base the class lists, without the module qualifying it."""
    for base in node.bases:
        if isinstance(base, ast.Attribute):
            yield base.attr
        elif isinstance(base, ast.Name):
            yield base.id


def _entry_points(tree: ast.Module) -> Iterator[str]:
    """Yield the names the module calls from behind its entry-point guard."""
    guard = "__name__ == '__main__'"  # Spelled as `ast.unparse` writes it, whatever quotes the source used
    for node in tree.body:
        if isinstance(node, ast.If) and ast.unparse(node.test) == guard:
            for called in ast.walk(node):
                if isinstance(called, ast.Call) and isinstance(called.func, ast.Name):
                    yield called.func.id


def _defined_name(node: ast.stmt) -> str | None:
    """Return the name a function, class, or type alias statement defines, or None for any other statement."""
    if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef | ast.ClassDef):
        return node.name
    return node.name.id if isinstance(node, ast.TypeAlias) else None
