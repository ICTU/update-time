"""Unit tests for finding where a name is defined."""

import unittest
from pathlib import Path

from mutation_time.mutation import kills
from tools.refactor_time.definitions import (
    UnresolvedNameError,
    _instance_attributes,
    _named,
    _position,
    _python_files,
    _targets,
    definitions,
    module_name,
    qualified_name,
)
from tools.refactor_time.files import text_lines
from tools.refactor_time.language_server import Position

from .fake_repository import DEFINING_MODULE, repository


class PythonFilesTest(unittest.TestCase):
    """Unit tests for the files searched for definitions."""

    def test_the_python_files_git_lists_are_searched(self):
        """Test that only the Python files are searched, whichever folder holds them."""
        settings = Path("docs/conf.py")
        with repository(dict.fromkeys([DEFINING_MODULE, settings, Path("docs/usage.md")], "")):
            self.assertEqual(_python_files(), [DEFINING_MODULE, settings])


class DefinitionsTest(unittest.TestCase):
    """Unit tests for the definitions read from the files."""

    @kills.replace(
        _named,
        r"(?:class|def)\s+({node.name})",
        "({node.name})",
        case="a function",
    )
    @kills.delete(_named, "ast.AsyncFunctionDef, ", case="an async function")
    @kills.replace(
        _named,
        r"\s+",
        " ",
        raises="AttributeError: 'NoneType' object has no attribute 'start'",
        case="a function after two spaces",
    )
    @kills.replace(
        text_lines,
        'split("\\n")',
        "splitlines()",
        raises="AttributeError: 'NoneType' object has no attribute 'start'",
        case="a function after a form feed",
    )
    @kills.replace(
        _position, "len(lines[line].encode()[:offset].decode())", "offset", case="a constant after a non-ASCII one"
    )
    @kills.replace(_named, 'f"{prefix}{node.name}."', "prefix", case="a method")
    @kills.replace(
        _named,
        "if isinstance(node, ast.ClassDef):",
        "if isinstance(node, (ast.ClassDef, ast.FunctionDef)):",
        case="a local",
    )
    @kills.delete(_targets, "ast.AnnAssign(target=target) | ", case="an annotated constant")
    @kills.delete(_targets, " | ast.TypeAlias(name=target)", case="a type alias")
    @kills.replace(_named, 'f"{prefix}{target.id}"', "target.id", case="a class attribute")
    @kills.delete(_targets, "target.elts if isinstance(target, ast.Tuple) else ", case="a tuple of constants")
    @kills.delete_statement(
        _named, "yield from _instance_attributes(node, prefix, path, lines)", case="an attribute __init__ assigns"
    )
    @kills.delete(
        _instance_attributes, ' and target.value.id == "self"', case="an attribute __init__ assigns on another object"
    )
    @kills.delete(_instance_attributes, " - len(target.attr.encode())", case="an attribute __init__ assigns")
    @kills.force_true(
        _named, "isinstance(target, ast.Name)", raises=AttributeError, case="an attribute of another object"
    )
    def test_every_kind_of_definition(self):
        """Test that each kind of definition is found where it writes the name, and an assignment elsewhere is not."""
        init = "class Holder:\n    def __init__(self, other):\n        {}.target, count = 1, 2\n"
        holder = {"Holder": (0, 6), "Holder.__init__": (1, 8)}
        method = "class Holder:\n    def target(self):\n        pass\n"
        for case, (source, expected) in {
            "a function": ("def f():\n    pass\n", {"f": (0, 4)}),
            "an async function": ("async def f():\n    pass\n", {"f": (0, 10)}),
            "a function after two spaces": ("def  f():\n    pass\n", {"f": (0, 5)}),
            "a function after a form feed": ("\x0c\ndef f():\n    pass\n", {"f": (1, 4)}),
            "a constant after a non-ASCII one": ("é, target = 1, 2\n", {"é": (0, 0), "target": (0, 3)}),
            "a method": (method, {"Holder": (0, 6), "Holder.target": (1, 8)}),
            "an annotated constant": ("TARGET: int = 1\n", {"TARGET": (0, 0)}),
            "a class attribute": ("class Holder:\n    TARGET = 1\n", {"Holder": (0, 6), "Holder.TARGET": (1, 4)}),
            "a type alias": ("type Target = int\n", {"Target": (0, 5)}),
            "a tuple of constants": ("FIRST, SECOND = 1, 2\n", {"FIRST": (0, 0), "SECOND": (0, 7)}),
            "an attribute __init__ assigns": (init.format("self"), {**holder, "Holder.target": (2, 13)}),
            "an attribute __init__ assigns on another object": (init.format("other"), holder),
            "a local": ("def holder():\n    target = 2\n", {"holder": (0, 4)}),
            "an attribute of another object": ("holder.TARGET = 1\n", {}),
        }.items():
            with self.subTest(case), repository({DEFINING_MODULE: source}):
                positions = {
                    f"pkg.mod.{name}": Position(path=DEFINING_MODULE, line=line, column=column)
                    for name, (line, column) in expected.items()
                }
                self.assertEqual(definitions(), positions)

    @kills.delete_statement(module_name, 'parts = parts[:-1] if parts[-1] == "__init__" else parts', case="a package")
    @kills.replace(
        module_name,
        'parts[:1] == ("src",)',
        'parts[0] == "src"',
        raises="IndexError: tuple index out of range",
        case="a package in the root",
    )
    def test_a_definition_is_qualified_by_its_module(self):
        """Test that a definition is qualified by the import path of its module, which the file's path decides."""
        for case, (path, qualified) in {
            "a package": ("src/pkg/__init__.py", "pkg.target"),
            "a package in the root": ("__init__.py", ".target"),
        }.items():
            with self.subTest(case), repository({Path(path): "def target():\n    pass\n"}):
                self.assertEqual(list(definitions()), [qualified])

    def test_two_files_that_share_a_qualified_name(self):
        """Test that a name that two files define under the same qualified name raises, naming both files."""
        source = "def target():\n    pass\n"
        reason = "mod.py and src/mod.py both define mod.target"
        with (
            repository({Path("mod.py"): source, Path("src/mod.py"): source}),
            self.assertRaisesRegex(UnresolvedNameError, reason),
        ):
            definitions()

    def test_a_file_that_does_not_parse(self):
        """Test that a file that does not parse raises, naming the file and the line."""
        reason = "src/pkg/mod.py:2 does not parse: invalid syntax"
        with repository({DEFINING_MODULE: "\ndef broken(:\n"}), self.assertRaisesRegex(UnresolvedNameError, reason):
            definitions()


