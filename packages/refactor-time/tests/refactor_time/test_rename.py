"""Unit tests for renaming a name everywhere the repository uses it."""

import unittest
from pathlib import Path
from typing import Final, override
from unittest.mock import Mock, call
lazy from collections.abc import Callable, Mapping, Sequence

from mutation_time.mutation import kills

from refactor_time.__main__ import main
from refactor_time.language_server import LanguageServerError, Position
from refactor_time.rename import _lines_holding, _matching_lines, _members_called, _write, rename

from .fake_repository import DEFINING_MODULE, USING_MODULE, answering_server, repository, run

_FUNCTION: Final[dict[Path, str]] = {
    DEFINING_MODULE: "def {0}():\n    pass\n",
    USING_MODULE: "from pkg.mod import {0}, other\n\nother({0}(), {0}())\n",
}


class RenameTest(unittest.TestCase):
    """Unit tests for the rename the command line asks for."""

    @override
    def setUp(self) -> None:
        """Start each test with every file writable."""
        self.write_errors: dict[Path, Exception] = {}
        self.failing_writes: list[OSError] = []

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
        self.server = Mock(rename=renamed, overrides=Mock(return_value=list(overrides)))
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
        rename,
        " if place in namesakes",
        raises="KeyError: Position(path=PosixPath('src/pkg/user.py'), line=8, column=12)",
    )
    @kills.replace(
        rename,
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
        method, override = (Position(path=path, line=1, column=8) for path in sources)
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
        self.assertEqual(
            self.written,
            "These lines still hold old, so change the ones that mean the renamed name:\n"
            "src/pkg/user.py:4: old: int = new()\n"
            "src/pkg/user.py:8: thing.old\n"
            "src/pkg/user.py:9: replace(thing, old=2)\n"
            "src/pkg/user.py:10: patch('old')\n"
            "src/pkg/user.py:11: snippet('if old(')\n"
            "docs/names.md:2: See `old` or `mod.old`.\n",
        )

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
    @kills.force_false(rename, "not places", case="no rename")
    @kills.delete(rename, "not new.isidentifier() or ", case="not an identifier")
    @kills.delete(rename, " or iskeyword(new)", case="a keyword")
    def test_a_rename_that_is_not_possible(self):
        """Test that a rename that is not possible is reported, saying why, and writes nothing."""
        source = _FUNCTION[DEFINING_MODULE]
        sources = {DEFINING_MODULE: source}
        failure = LanguageServerError("the language server stopped answering")
        for case, (old, new, answer, reason) in {
            "an unknown name": ("missing", "new", None, "nothing defines missing"),
            "a failing server": ("pkg.mod.old", "new", failure, "the language server stopped answering"),
            "no rename": ("pkg.mod.old", "new", lambda *_: [], "the language server renames pkg.mod.old nowhere"),
            "not an identifier": ("pkg.mod.old", "1st", None, "1st is not a name Python accepts"),
            "a keyword": ("pkg.mod.old", "class", None, "class is not a name Python accepts"),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.run_rename(old, new, sources, answer=answer), 1)
                self.assertIn(f"Error: {reason}", self.reported)
                self.assertEqual(self.files, {DEFINING_MODULE: source.format("old")})

    @kills.replace(rename, 'namesakes[target].rpartition(".")[0] for target in targets', "owner", case="a subclass")
    @kills.force_false(rename, "not is_member", case="a module")
    @kills.delete(rename, '.with_suffix(".py")', case="a stub")
    def test_a_new_name_defined_where_an_edit_lands(self):
        """Test that a new name is refused where a subclass with an override or an edited module or stub defines it."""
        method = "    def {0}(self):\n        pass\n"
        sub_class = f"class Sub(Base):\n{method}\n    def new(self):\n        pass\n"
        overrides = [Position(path=path, line=1, column=8) for path in (DEFINING_MODULE, USING_MODULE)]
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
                self.assertEqual(self.run_rename(old, "new", sources, overrides if case == "a subclass" else ()), 1)
                self.assertEqual(self.reported, f"Error: {reason}\n")
                self.assertEqual(self.files, {path: source.format("old") for path, source in sources.items()})

    @kills.delete(rename, r"(?<!\.)")
    @kills.replace(rename, "sorted({place.path for place in places})", "listed_files()")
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
    @kills.replace(rename, "lines_at(_members_called(new, positions))", "[]")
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

    @kills.replace(rename, "if is_class", "if not is_member")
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
