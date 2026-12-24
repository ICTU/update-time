"""Unit tests for renaming a name everywhere the repository uses it."""

import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Final, override
from unittest.mock import Mock, call, patch
lazy from collections.abc import Callable, Mapping, Sequence

from mutation_time.mutation import kills
from tools.language_server import LanguageServerError, Position
from tools.rename import _lines_holding, _matching_lines, _rename, _searched_files, _write, main

from .fake_repository import DEFINING_MODULE, USING_MODULE, answering_server, repository

_FUNCTION: Final[dict[Path, str]] = {
    DEFINING_MODULE: "def {0}():\n    pass\n",
    USING_MODULE: "from pkg.mod import {0}, other\n\nother({0}(), {0}())\n",
}


class MainTest(unittest.TestCase):
    """Unit tests for the rename the command line asks for."""

    @override
    def setUp(self) -> None:
        """Start each test with every file writable."""
        self.write_errors: dict[Path, Exception] = {}

    def test_every_place_the_server_names_gets_the_new_name(self):
        """Test that the new name is written at every place, in each file, also where a line holds several."""
        self.assertEqual(self.rename("pkg.mod.old", "longer", _FUNCTION), 0)
        self.assertEqual(self.files, {path: source.format("longer") for path, source in _FUNCTION.items()})
        self.assertEqual(self.written.getvalue(), "")
        self.server.rename.assert_called_once_with(Position(path=DEFINING_MODULE, line=0, column=4), "longer")

    def rename(
        self,
        old: str,
        new: str,
        sources: Mapping[Path, str],
        overrides: Sequence[Position] = (),
        answer: Exception | Callable[..., list] | None = None,
    ) -> int:
        """Rename the name over the sources, with a server that answers as given, or with each place left open."""
        self.written, self.reported = io.StringIO(), io.StringIO()
        places = [place for path, source in sources.items() for place in _places(path, source)]
        renamed = Mock(side_effect=answer or (lambda definition, _: _reached(definition, places, overrides)))
        self.server = Mock(rename=renamed, overrides=Mock(return_value=list(overrides)))
        with (
            patch.object(sys, "argv", ["rename.py", old, new]),
            repository({path: source.format("old") for path, source in sources.items()}) as self.files,
            patch("tools.rename._searched_files", Mock(return_value=[Path("src/gone.py"), *sources])),
            answering_server("rename", self.server),
            redirect_stdout(self.written),
            redirect_stderr(self.reported),
        ):
            self.files.write_errors = self.write_errors
            return main()

    @kills.delete(
        _rename,
        " if place in namesakes",
        raises="KeyError: Position(path=PosixPath('src/pkg/user.py'), line=0, column=6)",
    )
    @kills.replace(
        _rename,
        "{place for target in targets for place in server.rename(target, new)}",
        "[place for target in targets for place in server.rename(target, new)]",
    )
    def test_an_override_gets_the_new_name(self):
        """Test that an override is renamed, and a call that reaches either method once, but not the subclass."""
        base, subclass = (
            "class Base:\n    def {0}(self):\n        pass\n",
            "class Sub(Base):\n    def {0}(self):\n        pass\n\ndef use(one: Base | Sub):\n    one.{0}()\n",
        )
        sources = {DEFINING_MODULE: base, USING_MODULE: subclass}
        method, override = (Position(path=path, line=1, column=8) for path in sources)
        subclass_name = Position(path=USING_MODULE, line=0, column=6)
        self.assertEqual(self.rename("Base.old", "longer", sources, overrides=[method, override, subclass_name]), 0)
        self.assertEqual(self.files, {path: source.format("longer") for path, source in sources.items()})
        self.assertEqual(self.server.rename.call_args_list, [call(method, "longer"), call(override, "longer")])

    @kills.delete(_matching_lines, "(path, number) in defining or ")
    @kills.replace(_lines_holding, r"\b{word}[(=]", r"\b{word}\b")
    def test_what_still_holds_the_old_name_is_listed(self):
        """Test that each line that may still mean the old name is listed, and one that holds just the word is not."""
        user = (
            "from pkg.mod import {0}\n\nclass Other:\n    old: int = {0}()\n\ndef use(thing):\n    old = 1\n"
            "    thing.old\n    replace(thing, old=2)\n    patch('old')\n    snippet('if old(')\n    older(old)\n"
        )
        prose = "The old name.\nSee `old` or `mod.old`.\nThis `old one` and .older too.\n"
        sources = {DEFINING_MODULE: _FUNCTION[DEFINING_MODULE], USING_MODULE: user, Path("docs/names.md"): prose}
        self.assertEqual(self.rename("pkg.mod.old", "new", sources), 0)
        self.assertEqual(
            self.written.getvalue(),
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
        raises="tools.definitions.UnresolvedNameError: nothing defines missing; check the spelling",
        case="an unknown name",
    )
    @kills.delete(
        main,
        "LanguageServerError, ",
        raises="tools.language_server.LanguageServerError: the language server stopped answering",
        case="a failing server",
    )
    @kills.force_false(_rename, "not places", case="nothing to rename")
    @kills.delete(_rename, "not new.isidentifier() or ", case="not an identifier")
    @kills.delete(_rename, " or iskeyword(new)", case="a keyword")
    def test_a_rename_that_is_not_possible(self):
        """Test that a rename that is not possible is reported, saying why, and writes nothing."""
        source = _FUNCTION[DEFINING_MODULE]
        sources = {DEFINING_MODULE: source}
        failure = LanguageServerError("the language server stopped answering")
        cases = {
            "an unknown name": ("missing", "new", None, "nothing defines missing"),
            "a failing server": ("pkg.mod.old", "new", failure, "the language server stopped answering"),
            "nothing to rename": (
                "pkg.mod.old",
                "new",
                lambda *_: [],
                "the language server renames pkg.mod.old nowhere",
            ),
            "not an identifier": ("pkg.mod.old", "1st", None, "1st is not a name Python accepts"),
            "a keyword": ("pkg.mod.old", "class", None, "class is not a name Python accepts"),
        }
        for case, (old, new, answer, reason) in cases.items():
            with self.subTest(case):
                self.assertEqual(self.rename(old, new, sources, answer=answer), 1)
                self.assertIn(f"Error: {reason}", self.reported.getvalue())
                self.assertEqual(self.files, {DEFINING_MODULE: source.format("old")})

    @kills.replace(_rename, 'namesakes[target].rpartition(".")[0] for target in targets', "owner", case="a subclass")
    @kills.force_false(_rename, "not is_member", case="a module")
    def test_a_new_name_defined_where_an_edit_lands(self):
        """Test that a new name is refused where a subclass with an override defines it, or a module using the name."""
        method = "    def {0}(self):\n        pass\n"
        sub_class = f"class Sub(Base):\n{method}\n    def new(self):\n        pass\n"
        cases = {
            "a subclass": ("Base.old", f"class Base:\n{method}", sub_class, "pkg.user.Sub.new is defined already"),
            "a module": (
                "pkg.mod.old",
                _FUNCTION[DEFINING_MODULE],
                "from pkg.mod import {0}\n\ndef new():\n    {0}()\n",
                "pkg.user.new is defined already",
            ),
        }
        overrides = [Position(path=path, line=1, column=8) for path in (DEFINING_MODULE, USING_MODULE)]
        for case, (old, defining, using, reason) in cases.items():
            with self.subTest(case):
                sources = {DEFINING_MODULE: defining, USING_MODULE: using}
                self.assertEqual(self.rename(old, "new", sources, overrides if case == "a subclass" else ()), 1)
                self.assertEqual(self.reported.getvalue(), f"Error: {reason}\n")
                self.assertEqual(self.files, {path: source.format("old") for path, source in sources.items()})

    @kills.delete(_rename, r"(?<!\.)")
    @kills.replace(_rename, "sorted({place.path for place in places})", "_searched_files()")
    def test_lines_that_held_the_new_name_are_listed(self):
        """Test that each line of an edited file that held the new name is listed, but for an attribute of that name."""
        user = "from pkg.mod import {0}\nfrom other import new\n\ndef use(thing):\n    new = 1\n    {0}(thing.new)\n"
        sources = {
            DEFINING_MODULE: _FUNCTION[DEFINING_MODULE],
            USING_MODULE: user,
            Path("src/pkg/rest.py"): "new = 1\n",
        }
        self.assertEqual(self.rename("pkg.mod.old", "new", sources), 0)
        self.assertEqual(
            self.written.getvalue(),
            "These lines held new already, so check that the renamed name does not clash with it:\n"
            "src/pkg/user.py:2: from other import new\n"
            "src/pkg/user.py:5: new = 1\n",
        )

    @kills.delete(_rename, "[] if is_member else ")
    def test_a_member_does_not_clash_with_a_variable(self):
        """Test that the lines that held the new name are not listed for a renamed method."""
        source = "class Base:\n    def {0}(self):\n        pass\n\ndef use(one: Base):\n    new = one.{0}()\n"
        self.assertEqual(self.rename("Base.old", "new", {DEFINING_MODULE: source}), 0)
        self.assertEqual(self.files, {DEFINING_MODULE: source.format("new")})
        self.assertEqual(self.written.getvalue(), "")

    @kills.delete(_rename, " if is_member else []")
    def test_a_subclass_of_the_same_name_keeps_its_name(self):
        """Test that a subclass that shares the name of the renamed class is listed instead of renamed."""
        sources = {DEFINING_MODULE: "class {0}:\n    pass\n", USING_MODULE: "class old(mod.{0}):\n    pass\n"}
        definition, subclass = (Position(path=path, line=0, column=6) for path in sources)
        self.assertEqual(self.rename("pkg.mod.old", "new", sources, [definition, subclass]), 0)
        self.server.rename.assert_called_once_with(definition, "new")
        self.assertIn("src/pkg/user.py:1: class old(mod.new):", self.written.getvalue())

    @kills.replace(_write, "path.write_text(text)", "break")
    def test_a_failed_write_leaves_every_file_as_it_was(self):
        """Test that a file that cannot be written is reported, and the files written before it are restored."""
        self.write_errors = {DEFINING_MODULE: PermissionError(13, "Permission denied", str(DEFINING_MODULE))}
        self.assertEqual(self.rename("pkg.mod.old", "new", _FUNCTION), 1)
        self.assertEqual(self.reported.getvalue(), f"Error: [Errno 13] Permission denied: '{DEFINING_MODULE}'\n")
        self.assertEqual(self.files.written_paths, [USING_MODULE, USING_MODULE])
        self.assertEqual(self.files, {path: source.format("old") for path, source in _FUNCTION.items()})

    @kills.delete(_lines_holding, ' and "_" not in name', case="_old")
    @kills.delete(_lines_holding, "name.islower() and ", case="OLD")
    def test_the_word_alone_is_listed_for_a_name_that_is_not_an_ordinary_word(self):
        """Test that a line that holds the bare name is listed where the name has an underscore or a capital."""
        for name in ("_old", "OLD"):
            files = {DEFINING_MODULE: f"snippet('if {name}:')\nsnippet('if {name}er:')\n"}
            with (
                self.subTest(name),
                repository(files),
                patch("tools.rename._searched_files", Mock(return_value=list(files))),
            ):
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

    def test_the_files_git_does_not_ignore_are_searched(self):
        """Test that git lists the files, those not added yet included, and those it ignores left out."""
        with patch("subprocess.run", Mock(return_value=Mock(stdout="src/pkg/mod.py\0docs/README.md.in\0"))) as run:
            self.assertEqual(_searched_files(), [DEFINING_MODULE, Path("docs/README.md.in")])
        self.assertLessEqual({"--cached", "--others", "--exclude-standard", "justfile"}, set(run.call_args.args[0]))
