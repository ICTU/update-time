"""Unit tests for renaming a name everywhere the repository uses it."""

import dataclasses
import unittest
from pathlib import Path
from typing import Final, override
from unittest.mock import Mock, call
lazy from collections.abc import Callable, Mapping, Sequence

from mutation_time.mutation import kills

from refactor_time.__main__ import main
from refactor_time.calls import Call
from refactor_time.language_server import LanguageServerError, Position
from refactor_time.parameters import Parameter, _names_in, parameters
from refactor_time.rename import (
    _calls_holding_old,
    _calls_passing_twice,
    _lines_holding,
    _matching_lines,
    _members_called,
    _method_and_overrides,
    _other_overridden,
    _overrides,
    _receivers,
    _refuse_clashes,
    _refuse_without_places,
    _rename_definition,
    _rename_parameter,
    _unclear_overrides,
    _write,
    rename,
)

from .fake_repository import DEFINING_MODULE, USING_MODULE, answering_server, repository, run

_FUNCTION: Final[dict[Path, str]] = {
    DEFINING_MODULE: "def {0}():\n    pass\n",
    USING_MODULE: "from pkg.mod import {0}, other\n\nother({0}(), {0}())\n",
}

_PARAMETER: Final[dict[Path, str]] = {
    DEFINING_MODULE: "def target({0}):\n    return {0}\n",
    USING_MODULE: "from pkg.mod import target\n\nold = 1\ntarget({0}=old)\n",
}

# A method, and the start of a subclass that overrides it, with the positions of both methods.
_BASE: Final[str] = "class Base:\n    def target(self, {0}):\n        pass\n"
_SUB: Final[str] = "class Sub(Base):\n    def target({}):\n        pass\n"
_METHODS: Final[list[Position]] = [Position(path=path, line=1, column=8) for path in (DEFINING_MODULE, USING_MODULE)]


