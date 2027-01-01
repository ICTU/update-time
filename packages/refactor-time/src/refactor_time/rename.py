"""Rename a name everywhere this repository uses it, as the type checker's language server finds its usages."""

import re
from contextlib import suppress
from keyword import iskeyword
from operator import attrgetter
from typing import Final
lazy from collections.abc import Collection, Iterable
lazy from pathlib import Path

from .definitions import definitions, module_names, qualified_name
from .files import listed_files, text_lines
from .language_server import Position, language_server
from .usages import lines_at

# What the help of the subcommand says.
RENAME_EXPLANATION: Final[str] = """\
Rename OLD to NEW at its definition and at every usage, as ty's language server finds them. Give NEW without a module
or class. OLD is spelled as for the usages, in full or as the end of a qualified name:

    refactor-time rename Class.old_name new_name

The overrides of a method are renamed with it. To rename an override together with the method it overrides, name the
method of the base class. An override in a class inside a function keeps its name, and is listed.

The run then lists the lines that may still mean OLD, for you to read and change where they do. Those are strings,
docstrings, comments, the files that are not Python, the attributes of an object whose type ty does not know, a field
named in a call such as dataclasses.replace, and other definitions called OLD. Where OLD can be an ordinary word, such
as close, the list leaves out the lines that hold it as a word alone. A file that the run cannot read is listed too.

The run fails and changes nothing where OLD does not name one definition, or where NEW is not a valid name. It also
fails where NEW is defined already: for a member, in a class that defines OLD, and otherwise in a module that the rename
edits. An import or a local called NEW does not stop the run. Where OLD is not a member of a class, the run lists the
lines of the edited files that held NEW before the rename, for you to check that the names do not clash. Where OLD is a
member, the run lists the members called NEW of other classes, since one in a base class or a subclass does clash.
"""


def rename(name: str, new: str) -> list[str]:
    """Write the new name wherever the name is used, and return the lines to read, under headings that say why."""
    if not new.isidentifier() or iskeyword(new):
        complaint = f"{new} is not a name Python accepts"
        raise RefusedRenameError(complaint)
    positions = definitions()
    qualified = qualified_name(name, positions)
    owner, _, old = qualified.rpartition(".")
    namesakes = {position: other for other, position in positions.items() if other.endswith(f".{old}")}
    definition, is_member = positions[qualified], owner in positions
    is_class = text_lines(definition.path.read_text())[definition.line][: definition.column].rstrip().endswith("class")
    with language_server() as server:
        # Of a class, the server gives the subclasses instead of overrides:
        overrides = [] if is_class else server.overrides(definition)
        targets = dict.fromkeys([definition, *(place for place in overrides if place in namesakes)])
        # Two targets can share a place, such as a call on an object of either class, which is edited once:
        places = {place for target in targets for place in server.rename(target, new)}
    if not places:
        complaint = f"the language server renames {qualified} nowhere"
        raise RefusedRenameError(complaint)
    scopes = {namesakes[target].rpartition(".")[0] for target in targets}
    if not is_member:
        edited = {place.path.with_suffix(".py") for place in places}  # An edit can land in the stub of a module
        scopes |= {module for file, module in module_names().items() if file in edited}
    if clashes := sorted(positions.keys() & {f"{scope}.{new}" for scope in scopes}):
        complaint = f"{', '.join(clashes)} is defined already"
        raise RefusedRenameError(complaint)
    # A variable does not clash with an attribute or a method of the same name, but a member of a related class does:
    clashing = (
        lines_at(_members_called(new, positions))
        if is_member
        else _matching_lines(re.compile(rf"(?<!\.)\b{new}\b"), sorted({place.path for place in places}))
    )
    _write(places, old, new)
    lines_to_read = {
        f"These lines still hold {old}, so change the ones that mean the renamed name:": _lines_holding(
            old, namesakes.keys() - places
        ),
        f"These lines held {new} already, so check that the renamed name does not clash with it:": clashing,
    }
    return [line for heading, lines in lines_to_read.items() if lines for line in (heading, *lines)]


class RefusedRenameError(Exception):
    """A rename that would change nothing, or would break the code."""


def _members_called(name: str, defined: dict[str, Position]) -> list[Position]:
    """Return the position of each member called the name, whichever class defines it."""
    return [defined[owner_name] for owner in defined if (owner_name := f"{owner}.{name}") in defined]


def _matching_lines(
    pattern: re.Pattern[str], paths: Iterable[Path], defining: Collection[tuple[Path, int]] = ()
) -> list[str]:
    """Return each line of the files that the pattern matches or that is a defining one, after its file and number.

    A file that cannot be read is in the list too, with the reason.
    """
    matching_lines = []
    for path in paths:
        try:
            lines = text_lines(path.read_text())
        except UnicodeDecodeError:  # The file is not text, but an image for example
            continue
        except OSError as error:
            matching_lines.append(f"{path}: not searched: {error.strerror}")
        else:
            matching_lines += [
                f"{path}:{number + 1}: {line.strip()}"
                for number, line in enumerate(lines)
                if (path, number) in defining or pattern.search(line)
            ]
    return matching_lines


def _write(places: Iterable[Position], old: str, new: str) -> None:
    """Write the new name over the old one at the places, in every file or, where a write fails, in none."""
    # From the last place on a line to the first, so a replacement leaves the columns before it as they are:
    places = sorted(places, key=attrgetter("path", "line", "column"), reverse=True)
    # Without a translation of the line endings, a file keeps its own:
    texts = {place.path: place.path.read_text(newline="") for place in places}
    lines = {path: text_lines(text) for path, text in texts.items()}
    for place in places:
        line = lines[place.path][place.line]
        lines[place.path][place.line] = f"{line[: place.column]}{new}{line[place.column + len(old) :]}"
    try:
        for path in texts:
            path.write_text("\n".join(lines[path]), newline="")
    except OSError:
        for path, text in texts.items():
            with suppress(OSError):
                path.write_text(text, newline="")
        raise


def _lines_holding(name: str, namesakes: Collection[Position]) -> list[str]:
    """Return each line that may mean the name where the language server cannot tell, and each namesake's line.

    The server cannot tell for an object of an unknown type, and it does not read strings and prose. Where the name
    can be an ordinary word, a line that holds the word alone does not count.
    """
    word = re.escape(name)
    is_ordinary_word = name.islower() and "_" not in name
    meaning = re.compile(rf"\.{word}\b|\b{word}[(=]|([\"'`]){word}\1" if is_ordinary_word else rf"\b{word}\b")
    return _matching_lines(meaning, listed_files(), {(place.path, place.line) for place in namesakes})
