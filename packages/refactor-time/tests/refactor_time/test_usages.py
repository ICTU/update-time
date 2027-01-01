"""Unit tests for the report of where a name is used."""

import unittest
from typing import Final
from unittest.mock import Mock
lazy from collections.abc import Mapping
lazy from pathlib import Path

from mutation_time.mutation import kills

from refactor_time.language_server import Position
from refactor_time.usages import usages

from .fake_repository import DEFINING_MODULE, USING_MODULE, answering_server, repository, run

_FILES: Final[dict] = {
    DEFINING_MODULE: "def target():\n    pass\n\ntarget()\n",
    USING_MODULE: "from pkg import mod\n\x0c\nif mod:\n    mod.target()\n",
}


class UsagesTest(unittest.TestCase):
    """Unit tests for the report the command line writes."""

    def test_the_usages_of_a_name(self):
        """Test that a name, given in full or by its end, is looked up at its definition, its usages counted."""
        places = [Position(path=DEFINING_MODULE, line=3, column=0), Position(path=USING_MODULE, line=3, column=8)]
        for name in ("pkg.mod.target", "target"):
            with self.subTest(name):
                self.assertEqual(self.report(name, Mock(return_value=places)), 0)
                self.requested.assert_called_once_with(Position(path=DEFINING_MODULE, line=0, column=4))
                self.assertEqual(
                    self.written, "src/pkg/mod.py:4: target()\nsrc/pkg/user.py:4: mod.target()\nusages: 2\n"
                )

    def report(self, name: str, requested: Mock, files: Mapping[Path, str] = _FILES) -> int:
        """Report the usages of the name in the files, with a server that answers through the mock."""
        self.requested = requested
        with repository(files), answering_server("usages", Mock(usages=requested)):
            command_run = run("usages", name)
        self.written, self.reported = command_run.output, command_run.errors
        return command_run.status

    @kills.force_none(usages, "find_parameter(name, positions, parameters(files))")
    def test_the_usages_of_a_parameter(self):
        """Test that a parameter, named after its function, is looked up where it is defined."""
        files = {DEFINING_MODULE: "def target(option):\n    return option\n"}
        usage = Position(path=DEFINING_MODULE, line=1, column=11)
        self.assertEqual(self.report("target.option", Mock(return_value=[usage]), files), 0)
        self.requested.assert_called_once_with(Position(path=DEFINING_MODULE, line=0, column=11))
        self.assertEqual(self.written, "src/pkg/mod.py:2: return option\nusages: 1\n")

    def test_a_name_nothing_defines(self):
        """Test that a name no file defines fails the run, without asking the language server."""
        self.assertEqual(self.report("pkg.mod.missing", Mock()), 1)
        self.assertEqual(self.reported, "Error: nothing defines pkg.mod.missing; check the spelling\n")
        self.requested.assert_not_called()