class RenameTest(unittest.TestCase):
    """Unit tests for the rename the command line asks for."""

    @override
    def setUp(self) -> None:
        """Start each test with every file writable, and a server without definitions."""
        self.write_errors: dict[Path, Exception] = {}
        self.failing_writes: list[OSError] = []
        self.defined: dict[Position, list[Position]] = {}
        self.overridden: dict[Position, list[Position]] = {}

    def test_every_place_the_server_names_gets_the_new_name(self):
        """Test that the new name is written at every place, in each file, also where a line holds several."""
        self.assertEqual(self.run_rename("pkg.mod.old", "longer", _FUNCTION), 0)
        self.assertEqual(self.files, {path: source.format("longer") for path, source in _FUNCTION.items()})
        self.assertEqual(self.written, "")
        self.server.rename.assert_called_once_with(Position(path=DEFINING_MODULE, line=0, column=4), "longer")

    def run_rename(
        self,
        old: str,
        new: str,
        sources: Mapping[Path, str],
        overrides: Sequence[Position] = (),
        answer: Exception | Callable[..., list] | None = None,
    ) -> int:
        """Rename the name over the sources, with a server that answers as given, or with each place left open."""
        places = [place for path, source in sources.items() for place in _places(path, source)]
        renamed = Mock(side_effect=answer or (lambda definition, _: _reached(definition, places, overrides)))
        self.server = Mock(
            rename=renamed,
            overrides=Mock(
                side_effect=lambda place: self.overridden.get(place, list(overrides) if place in overrides else [])
            ),
            definitions=Mock(side_effect=lambda place: self.defined.get(place, [])),
        )
        with (
            repository(
                {path: source.format("old") for path, source in sources.items()}, failing_writes=self.failing_writes
            ) as self.files,
            answering_server("rename", self.server),
        ):
            self.files.write_errors = self.write_errors
            command_run = run("rename", old, new)
        self.written, self.reported = command_run.output, command_run.errors
        return command_run.status

    @kills.delete(
        _rename_definition,
        " if place in namesakes",
        raises="KeyError: Position(path=PosixPath('src/pkg/user.py'), line=8, column=12)",
    )
    @kills.replace(
        _rename_definition,
        "{place for target in targets for place in server.rename(target, new)}",
        "[place for target in targets for place in server.rename(target, new)]",
    )
    def test_an_override_gets_the_new_name(self):
        """Test that an override is renamed, a call that reaches either once, and one inside a function is listed."""
        base = "class Base:\n    def {0}(self):\n        pass\n"
        subclass = (
            "class Sub(Base):\n    def {0}(self):\n        pass\n\ndef use(one: Base | Sub):\n    one.{0}()\n"
            "def make():\n    class Local(Base):\n        def old(self):\n            pass\n"
        )
        sources = {DEFINING_MODULE: base, USING_MODULE: subclass}
        method, override = _METHODS
        local = Position(path=USING_MODULE, line=8, column=12)
        self.assertEqual(self.run_rename("Base.old", "longer", sources, overrides=[method, override, local]), 0)
        self.assertEqual(self.files, {path: source.format("longer") for path, source in sources.items()})
        self.assertEqual(self.server.rename.call_args_list, [call(method, "longer"), call(override, "longer")])
        self.assertIn("src/pkg/user.py:9: def old(self):", self.written)

    @kills.delete(_matching_lines, "(path, number) in defining or ")
    @kills.replace(_lines_holding, r"\b{word}[(=]", r"\b{word}\b")
    def test_what_still_holds_the_old_name_is_listed(self):
        """Test that each line that may still mean the old name is listed, and one that holds just the word is not."""
        user = (
            "from pkg.mod import {0}\n\nclass Other:\n    old: int = {0}()\n\ndef use(thing):\n    old = 1\n"
            "    thing.old\n    replace(thing, old=2)\n    patch('old')\n    snippet('if old(')\n    older(old)\n"
            "bold = 1\n"
        )
        prose = "The old name.\x0c\nSee `old` or `mod.old`.\nThis `old one` and .older too.\n"
        sources = {DEFINING_MODULE: _FUNCTION[DEFINING_MODULE], USING_MODULE: user, Path("docs/names.md"): prose}
        self.assertEqual(self.run_rename("pkg.mod.old", "new", sources), 0)
        self.assert_holding_old(
            "src/pkg/user.py:4: old: int = new()",
            "src/pkg/user.py:8: thing.old",
            "src/pkg/user.py:9: replace(thing, old=2)",
            "src/pkg/user.py:10: patch('old')",
            "src/pkg/user.py:11: snippet('if old(')",
            "docs/names.md:2: See `old` or `mod.old`.",
        )

    def assert_holding_old(self, *lines: str) -> None:
        """Check that the run lists these lines, as ones that still hold the old name, and nothing else."""
        heading = "These lines still hold old, so change the ones that mean the renamed name:"
        self.assertEqual(self.written.splitlines(), [heading, *lines])

    @kills.delete(
        main,
        "UnresolvedNameError, ",
        raises="refactor_time.definitions.UnresolvedNameError: nothing defines missing; check the spelling",
        case="an unknown name",
    )
    @kills.delete(
        main,
        "LanguageServerError, ",
        raises="refactor_time.language_server.LanguageServerError: the language server stopped answering",
        case="a failing server",
    )
    @kills.force_false(_refuse_without_places, "not places", case="no rename")
    @kills.delete_statement(
        _rename_parameter,
        '_refuse_without_places(places, f"{parameter.function}.{old}")',
        case="no rename of a parameter",
    )
    @kills.delete(rename, "not new.isidentifier() or ", case="not an identifier")
    @kills.delete(rename, " or iskeyword(new)", case="a keyword")
    def test_a_rename_that_is_not_possible(self):
        """Test that a rename that is not possible is reported, saying why, and writes nothing."""
        source = "def {0}(option):\n    pass\n"
        sources = {DEFINING_MODULE: source}
        failure = LanguageServerError("the language server stopped answering")
        for case, (old, new, answer, reason) in {
            "an unknown name": ("missing", "new", None, "nothing defines missing"),
            "a failing server": ("pkg.mod.old", "new", failure, "the language server stopped answering"),
            "no rename": ("pkg.mod.old", "new", lambda *_: [], "the language server renames pkg.mod.old nowhere"),
            "no rename of a parameter": (
                "old.option",
                "new",
                lambda *_: [],
                "the language server renames pkg.mod.old.option nowhere",
            ),
            "not an identifier": ("pkg.mod.old", "1st", None, "1st is not a name Python accepts"),
            "a keyword": ("pkg.mod.old", "class", None, "class is not a name Python accepts"),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.run_rename(old, new, sources, answer=answer), 1)
                self.assertIn(f"Error: {reason}", self.reported)
                self.assertEqual(self.files, {DEFINING_MODULE: source.format("old")})

    @kills.replace(
        _rename_definition, 'namesakes[target].rpartition(".")[0] for target in targets', "owner", case="a subclass"
    )
    @kills.force_false(_rename_definition, "not is_member", case="a module")
    @kills.delete(_rename_definition, '.with_suffix(".py")', case="a stub")
    def test_a_new_name_defined_where_an_edit_lands(self):
        """Test that a new name is refused where a subclass with an override or an edited module or stub defines it."""
        method = "    def {0}(self):\n        pass\n"
        sub_class = f"class Sub(Base):\n{method}\n    def new(self):\n        pass\n"
        module = "from pkg.mod import {0}\n\ndef new():\n    {0}()\n"
        stub = "from pkg.mod import {0}\n\ndef new() -> None: ...\n"
        for case, (old, defining, using, reason) in {
            "a subclass": (
                "Base.old",
                f"class Base:\n{method}",
                {USING_MODULE: sub_class},
                "pkg.user.Sub.new is defined already",
            ),
            "a module": (
                "pkg.mod.old",
                _FUNCTION[DEFINING_MODULE],
                {USING_MODULE: module},
                "pkg.user.new is defined already",
            ),
            "a stub": (
                "pkg.mod.old",
                _FUNCTION[DEFINING_MODULE],
                {USING_MODULE: "def new():\n    pass\n", USING_MODULE.with_suffix(".pyi"): stub},
                "pkg.user.new is defined already",
            ),
        }.items():
            with self.subTest(case):
                sources = {DEFINING_MODULE: defining, **using}
                self.assertEqual(self.run_rename(old, "new", sources, _METHODS if case == "a subclass" else ()), 1)
                self.assertEqual(self.reported, f"Error: {reason}\n")
                self.assertEqual(self.files, {path: source.format("old") for path, source in sources.items()})

    @kills.delete(_rename_definition, r"(?<!\.)")
    @kills.replace(_rename_definition, "sorted({place.path for place in places})", "listed_files()")
    def test_lines_that_held_the_new_name_are_listed(self):
        """Test that each line of an edited file that held the new name is listed, but for an attribute of that name."""
        user = (
            "from pkg.mod import {0}\nfrom other import new\n\ndef use(thing):\n    new = 1\n    {0}(thing.new)\n"
            "    newer = 1\n"
        )
        sources = {
            DEFINING_MODULE: _FUNCTION[DEFINING_MODULE],
            USING_MODULE: user,
            Path("src/pkg/rest.py"): "new = 1\n",
        }
        self.assertEqual(self.run_rename("pkg.mod.old", "new", sources), 0)
        self.assertEqual(
            self.written,
            "These lines held new already, so check that the renamed name does not clash with it:\n"
            "src/pkg/user.py:2: from other import new\n"
            "src/pkg/user.py:5: new = 1\n",
        )

    @kills.replace(
        _members_called,
        'for owner in defined if (owner_name := f"{owner}.{name}") in defined',
        'for owner_name in defined if owner_name.endswith(f".{name}")',
    )
    @kills.replace(_rename_definition, "lines_at(_members_called(new, positions))", "[]")
    def test_a_method_with_the_new_name_in_another_class_is_listed(self):
        """Test that a method a subclass defines under the new name is listed, and a function or variable is not."""
        subclass = "class Sub(Base):\n    def new(self):\n        pass\n\ndef new():\n    new = 1\n"
        sources = {DEFINING_MODULE: "class Base:\n    def {0}(self):\n        pass\n", USING_MODULE: subclass}
        self.assertEqual(self.run_rename("Base.old", "new", sources), 0)
        self.assertEqual(
            self.written,
            "These lines held new already, so check that the renamed name does not clash with it:\n"
            "src/pkg/user.py:2: def new(self):\n",
        )

    @kills.replace(_rename_definition, "if is_class", "if not is_member")
    def test_a_subclass_of_the_same_name_keeps_its_name(self):
        """Test that a subclass that shares the name of the renamed nested class is listed instead of renamed."""
        sources = {
            DEFINING_MODULE: "class Outer:\n    class {0}:\n        pass\n",
            USING_MODULE: "class old(mod.Outer.{0}):\n    pass\n",
        }
        definition = Position(path=DEFINING_MODULE, line=1, column=10)
        subclass = Position(path=USING_MODULE, line=0, column=6)
        self.assertEqual(self.run_rename("Outer.old", "new", sources, [definition, subclass]), 0)
        self.server.rename.assert_called_once_with(definition, "new")
        self.assertIn("src/pkg/user.py:1: class old(mod.Outer.new):", self.written)

    @kills.replace(_write, 'read_text(newline="")', "read_text()")
    def test_line_endings_are_kept(self):
        """Test that a file with Windows line endings keeps them."""
        source = "def {0}():\r\n    pass\r\n"
        self.assertEqual(self.run_rename("pkg.mod.old", "new", {DEFINING_MODULE: source}), 0)
        self.assertEqual(self.files, {DEFINING_MODULE: source.format("new")})

    def test_a_failed_write_leaves_every_file_as_it_was(self):
        """Test that a file that cannot be written is reported, and the files written before it are restored."""
        self.write_errors = {DEFINING_MODULE: PermissionError(13, "Permission denied", str(DEFINING_MODULE))}
        self.assertEqual(self.run_rename("pkg.mod.old", "new", _FUNCTION), 1)
        self.assertEqual(self.reported, f"Error: [Errno 13] Permission denied: '{DEFINING_MODULE}'\n")
        self.assertEqual(self.files.written_paths, [USING_MODULE, USING_MODULE])
        self.assertEqual(self.files, {path: source.format("old") for path, source in _FUNCTION.items()})

    @kills.replace(_write, "with suppress(OSError):", "if True:")
    def test_a_restore_that_fails(self):
        """Test that a restore that fails leaves the first failure to report, and the other files are restored."""
        self.failing_writes = [OSError(28, "No space left on device"), OSError(5, "Input/output error")]
        self.assertEqual(self.run_rename("pkg.mod.old", "new", _FUNCTION), 1)
        self.assertEqual(self.reported, "Error: [Errno 28] No space left on device\n")
        self.assertEqual(self.files.written_paths, [USING_MODULE, USING_MODULE, DEFINING_MODULE])

    @kills.delete(_lines_holding, ' and "_" not in name', case="_old")
    @kills.delete(_lines_holding, "name.islower() and ", case="OLD")
    def test_the_word_alone_is_listed_for_a_name_that_is_not_an_ordinary_word(self):
        """Test that a line that holds the bare name is listed where the name has an underscore or a capital."""
        for name in ("_old", "OLD"):
            with self.subTest(name), repository({DEFINING_MODULE: f"snippet('if {name}:')\nsnippet('if {name}er:')\n"}):
                self.assertEqual(_lines_holding(name, set()), [f"src/pkg/mod.py:1: snippet('if {name}:')"])

    def test_a_parameter_gets_the_new_name(self):
        """Test that a parameter gets the new name in its function and its calls, and a variable keeps the old name."""
        self.defined = {
            Position(path=USING_MODULE, line=3, column=7): [Position(path=DEFINING_MODULE, line=0, column=11)]
        }
        self.assertEqual(self.run_rename("target.old", "longer", _PARAMETER), 0)
        self.assertEqual(self.files, {path: source.format("longer") for path, source in _PARAMETER.items()})
        self.assertEqual(self.written, "")
        self.server.rename.assert_called_once_with(Position(path=DEFINING_MODULE, line=0, column=11), "longer")

    @kills.replace(_rename_parameter, "{target.position for target in targets}", "{parameter.position}")
    def test_the_parameter_of_an_override_gets_the_new_name(self):
        """Test that the parameter is renamed in an override, which can accept any keyword, and in a call of either."""
        sources = {
            DEFINING_MODULE: _BASE,
            USING_MODULE: f"{_SUB.format('self, {0}, **rest')}\nsub.target({{0}}=1)\n",
        }
        in_base, in_sub = (Position(path=path, line=1, column=21) for path in sources)
        self.defined = {Position(path=USING_MODULE, line=4, column=11): [in_base, in_sub]}
        self.assertEqual(self.run_rename("Base.target.old", "longer", sources, _METHODS), 0)
        self.assertEqual(self.files, {path: source.format("longer") for path, source in sources.items()})
        self.assertEqual(self.server.rename.call_args_list, [call(in_base, "longer"), call(in_sub, "longer")])
        self.assertEqual(self.written, "")

    @kills.delete(_unclear_overrides, "place not in assigned and ")
    def test_the_override_of_a_method_that_is_wrapped(self):
        """Test that an override is renamed where each class assigns the method again, and that neither is listed."""
        wrapping = "    target = cache(target)\n"
        sources = {DEFINING_MODULE: f"{_BASE}{wrapping}", USING_MODULE: f"{_SUB.format('self, {0}')}{wrapping}"}
        self.overridden = {_METHODS[0]: [*_METHODS, *(Position(path=path, line=3, column=4) for path in sources)]}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 0)
        self.assertEqual(
            self.server.rename.call_args_list,
            [call(Position(path=path, line=1, column=21), "new") for path in sources],
        )
        self.assertEqual(self.written, "")

    def test_an_override_that_names_the_parameter_differently(self):
        """Test that an override that names the parameter differently keeps its name, and is not listed."""
        sources = {DEFINING_MODULE: _BASE, USING_MODULE: _SUB.format("self, different")}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 0)
        self.assertEqual(self.files, {**sources, DEFINING_MODULE: _BASE.format("new")})
        self.assertEqual(self.written, "")

    @kills.delete(_unclear_overrides, "not name or ", case="in a function")
    @kills.delete(
        _rename_parameter,
        " if known.is_variable_keyword == parameter.is_variable_keyword",
        case="with a variable keyword parameter of the same name",
    )
    @kills.delete(_unclear_overrides, "not name or ", case="an assignment")
    @kills.delete(_unclear_overrides, " or name in accepting", case="with a variable keyword parameter")
    def test_an_override_that_is_not_renamed_is_listed(self):
        """Test that an override is listed where it cannot be renamed, or where it accepts any keyword."""
        for case, (user, overriding) in {
            "in a function": (
                "def make():\n    class Sub(Base):\n        def target(self, old):\n            pass\n",
                (2, 12),
            ),
            "with a variable keyword parameter": (_SUB.format("self, **options"), (1, 8)),
            "with a variable keyword parameter of the same name": (_SUB.format("self, **old"), (1, 8)),
            "an assignment": ("class Sub(Base):\n    target = helper\n", (1, 4)),
        }.items():
            with self.subTest(case):
                sources = {DEFINING_MODULE: _BASE, USING_MODULE: user}
                line, column = overriding
                override = Position(path=USING_MODULE, line=line, column=column)
                self.overridden = {override: [override]}
                self.assertEqual(self.run_rename("Base.target.old", "new", sources, [_METHODS[0], override]), 0)
                self.assertEqual(
                    self.written,
                    "These overrides are not renamed, so check that they accept the new name:\n"
                    f"src/pkg/user.py:{line + 1}: {user.splitlines()[line].strip()}\n",
                )

    @kills.append(_refuse_clashes, "for target in targets", "[:1]")
    @kills.replace(_names_in, "get_identifiers()", "get_globals()")
    def test_a_new_name_that_an_override_uses(self):
        """Test that a new name is refused where an override uses it, naming the override."""
        sources = {DEFINING_MODULE: _BASE, USING_MODULE: _SUB.format("self, {0}, new")}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 1)
        self.assertEqual(self.reported, "Error: pkg.user.Sub.target uses the name new already\n")
        self.assertEqual(self.files, {path: source.format("old") for path, source in sources.items()})

    @kills.append(_calls_passing_twice, "for target in targets", "[:1]")
    def test_a_call_that_passes_the_new_name_to_an_override(self):
        """Test that a new name is refused where a call passes it to the variable keyword parameter of an override."""
        sources = {
            DEFINING_MODULE: _BASE,
            USING_MODULE: f"{_SUB.format('self, {0}, **rest')}    target = cache(target)\nsub.target(1, new=2)\n",
        }
        self.defined = {Position(path=USING_MODULE, line=4, column=4): [_METHODS[1]]}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 1)
        self.assertEqual(
            self.reported,
            "Error: calls of pkg.mod.Base.target pass new already:\nsrc/pkg/user.py:5: sub.target(1, new=2)\n",
        )

    @kills.force_false(_receivers, "not parameter.is_of_constructor")
    def test_a_call_that_passes_the_new_name_to_an_override_without_the_parameter(self):
        """Test that a call that passes the new name to the `**options` of an override does not stop the rename."""
        sources = {
            DEFINING_MODULE: _BASE.replace("{0}", "{0}, **rest"),
            USING_MODULE: f"{_SUB.format('self, **options')}\nsub.target(new=2)\n",
        }
        self.defined = {Position(path=USING_MODULE, line=4, column=4): [_METHODS[1]]}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 0)
        self.assertEqual(self.files, {path: source.format("new") for path, source in sources.items()})

    @kills.replace(_rename_parameter, "_calls_holding_old(target, ", "_calls_holding_old(parameter, ")
    @kills.append(_rename_parameter, "clashing = [place for target in targets", "[:1]")
    def test_the_calls_to_read_of_an_override_are_listed(self):
        """Test that the calls are listed that pass a keyword which the override accepts and the method does not."""
        sources = {
            DEFINING_MODULE: _BASE.replace("{0}", "{0}, /"),
            USING_MODULE: (
                f"{_SUB.format('self, {0}, **rest')}\nthing.target(old=1)\nsorted([], key=sub.target, new=2)\n"
            ),
        }
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 0)
        self.assertEqual(
            self.written,
            "These lines still hold old, so change the ones that mean the renamed name:\n"
            "src/pkg/user.py:5: thing.target(old=1)\n"
            "These lines held new already, so check that the renamed name does not clash with it:\n"
            "src/pkg/user.py:6: sorted([], key=sub.target, new=2)\n",
        )

    @kills.replace(_rename_parameter, "*target.mentions", "*parameter.mentions")
    def test_the_docstring_of_an_override_is_listed(self):
        """Test that the docstring of an override is listed where it holds the old name."""
        override = 'class Sub(Base):\n    def target(self, {0}):\n        """Use old."""\n'
        sources = {DEFINING_MODULE: _BASE, USING_MODULE: override}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 0)
        self.assert_holding_old('src/pkg/user.py:3: """Use old."""')

    @kills.force_false(
        _other_overridden,
        "not methods.isdisjoint(_method_and_overrides(other, server))",
    )
    def test_another_method_that_an_override_overrides_is_listed(self):
        """Test that a method of a second base class is listed, and a method that nothing renamed overrides is not."""
        others = "class {1}:\n    def target(self, old):\n        pass\n"
        mixin = others.replace("{1}", "Mixin") + others.replace("{1}", "Other")
        sources = {DEFINING_MODULE: _BASE, USING_MODULE: _SUB.format("self, {0}"), Path("src/pkg/mixin.py"): mixin}
        in_mixin = Position(path=Path("src/pkg/mixin.py"), line=1, column=8)
        self.overridden = {in_mixin: [in_mixin, _METHODS[1]]}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources, _METHODS), 0)
        self.assert_holding_old("src/pkg/mixin.py:2: def target(self, old):")

    @kills.force_false(_other_overridden, "any(target.is_of_protocol for target in targets)", case="a renamed protocol")
    @kills.delete(Parameter.is_of_protocol, '.partition("[")[0]', case="a renamed generic protocol")
    @kills.delete(_other_overridden, "or other.is_of_protocol", case="another protocol")
    def test_a_method_that_may_fit_the_same_protocol_is_listed(self):
        """Test that a method in a class that does not inherit is listed where either class is a protocol."""
        for case, (renamed_class, other_class) in {
            "a renamed protocol": ("Base(Protocol)", "Other"),
            "a renamed generic protocol": ("Base(typing.Protocol[T])", "Other"),
            "another protocol": ("Base", "Other(Protocol)"),
        }.items():
            with self.subTest(case):
                other = f"class {other_class}:\n    def target(self, old):\n        pass\n"
                sources = {DEFINING_MODULE: _BASE.replace("Base", renamed_class), USING_MODULE: other}
                self.assertEqual(self.run_rename("Base.target.old", "new", sources), 0)
                self.assert_holding_old("src/pkg/user.py:2: def target(self, old):")

    @kills.replace(_method_and_overrides, "parameter.function_positions", "{parameter.function_position}")
    def test_the_override_of_a_method_with_a_stub(self):
        """Test that an override is renamed that the server gives for the stub of the method alone."""
        stub = DEFINING_MODULE.with_suffix(".pyi")
        sources = {DEFINING_MODULE: _BASE, stub: _BASE.format("old"), USING_MODULE: _SUB.format("self, {0}")}
        self.overridden = {Position(path=stub, line=1, column=8): _METHODS}
        self.assertEqual(self.run_rename("Base.target.old", "new", sources), 0)
        self.assertEqual(
            self.server.rename.call_args_list,
            [call(Position(path=path, line=1, column=21), "new") for path in (DEFINING_MODULE, USING_MODULE)],
        )
        self.assert_holding_old("src/pkg/mod.pyi:2: def target(self, old):")

    @kills.replace(_receivers, "parameter.function_positions", "{parameter.function_position}")
    def test_a_call_that_passes_the_new_name_to_a_function_with_a_stub(self):
        """Test that a new name is refused where a call passes it, and the server finds the function in a stub."""
        source, stub = "def target({0}, **rest):\n    pass\n", DEFINING_MODULE.with_suffix(".pyi")
        sources = {DEFINING_MODULE: source, stub: source.format("old"), USING_MODULE: "target(1, new=2)\n"}
        self.defined = {Position(path=USING_MODULE, line=0, column=0): [Position(path=stub, line=0, column=4)]}
        self.assertEqual(self.run_rename("target.old", "new", sources), 1)
        self.assertIn("calls of pkg.mod.target pass new already", self.reported)

    @kills.force_false(_overrides, "parameter.is_of_constructor", case="__init__")
    @kills.replace(_receivers, "set(server.overrides(position))", "{position}", case="__init__")
    @kills.delete(Parameter.called, '.removesuffix(".__new__")', case="__new__")
    def test_the_constructor_of_a_subclass_keeps_its_parameter(self):
        """Test that a subclass with a constructor of its own keeps it, and a call of it does not stop the rename."""
        for constructor in ("__init__", "__new__"):
            with self.subTest(constructor):
                base = f"class Base:\n    def {constructor}(self, {{0}}, **rest):\n        pass\n"
                sub_classes = (
                    f"class Sub(Base):\n    def {constructor}(self, old, **rest):\n        pass\n"
                    "class Deeper(Sub):\n    pass\nSub(1, new=2)\nDeeper(1, new=2)\n"
                )
                sources = {DEFINING_MODULE: base, USING_MODULE: sub_classes}
                in_base = Position(path=DEFINING_MODULE, line=0, column=6)
                in_sub, deeper = (Position(path=USING_MODULE, line=line, column=6) for line in (0, 3))
                self.overridden = {in_base: [in_base, in_sub, deeper], in_sub: [in_sub, deeper]}
                self.defined = {
                    Position(path=USING_MODULE, line=5, column=0): [in_sub],
                    Position(path=USING_MODULE, line=6, column=0): [deeper],
                }
                self.assertEqual(self.run_rename(f"Base.{constructor}.old", "new", sources, _METHODS), 0)
                self.assertEqual(self.files, {**sources, DEFINING_MODULE: base.format("new")})
                self.assertEqual(self.written, "")

    @kills.replace(_names_in, "get_identifiers()", "get_parameters()", case="a local of an overloaded function")
    @kills.replace(_names_in, "get_identifiers()", "get_locals()", case="a global")
    @kills.delete(_names_in, ".union(*map(_names_in, scope.get_children()))", case="a nested function")
    @kills.delete(_names_in, ", symtable.SymbolTableType.CLASS", case="a nested class")
    def test_a_new_name_that_the_function_uses(self):
        """Test that a new name is refused where the function of the parameter uses it, whatever for."""
        for case, source in {
            "a local of an overloaded function": (
                "@overload\ndef target(old: int): ...\ndef target({0}):\n    new = 1\n"
            ),
            "a global": "def target({0}):\n    return new\n",
            "a nested function": "def target({0}):\n    def nested():\n        return new\n",
            "a nested class": "def target({0}):\n    class Nested:\n        value = new\n",
        }.items():
            with self.subTest(case):
                self.assertEqual(self.run_rename("target.old", "new", {DEFINING_MODULE: source}), 1)
                self.assertEqual(self.reported, "Error: pkg.mod.target uses the name new already\n")
                self.assertEqual(self.files, {DEFINING_MODULE: source.format("old")})

    def test_a_new_name_that_the_function_does_not_use(self):
        """Test that a method without overrides can hold the new name as an attribute, a keyword, or in a default."""
        method = Position(path=DEFINING_MODULE, line=1, column=8)
        source = (
            "class Base:\n    def target(self, {0}=new, key=lambda new: new):\n        return other({0}.new, new=1)\n"
        )
        self.assertEqual(self.run_rename("Base.target.old", "new", {DEFINING_MODULE: source}, [method]), 0)
        self.assertEqual(self.files, {DEFINING_MODULE: source.format("new")})

    @kills.replace(_receivers, "functions | subclasses", "subclasses", case="the constructor itself")
    @kills.append(_receivers, "server.overrides(class_position)", "[1:]", case="a class")
    @kills.append(_receivers, "server.overrides(class_position)", "[:1]", case="a subclass")
    def test_a_call_that_passes_the_new_name_to_a_constructor(self):
        """Test that a new name is refused where a call of it, its class, or a subclass passes it already."""
        base, subclass = (Position(path=DEFINING_MODULE, line=line, column=6) for line in (0, 3))
        init = "class Base:\n    def __init__(self, {0}, **rest):\n        pass\n"
        for case, (source, overrides, defined_at) in {
            "the constructor itself": (init, [base], Position(path=DEFINING_MODULE, line=1, column=8)),
            "a class": (init, [base], base),
            "a subclass": (f"{init}class Sub(Base):\n    pass\n", [base, subclass], subclass),
        }.items():
            with self.subTest(case):
                sources = {DEFINING_MODULE: source, USING_MODULE: "mod.called(1, new=2)\n"}
                self.defined = {Position(path=USING_MODULE, line=0, column=4): [defined_at]}
                self.assertEqual(self.run_rename("Base.__init__.old", "new", sources, overrides), 1)
                self.assertEqual(
                    self.reported,
                    "Error: calls of pkg.mod.Base.__init__ pass new already:\n"
                    "src/pkg/user.py:1: mod.called(1, new=2)\n",
                )
                self.assertEqual(self.files, {path: source.format("old") for path, source in sources.items()})

    @kills.delete(_calls_passing_twice, "not set(keywords).isdisjoint(call.keywords(targets[0].name))\n        or ")
    def test_a_call_through_a_subclass_that_passes_the_new_name(self):
        """Test that a new name is refused where a call passes both names to an `__init__` that the class inherits."""
        source = "class Base:\n    def __init__(self, {0}, **rest):\n        pass\n"
        sources = {DEFINING_MODULE: source, USING_MODULE: "Sub({0}=1, new=2)\n"}
        self.assertEqual(self.run_rename("Base.__init__.old", "new", sources), 1)
        self.assertEqual(
            self.reported,
            "Error: calls of pkg.mod.Base.__init__ pass new already:\nsrc/pkg/user.py:1: Sub(old=1, new=2)\n",
        )

    @kills.delete(Parameter.allows_other_keywords, "self.is_keyword and ")
    def test_a_call_that_can_pass_the_new_name(self):
        """Test that a call that passes the new name does not stop the rename of a positional-only parameter."""
        sources = {DEFINING_MODULE: "def target({0}, /, **rest):\n    pass\n", USING_MODULE: "target(1, new=2)\n"}
        function = Position(path=DEFINING_MODULE, line=0, column=4)
        self.defined = {Position(path=USING_MODULE, line=0, column=0): [function]}
        self.assertEqual(self.run_rename("target.old", "new", sources), 0)
        self.assertEqual(self.files, {path: source.format("new") for path, source in sources.items()})

    @kills.delete(_calls_passing_twice, "call.called_at and ")
    def test_a_call_that_passes_the_function_and_the_new_name_is_listed(self):
        """Test that a call that only receives the function is listed, as the new name can be meant for either."""
        sources = {
            DEFINING_MODULE: "def target({0}, **rest):\n    pass\n",
            USING_MODULE: "sorted([], key=target, new=2)\nsorted([], new=3)\nmake()(new=4)\n",
        }
        self.assertEqual(self.run_rename("target.old", "new", sources), 0)
        self.assertEqual(
            self.written,
            "These lines held new already, so check that the renamed name does not clash with it:\n"
            "src/pkg/user.py:1: sorted([], key=target, new=2)\n",
        )
        self.assertNotIn(call(None), self.server.definitions.call_args_list)

    @kills.force_false(_rename_parameter, "set(server.definitions(place)) - defined")
    def test_a_call_that_can_reach_another_function(self):
        """Test that a rename is refused where a call passes the parameter to either of two functions."""
        sources = {
            DEFINING_MODULE: "class A:\n    def target(self, {0}):\n        pass\n",
            USING_MODULE: "def use(either: A | B):\n    either.target({0}=1)\n",
        }
        renamed = Position(path=DEFINING_MODULE, line=1, column=21)
        self.defined = {Position(path=USING_MODULE, line=1, column=18): [renamed, dataclasses.replace(renamed, line=9)]}
        self.assertEqual(self.run_rename("target.old", "new", sources), 1)
        self.assertEqual(
            self.reported,
            "Error: calls of pkg.mod.A.target can reach another function, which would keep the name old:\n"
            "src/pkg/user.py:2: either.target(old=1)\n",
        )
        self.assertEqual(self.files, {path: source.format("old") for path, source in sources.items()})

    @kills.force_false(Call.holding, 'call.node.func.id == "dict"', case="a function")
    @kills.force_true(Call.holding, 'call.node.func.id == "dict"', case="a function")
    @kills.delete(Parameter.is_keyword, "*arguments.kwonlyargs", case="a keyword-only parameter")
    @kills.replace(_calls_holding_old, "parameter.called", "parameter.function", case="a class")
    def test_the_calls_that_may_pass_the_parameter_are_listed(self):
        """Test that each call that mentions the function and still holds the old name as a keyword or a string is."""
        user = (
            "target({0}=1)\npartial(mod.target, old=2)\nthing.target(\n    1,\n    old=3,\n)\n"
            "Thread(target=target, kwargs={{'old': 4}})\nother(old=5)\ntarget(old)\ntarget('an old one')\n"
            "Thread(target=target, kwargs=dict(old=6))\ntarget(other(old=7))\n"
        )
        for case, (name, source) in {
            "a function": ("target.old", "def target({0}):\n    pass\n"),
            "a keyword-only parameter": ("target.old", "def target(*, {0}):\n    pass\n"),
            "a class": ("target.__init__.old", "class target:\n    def __init__(self, {0}):\n        pass\n"),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.run_rename(name, "new", {DEFINING_MODULE: source, USING_MODULE: user}), 0)
                self.assert_holding_old(
                    "src/pkg/user.py:2: partial(mod.target, old=2)",
                    "src/pkg/user.py:5: old=3,",
                    "src/pkg/user.py:7: Thread(target=target, kwargs={'old': 4})",
                    "src/pkg/user.py:11: Thread(target=target, kwargs=dict(old=6))",
                )

    def test_a_line_that_is_edited_and_listed(self):
        """Test that a line that still holds the old name beside the new one is listed as the rename leaves it."""
        source = "def target({0}): return other(target, old={0})\n"
        self.assertEqual(self.run_rename("target.old", "new", {DEFINING_MODULE: source}), 0)
        self.assert_holding_old("src/pkg/mod.py:1: def target(new): return other(target, old=new)")

    @kills.force_false(_calls_holding_old, "not parameter.is_keyword")
    def test_a_call_that_does_not_pass_the_parameter_is_not_listed(self):
        """Test that a keyword of the old name is not listed where no call can pass the parameter by its name."""
        sources = {DEFINING_MODULE: "def target({0}, /, **rest):\n    pass\n", USING_MODULE: "target(1, old=2)\n"}
        self.assertEqual(self.run_rename("target.old", "new", sources), 0)
        self.assertEqual(self.written, "")

    def test_the_docstring_that_holds_the_old_name_is_listed(self):
        """Test that each line of the function's docstring that holds the old name is listed, but for a longer word."""
        source = (
            'def target({0}):\n    """Return the old value of old.\n\n    A bold one.\n    Or else `old`.\n    """\n'
            '    return "old"\n'
        )
        self.assertEqual(self.run_rename("target.old", "new", {DEFINING_MODULE: source}), 0)
        self.assert_holding_old('src/pkg/mod.py:2: """Return the old value of old.', "src/pkg/mod.py:5: Or else `old`.")

    @kills.delete(parameters, "*earlier.overloads, ")
    def test_the_other_signatures_of_an_overloaded_function_are_listed(self):
        """Test that the overloads of a function, which the server renames apart from it, are listed."""
        source = (
            "@overload\ndef target(old: int) -> int: ...\n@overload\ndef target(old: str) -> str: ...\n"
            "def target({0}):\n    return {0}\n"
        )
        self.assertEqual(self.run_rename("target.old", "new", {DEFINING_MODULE: source}), 0)
        self.assert_holding_old(
            "src/pkg/mod.py:2: def target(old: int) -> int: ...", "src/pkg/mod.py:4: def target(old: str) -> str: ..."
        )

    @kills.force_true(Parameter._decorator_mentions, "self._word.search(node.value)")
    def test_the_decorator_that_holds_the_old_name_is_listed(self):
        """Test that a string in a decorator of the function is listed where it holds the old name."""
        source = "@use('old,bold')\n@use('bold')\ndef target({0}, bold):\n    pass\n"
        self.assertEqual(self.run_rename("target.old", "new", {DEFINING_MODULE: source}), 0)
        self.assert_holding_old("src/pkg/mod.py:1: @use('old,bold')")

    def test_the_stub_that_holds_the_old_name_is_listed(self):
        """Test that the function is listed in the stub of its module, and another function of the stub is not."""
        sources = {
            DEFINING_MODULE: "def target({0}):\n    pass\n",
            DEFINING_MODULE.with_suffix(".pyi"): "def target(old: int) -> int: ...\ndef other(old: int) -> int: ...\n",
        }
        self.assertEqual(self.run_rename("target.old", "new", sources), 0)
        self.assert_holding_old("src/pkg/mod.pyi:1: def target(old: int) -> int: ...")


