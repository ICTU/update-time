"""Unit tests for finding the parameters of functions."""

import unittest
from typing import Final
lazy from pathlib import Path

from mutation_time.mutation import kills

from refactor_time.definitions import UnresolvedNameError, source_files
from refactor_time.language_server import Position
from refactor_time.parameters import _arguments, find_parameter, parameters

from .fake_repository import DEFINING_MODULE, repository

_FILES: Final[dict[Path, str]] = {DEFINING_MODULE: "def target(option):\n    return option\n"}


class FindParameterTest(unittest.TestCase):
    """Unit tests for finding the parameter that a name stands for."""

    @kills.replace(_arguments, "ast.iter_child_nodes(signature)", "signature.args")
    def test_every_kind_of_parameter(self):
        """Test that each kind of parameter is found where the function writes its name, after any stars."""
        columns = {"first": 6, "second": 16, "third": 30, "fourth": 37, "fifth": 47}
        with repository({DEFINING_MODULE: "def f(first, /, second=None, *third, fourth, **fifth):\n    pass\n"}):
            self.assertEqual(
                {name.rpartition(".")[2]: parameter.position for name, parameter in parameters(source_files()).items()},
                {name: Position(path=DEFINING_MODULE, line=0, column=column) for name, column in columns.items()},
            )

    @kills.force_true(find_parameter, '"." in name')
    def test_a_name_without_its_function(self):
        """Test that a parameter's name alone raises, so it does not stand for a parameter."""
        reason = "nothing defines option; check the spelling"
        with repository(_FILES), self.assertRaisesRegex(UnresolvedNameError, reason):
            find_parameter("option", [], parameters(source_files()))

    @kills.force_false(find_parameter, "matching_names(name, defined)")
    def test_a_definition_of_the_same_name(self):
        """Test that a name that a definition has does not stand for a parameter."""
        with repository(_FILES):
            self.assertIsNone(find_parameter("target.option", ["pkg.other.target.option"], parameters(source_files())))

    @kills.delete(parameters, ", ast.AsyncFunctionDef")
    @kills.delete(parameters, "{prefix}")
    def test_a_parameter_of_an_async_method(self):
        """Test that a parameter of an async method is found by the names of its class, the method, and itself."""
        with repository({DEFINING_MODULE: "class C:\n    async def f(self, option):\n        pass\n"}):
            self.assertEqual(list(parameters(source_files())), ["pkg.mod.C.f.self", "pkg.mod.C.f.option"])
