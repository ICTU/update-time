"""Check that the modules make a name public where another module uses it, and keep it private where none does."""

import ast
import pathlib
import sys
lazy from collections.abc import Iterator

from .source_code import module_level_assignments, syntax_nodes, syntax_tree


def main() -> int:
    """Report the names in the folders given whose spelling does not match their callers, and return the exit code.

    The check reads these folders alone. So it reports a name of the shared code that only the packages use, and misses
    a private name of the shared code that a package imports.
    """
    files = sorted(path for folder in sys.argv[1:] for path in pathlib.Path(folder).rglob("*.py"))
    files_outside_tests = [path for path in files if path.parts[0] != "tests"]
    local = _module_local_names(files)
    reports = {
        "does not hold Python files": [
            folder for folder in sys.argv[1:] if not any(path.is_relative_to(folder) for path in files)
        ],
        "private to another module": _privates_imported_elsewhere(files),
        "a public class has this name without the underscore": _private_classes_named_like_public_ones(files),
        "public, but no other module uses it": local,
        "public, but only the tests use it": [
            name for name in _module_local_names(files_outside_tests) if name not in local
        ],
    }
    for problem, names in reports.items():
        for name in names:
            sys.stdout.write(f"{name}: {problem}\n")
    return 1 if any(reports.values()) else 0


def _privates_imported_elsewhere(files: list[pathlib.Path]) -> list[str]:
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
            if not privates or _may_import_a_private(
                path, _imported_module_files(path, node.module, node.level), files
            ):
                continue
            reported += [f"{path}:{name}" for name in privates]
    return sorted(reported)


def _may_import_a_private(importer: pathlib.Path, module_files: tuple[str, str], files: list[pathlib.Path]) -> bool:
    """Return whether the importer may import a private name from the module, leaving it private.

    Three may: a module outside this project, whose privates are not ours to rename; a test of the very module
    defining it, which reads the code it covers from the inside; and any test importing from `src` or `tools`, for
    the same reason. Between two modules of the same kind the name is public in fact, whatever its spelling.
    """
    defining = [path for path in files if path.as_posix().endswith(module_files)]
    if not defining:
        return True
    if importer.name == f"test_{pathlib.PurePath(module_files[0]).name}":
        return True
    return "tests" in importer.parts and any({"src", "tools"} & set(path.parts) for path in defining)


def _imported_module_files(importer: pathlib.Path, module: str, level: int) -> tuple[str, str]:
    """Return what the path of the imported module's file can end in, as a module and as a package.

    A relative import is resolved from the importer's package.
    """
    path = module.replace(".", "/")
    path = (importer.parents[level - 1] / path).as_posix() if level else path
    return f"{path}.py", f"{path}/__init__.py"


def _private_classes_named_like_public_ones(files: list[pathlib.Path]) -> list[str]:
    """Return the private classes whose name, without its underscore, is the name of a public class.

    The two names then stand for two concepts, and a reader takes the one for the other.
    """
    classes = [
        (path, node.name) for path in files for node in syntax_nodes(path.read_text()) if isinstance(node, ast.ClassDef)
    ]
    public_classes = {name for _path, name in classes if not name.startswith("_")}
    return sorted(f"{path}:{name}" for path, name in classes if name.startswith("_") and name[1:] in public_classes)


def _module_local_names(files: list[pathlib.Path]) -> list[str]:
    """Return the public module-level names that no module other than the one defining them refers to.

    A name is taken to have an outside caller when another module imports it from the file defining it, reads it as
    an attribute, or names it in a string. The string counts because a name can be reached dynamically, through
    `getattr(module, "NAME")`, which a rename would break while leaving the string behind. Imports are matched by
    path rather than by module name, so modules of the same name in different packages are told apart. Attributes
    and strings are matched by name alone, which can only hide a name, never invent one.

    A module lists the names it means for users outside the repository in its `__all__`, so those are left out.
    """
    sources = {path: path.read_text() for path in files}
    imported: dict[str, set[tuple[str, str]]] = {}  # Each imported name, with the files it can come from
    mentioned: dict[str, set[pathlib.Path]] = {}  # Each attribute and string, with the files that hold it
    for path, source in sources.items():
        for node in syntax_nodes(source):
            if isinstance(node, ast.ImportFrom) and node.module:
                module_files = _imported_module_files(path, node.module, node.level)
                for alias in node.names:
                    imported.setdefault(alias.name, set()).add(module_files)
            elif isinstance(node, ast.Attribute):
                mentioned.setdefault(node.attr, set()).add(path)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                mentioned.setdefault(node.value, set()).add(path)
    trees = {path: syntax_tree(source) for path, source in sources.items()}
    return sorted(
        f"{path}:{public_name}"
        for path, public_name in (*_public_constants(trees), *_public_definitions(trees))
        if mentioned.get(public_name, set()) <= {path}
        and public_name not in _exported_names(trees[path])
        and not any(path.as_posix().endswith(module_files) for module_files in imported.get(public_name, ()))
    )


def _public_constants(trees: dict[pathlib.Path, ast.Module]) -> Iterator[tuple[pathlib.Path, str]]:
    """Yield the public module-level constants each module assigns."""
    for path, tree in trees.items():
        for targets, _value in module_level_assignments(tree):
            for target in targets:
                if isinstance(target, ast.Name) and not target.id.startswith("_") and target.id.isupper():
                    yield path, target.id


def _exported_names(tree: ast.Module) -> set[str]:
    """Return the names the module lists in its `__all__`."""
    return {
        node.value
        for targets, value in module_level_assignments(tree)
        if value is not None and ast.unparse(targets[0]) == "__all__"
        for node in ast.walk(value)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def _public_definitions(trees: dict[pathlib.Path, ast.Module]) -> Iterator[tuple[pathlib.Path, str]]:
    """Yield the public module-level definitions each module makes, bar those reached without a call.

    A class that `unittest` or fixit discovers is found by scanning the module rather than by importing it, and an
    entry point is reached by running its file, so neither has a caller to find.
    """
    discovered = _discovered_classes(trees)
    for path, tree in trees.items():
        reached = discovered.union(_entry_points(tree))
        for node in tree.body:
            if (name := _defined_name(node)) is not None and not name.startswith("_") and name not in reached:
                yield path, name


def _discovered_classes(trees: dict[pathlib.Path, ast.Module]) -> set[str]:
    """Return the names of the classes a tool discovers: `TestCase`, `LintRule`, and all deriving from them.

    Unittest discovers a test case, and fixit a rule. A test case commonly derives from another test case.
    """
    classes = [node for tree in trees.values() for node in tree.body if isinstance(node, ast.ClassDef)]
    discovered = {"TestCase", "LintRule"}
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
                if isinstance(called, ast.Call):
                    yield ast.unparse(called.func).rpartition(".")[2]  # A module can call its own through itself


def _defined_name(node: ast.stmt) -> str | None:
    """Return the name a function, class, or type alias statement defines, or None for any other statement."""
    if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef | ast.ClassDef):
        return node.name
    return node.name.id if isinstance(node, ast.TypeAlias) else None


if __name__ == "__main__":
    sys.exit(main())