def _places(path: Path, source: str) -> list[Position]:
    """Return where the source, filled in with the old name, holds that name."""
    places = []
    for number, line in enumerate(source.split("\n")):
        before, *others = line.split("{0}")
        for other in others:
            places.append(Position(path=path, line=number, column=len(before)))
            before = f"{before}old{other}"
    return places


def _reached(definition: Position, places: Sequence[Position], overrides: Sequence[Position]) -> list[Position]:
    """Return the places the server renames with the definition, which leave out the other overrides of a method."""
    return [place for place in places if place == definition or place not in overrides]


class SearchedFilesTest(unittest.TestCase):
    """Unit tests for the files searched for the old name."""

    @kills.replace(_matching_lines, "continue", "break")
    def test_a_file_that_is_not_text_is_skipped(self):
        """Test that an image is skipped, and the files after it are searched."""
        logo = Path("docs/logo.png")
        with repository({logo: "", DEFINING_MODULE: "snippet('old_name')\n"}) as files:
            files.read_errors[logo] = UnicodeDecodeError("utf-8", b"\x89PNG", 0, 1, "invalid start byte")
            self.assertEqual(_lines_holding("old_name", set()), ["src/pkg/mod.py:1: snippet('old_name')"])

    @kills.delete_statement(_matching_lines, 'matching_lines.append(f"{path}: not searched: {error.strerror}")')
    def test_a_file_that_cannot_be_read_is_listed(self):
        """Test that a file that cannot be read is listed, saying why, and the files after it are searched."""
        locked = Path("docs/locked.md")
        with repository({locked: "", DEFINING_MODULE: "snippet('old_name')\n"}) as files:
            files.read_errors[locked] = PermissionError(13, "Permission denied", str(locked))
            self.assertEqual(
                _lines_holding("old_name", set()),
                ["docs/locked.md: not searched: Permission denied", "src/pkg/mod.py:1: snippet('old_name')"],
            )
