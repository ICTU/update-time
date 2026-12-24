"""Unit tests for finding where a name is defined."""

import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from mutation_time.mutation import kills
from tools.definitions import (
    _ROOTS,
    UnresolvedNameError,
    _instance_attributes,
    _named,
    _python_files,
    _targets,
    definitions,
    module_name,
    qualified_name,
)
from tools.language_server import Position

from .fake_repository import DEFINING_MODULE, repository


class PythonFilesTest(unittest.TestCase):
    """Unit tests for the files searched for definitions."""

    def test_every_root_is_searched(self):
        """Test that every root holding Python is searched, for the Python files under it."""
        root = Mock(rglob=Mock(return_value=[Mock()]))
        with patch("tools.definitions.Path", Mock(return_value=root)):
            found = _python_files()
        self.assertEqual(len(found), len(_ROOTS))
        self.assertEqual(root.rglob.call_args_list, [call("*.py")] * len(_ROOTS))


class DefinitionsTest(unittest.TestCase):
    """Unit tests for the definitions read from the files."""

    @kills.replace(
        _named,
        'index(f"{keyword}{node.name}", node.col_offset) + len(keyword)',
        "index(node.name, node.col_offset)",
        case="a function",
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
        _named, "yield from _instance_attributes(node, prefix, path)", case="an attribute __init__ assigns"
    )
    @kills.delete(
        _instance_attributes, ' and target.value.id == "self"', case="an attribute __init__ assigns on another object"
    )
    @kills.delete(_instance_attributes, " - len(target.attr)", case="an attribute __init__ assigns")
    @kills.force_true(
        _named,
        "isinstance(target, ast.Name)",
        raises="AttributeError: 'Attribute' object has no attribute 'id'. Did you mean '.value.id' instead of '.id'?",
        case="an attribute of another object",
    )
    def test_every_kind_of_definition(self):
        """Test that each kind of definition is found where it writes the name, and an assignment elsewhere is not."""
        init = "class Holder:\n    def __init__(self, other):\n        {}.target, count = 1, 2\n"
        holder = {"Holder": (0, 6), "Holder.__init__": (1, 8)}
        cases = {
            "a function": ("def f():\n    pass\n", {"f": (0, 4)}),
            "a method": (
                "class Holder:\n    def target(self):\n        pass\n",
                {"Holder": (0, 6), "Holder.target": (1, 8)},
            ),
            "an annotated constant": ("TARGET: int = 1\n", {"TARGET": (0, 0)}),
            "a class attribute": ("class Holder:\n    TARGET = 1\n", {"Holder": (0, 6), "Holder.TARGET": (1, 4)}),
            "a type alias": ("type Target = int\n", {"Target": (0, 5)}),
            "a tuple of constants": ("FIRST, SECOND = 1, 2\n", {"FIRST": (0, 0), "SECOND": (0, 7)}),
            "an attribute __init__ assigns": (init.format("self"), {**holder, "Holder.target": (2, 13)}),
            "an attribute __init__ assigns on another object": (init.format("other"), holder),
            "a local": ("def holder():\n    target = 2\n", {"holder": (0, 4)}),
            "an attribute of another object": ("holder.TARGET = 1\n", {}),
        }
        for case, (source, expected) in cases.items():
            with self.subTest(case), repository({DEFINING_MODULE: source}):
                positions = {
                    f"pkg.mod.{name}": Position(path=DEFINING_MODULE, line=line, column=column)
                    for name, (line, column) in expected.items()
                }
                self.assertEqual(definitions(), positions)

    @kills.delete_statement(module_name, 'parts = parts[:-1] if parts[-1] == "__init__" else parts')
    def test_a_function_the_init_of_a_package_defines_is_named_by_the_package(self):
        """Test that a function the `__init__.py` of a package defines is qualified by the package's name."""
        with repository({Path("src/pkg/__init__.py"): "def target():\n    pass\n"}):
            self.assertEqual(list(definitions()), ["pkg.target"])

    def test_a_file_that_does_not_parse(self):
        """Test that a file that does not parse raises, naming the file and the line."""
        reason = "src/pkg/mod.py:2 does not parse: invalid syntax"
        with repository({DEFINING_MODULE: "\ndef broken(:\n"}), self.assertRaisesRegex(UnresolvedNameError, reason):
            definitions()


class QualifiedNameTest(unittest.TestCase):
    """Unit tests for resolving a name to the one definition it stands for."""

    def test_a_name_that_stands_for_one_definition(self):
        """Test that a name resolves given in full, also where another definition ends in it, or by its end alone."""
        defined = self.defined("mod.target", "pkg.mod.target", "pkg.mod.Holder.method")
        cases = {
            "mod.target": "mod.target",
            "method": "pkg.mod.Holder.method",
            "Holder.method": "pkg.mod.Holder.method",
        }
        for name, qualified in cases.items():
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
