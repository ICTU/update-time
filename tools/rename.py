"""Rename a name everywhere this repository uses it, as the type checker's language server finds its usages."""

import re
import subprocess  # nosec
import sys
from contextlib import suppress
from keyword import iskeyword
from operator import attrgetter
from pathlib import Path
lazy from collections.abc import Collection, Iterable

from .definitions import UnresolvedNameError, definitions, module_name, qualified_name
from .language_server import LanguageServerError, Position, language_server


def main() -> int:
    """Rename the name given on the command line to the new one, and list the lines to read afterwards."""
    name, new = sys.argv[1:]
    try:
        lines_to_read = _rename(name, new)
    except (UnresolvedNameError, LanguageServerError, _RefusedRenameError, OSError) as error:
        sys.stderr.write(f"Error: {error}\n")
        return 1
    for heading, lines in lines_to_read.items():
        if lines:
            sys.stdout.writelines(f"{line}\n" for line in (heading, *lines))
    return 0


def _rename(name: str, new: str) -> dict[str, list[str]]:
    """Write the new name wherever the name is used, and return the lines to read, by the heading that says why."""
    if not new.isidentifier() or iskeyword(new):
        complaint = f"{new} is not a name Python accepts"
        raise _RefusedRenameError(complaint)
    positions = definitions()
    qualified = qualified_name(name, positions)
    owner, _, old = qualified.rpartition(".")
    namesakes = {position: other for other, position in positions.items() if other.endswith(f".{old}")}
    is_member = owner in positions
    with language_server() as server:
        # Of a class, the server gives the subclasses instead of overrides:
        overrides = server.overrides(positions[qualified]) if is_member else []
        targets = dict.fromkeys([positions[qualified], *(place for place in overrides if place in namesakes)])
        # Two targets can share a place, such as a call on an object of either class, which is edited once:
        places = {place for target in targets for place in server.rename(target, new)}
    if not places:
        complaint = f"the language server renames {qualified} nowhere"
        raise _RefusedRenameError(complaint)
    scopes = {namesakes[target].rpartition(".")[0] for target in targets}
    if not is_member:
        scopes |= {module_name(place.path) for place in places}
    if clashes := sorted(positions.keys() & {f"{scope}.{new}" for scope in scopes}):
        complaint = f"{', '.join(clashes)} is defined already"
        raise _RefusedRenameError(complaint)
    # A variable does not clash with an attribute or a method of the same name:
    clashing = (
        [] if is_member else _matching_lines(re.compile(rf"(?<!\.)\b{new}\b"), sorted({place.path for place in places}))
    )
    _write(places, old, new)
    return {
        f"These lines still hold {old}, so change the ones that mean the renamed name:": _lines_holding(
            old, namesakes.keys() - places
        ),
        f"These lines held {new} already, so check that the renamed name does not clash with it:": clashing,
    }


def _write(places: Iterable[Position], old: str, new: str) -> None:
    """Write the new name over the old one at the places, in every file or, where a write fails, in none."""
    # From the last place on a line to the first, so a replacement leaves the columns before it as they are:
    places = sorted(places, key=attrgetter("path", "line", "column"), reverse=True)
    texts = {place.path: place.path.read_text() for place in places}
    lines = {path: text.split("\n") for path, text in texts.items()}
    for place in places:
        line = lines[place.path][place.line]
        lines[place.path][place.line] = f"{line[: place.column]}{new}{line[place.column + len(old) :]}"
    try:
        for path in texts:
            path.write_text("\n".join(lines[path]))
    except OSError:
        for path, text in texts.items():
            with suppress(OSError):
                path.write_text(text)
        raise


def _lines_holding(name: str, namesakes: Collection[Position]) -> list[str]:
    """Return each line that may mean the name where the language server cannot tell, and each namesake's line.

    The server cannot tell for an object of an unknown type, and it does not read strings and prose. Where the name
    can be an ordinary word, a line that holds the word alone does not count.
    """
    word = re.escape(name)
    is_ordinary_word = name.islower() and "_" not in name
    meaning = re.compile(rf"\.{word}\b|\b{word}[(=]|([\"'`]){word}\1" if is_ordinary_word else rf"\b{word}\b")
    return _matching_lines(meaning, _searched_files(), {(place.path, place.line) for place in namesakes})


def _matching_lines(
    pattern: re.Pattern[str], paths: Iterable[Path], defining: Collection[tuple[Path, int]] = ()
) -> list[str]:
    """Return each line of the files that the pattern matches or that is a defining one, after its file and number."""
    matching_lines = []
    for path in paths:
        try:
            lines = path.read_text().splitlines()
        except FileNotFoundError:  # Git lists a file until its deletion is staged
            continue
        matching_lines += [
            f"{path}:{number + 1}: {line.strip()}"
            for number, line in enumerate(lines)
            if (path, number) in defining or pattern.search(line)
        ]
    return matching_lines


def _searched_files() -> list[Path]:
    """Return the code and the documentation that can hold a name, but for what git ignores."""
    listing = ("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    patterns = ("*.py", "*.in", "docs/*.md", ".claude/*.md", "justfile")
    listed = subprocess.run((*listing, *patterns), check=True, capture_output=True, text=True)  # noqa: S603 # nosec
    return [Path(name) for name in listed.stdout.split("\0") if name]


class _RefusedRenameError(Exception):
    """A rename that would change nothing, or would break the code."""


if __name__ == "__main__":
    sys.exit(main())