class QualifiedNameTest(unittest.TestCase):
    """Unit tests for resolving a name to the one definition it stands for."""

    def test_a_name_that_stands_for_one_definition(self):
        """Test that a name resolves given in full, also where another definition ends in it, or by its end alone."""
        defined = self.defined("mod.target", "pkg.mod.target", "pkg.mod.Holder.method", "pkg.mod.my_method")
        for name, qualified in {
            "mod.target": "mod.target",
            "method": "pkg.mod.Holder.method",
            "Holder.method": "pkg.mod.Holder.method",
        }.items():
            with self.subTest(name):
                self.assertEqual(qualified_name(name, defined), qualified)

    @staticmethod
    def defined(*names: str) -> dict[str, Position]:
        """Return the names as defined, each at the same position."""
        return dict.fromkeys(names, Position(path=DEFINING_MODULE, line=0, column=0))

    def test_a_name_that_does_not_stand_for_one_definition(self):
        """Test that a name nothing defines raises, and so does one several definitions share, which names each."""
        defined = self.defined("pkg.mod.target", "pkg.other.target")
        for name, reason in {
            "missing": "nothing defines missing",
            "target": "pkg.mod.target, pkg.other.target",
        }.items():
            with self.subTest(name), self.assertRaisesRegex(UnresolvedNameError, reason):
                qualified_name(name, defined)
