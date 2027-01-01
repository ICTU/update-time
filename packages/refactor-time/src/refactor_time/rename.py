"""Rename a name everywhere this repository uses it, as the type checker's language server finds its usages."""

import re
from contextlib import suppress
from dataclasses import dataclass
from keyword import iskeyword
from typing import Final
lazy from collections.abc import Collection, Iterable
lazy from pathlib import Path

from .calls import Call, calls
from .definitions import definitions, qualified_name, source_files
from .files import listed_files, text_lines
from .language_server import LanguageServer, Position, language_server
from .parameters import Parameter, find_parameter, parameters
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

A parameter is renamed in its function and in the calls that pass it by keyword. Put the name of the function in front:

    refactor-time rename function.old_name new_name

The overrides of a method get the new name for their parameter OLD as well. To rename the parameter in an override
together with the method it overrides, name the method of the base class. The parameter of a constructor is renamed in
its own class alone, so the constructor of a subclass keeps its parameter.

The run fails and changes nothing where the function or an override uses NEW already. It also fails where a call passes
NEW to a variable keyword parameter such as **options. And it fails where a call can reach another function as well,
such as a call on an object that is of one class or another. An attribute called NEW does not stop the run.

The run then lists where OLD is still used by the docstring and the decorators of the function, by its other signatures
where it is overloaded, by its stub, and by the calls that mention the function by name. Ty does not rename the keyword
in a call of an overloaded function or of one decorated with @cache, in a call of functools.partial, or in a call on an
object of an unknown type. The list leaves out comments, the other strings in the function, and calls that use another
name for it, such as an alias. The run also lists the calls that pass both the function and a keyword called NEW.

For a method, the run also lists the parameter OLD of the other methods that it or an override overrides, such as one of
a second base class. Where a class is a protocol, it lists the methods of the same name in other classes, since ty does
not say which classes fit the protocol. And it lists the overrides that it does not rename and that you have to check.
Those are an assignment such as method = function, an override inside a function, an if, or a try, and one that takes
OLD with a parameter such as **options. Any other override that gives the parameter another name is left out.

The run misses an override in code that ty considers unreachable, such as one for another platform. It does not see
that a call passes NEW already where the call uses an alias of a class, or calls what another call returns.
"""


def rename(name: str, new: str) -> list[str]:
    """Write the new name wherever the name is used, and return the lines to read, under headings that say why."""
    if not new.isidentifier() or iskeyword(new):
        complaint = f"{new} is not a name Python accepts"
        raise RefusedRenameError(complaint)
    files = source_files()
    positions = definitions(files)
    known = parameters(files)
    if parameter := find_parameter(name, positions, known):
        return _rename_parameter(parameter, new, _Code(positions=positions, parameters=known, calls=calls(files)))
    modules = {file.path: file.module for file in files}
    return _rename_definition(qualified_name(name, positions), new, positions, modules)


class RefusedRenameError(Exception):
    """A rename that would change nothing, or would break the code."""


def _rename_parameter(parameter: Parameter, new: str, code: _Code) -> list[str]:
    """Write the new name wherever the parameter is used, and return the lines to read, under headings."""
    old = parameter.name
    with language_server() as server:
        overrides = _overrides(parameter, code, server)
        namesakes = [known for name in overrides.values() if (known := code.parameters.get(f"{name}.{old}"))]
        alike = [known for known in namesakes if known.is_variable_keyword == parameter.is_variable_keyword]
        targets = [parameter, *alike]
        places = {place for target in targets for place in server.rename(target.position, new)}
        keywords = sorted(places.intersection(place for call in code.calls for place in call.keywords(old)))
        defined = {target.position for target in targets}
        shared = [place for place in keywords if set(server.definitions(place)) - defined]
        passing = _calls_passing_twice(targets, new, keywords, code, server)
        overridden = _other_overridden(targets, code, server)
    _refuse_clashes(targets, new, passing, shared)
    _refuse_without_places(places, f"{parameter.function}.{old}")
    to_read = {place for target in targets for place in (*_calls_holding_old(target, code.calls), *target.mentions)}
    clashing = [place for target in targets for place in _calls_passing_both(target, new, code.calls)]
    unclear = _unclear_overrides(overrides, targets, code)
    _write(places, old, new)
    holding_old = sorted((to_read | overridden) - places)
    return _under_headings(old, lines_at(holding_old), new, lines_at(clashing), lines_at(unclear))


def _overrides(parameter: Parameter, code: _Code, server: LanguageServer) -> dict[Position, str | None]:
    """Return the qualified name of each override of the parameter's method, if it is a known one, by its position.

    An assignment, and a method in a class inside a function, are not known. A constructor has no overrides, as a call
    names its class.
    """
    if parameter.is_of_constructor:
        return {}
    names = {known.function_position: known.function for known in code.parameters.values()}
    return {
        place: names.get(place)
        for place in sorted(_method_and_overrides(parameter, server) - parameter.function_positions)
    }


def _method_and_overrides(parameter: Parameter, server: LanguageServer) -> set[Position]:
    """Return where the method of the parameter and its overrides are defined.

    For a method with a stub, the server gives the overrides at the stub alone.
    """
    return {place for method in parameter.function_positions for place in server.overrides(method)}


def _calls_passing_twice(
    targets: list[Parameter], new: str, keywords: Collection[Position], code: _Code, server: LanguageServer
) -> list[Position]:
    """Return where a call passes the new name already, to a renamed parameter's function that accepts any keyword."""
    accepting = [target for target in targets if target.allows_other_keywords]
    receivers = {place for target in accepting for place in _receivers(target, code, server)}
    return [
        place
        for call in (code.calls if accepting else ())
        for place in call.keywords(new)
        if not set(keywords).isdisjoint(call.keywords(targets[0].name))
        or (call.called_at and not receivers.isdisjoint(server.definitions(call.called_at)))
    ]


def _receivers(parameter: Parameter, code: _Code, server: LanguageServer) -> set[Position]:
    """Return where the function is defined that takes the parameter, and for a constructor each class that has it."""
    functions = parameter.function_positions
    if not parameter.is_of_constructor:
        return functions
    constructor = parameter.function.rpartition(".")[2]
    class_position = code.positions[parameter.called]
    subclasses = set(server.overrides(class_position))
    for name, position in code.positions.items():
        if position in subclasses - {class_position} and f"{name}.{constructor}" in code.positions:
            subclasses -= set(server.overrides(position))
    return functions | subclasses


def _other_overridden(targets: list[Parameter], code: _Code, server: LanguageServer) -> set[Position]:
    """Return where each method that a renamed one overrides writes the parameter, the renamed methods included.

    The server does not say which classes fit a protocol, so each method of the same name counts where either one is a
    method of a protocol.
    """
    if targets[0].is_of_constructor:
        return set()
    method_name = targets[0].function.rpartition(".")[2]
    methods = {target.function_position for target in targets}
    is_of_protocol = any(target.is_of_protocol for target in targets)
    return {
        other.position
        for other in code.parameters.values()
        if (other.name, other.function.rpartition(".")[2]) == (targets[0].name, method_name)
        and (is_of_protocol or other.is_of_protocol or not methods.isdisjoint(_method_and_overrides(other, server)))
    }


def _refuse_clashes(
    targets: list[Parameter], new: str, passing: Collection[Position], shared: Collection[Position]
) -> None:
    """Refuse a rename where the new name is in use already, or where a call needs the old name as well."""
    for target in targets:
        if new in target.names_used:
            complaint = f"{target.function} uses the name {new} already"
            raise RefusedRenameError(complaint)
    function, old = targets[0].function, targets[0].name
    for reason, refused in {
        f"calls of {function} pass {new} already": passing,
        f"calls of {function} can reach another function, which would keep the name {old}": shared,
    }.items():
        if refused:
            raise RefusedRenameError("\n".join([f"{reason}:", *dict.fromkeys(lines_at(refused))]))


def _refuse_without_places(places: Collection[Position], qualified: str) -> None:
    """Refuse a rename where the language server finds nothing to edit."""
    if not places:
        complaint = f"the language server renames {qualified} nowhere"
        raise RefusedRenameError(complaint)


def _calls_holding_old(parameter: Parameter, found: Iterable[Call]) -> list[Position]:
    """Return where a call that calls or passes the function, going by its name, holds the name of the parameter."""
    if not parameter.is_keyword:
        return []
    function = parameter.called.rpartition(".")[2]
    naming = [call for call in found if function in {call.called_name, *call.passed_names}]
    return [place for call in naming for place in call.holding(parameter.name)]


def _calls_passing_both(parameter: Parameter, new: str, found: Iterable[Call]) -> list[Position]:
    """Return where a call that passes the function, going by its name, passes the new name as a keyword as well.

    The keyword can be meant for the function, as with `partial`, or for what is called, as with `sorted`.
    """
    if not parameter.allows_other_keywords:
        return []
    function = parameter.called.rpartition(".")[2]
    return [place for call in found if function in call.passed_names for place in call.keywords(new)]


def _unclear_overrides(overrides: dict[Position, str | None], targets: list[Parameter], code: _Code) -> list[Position]:
    """Return the overrides that are not renamed and may take the parameter by its name.

    Those are the ones that are not known, and the ones that take it with a parameter such as `**options`.
    """
    accepting = {other.function for other in code.parameters.values() if other.definition.args.kwarg}
    accepting -= {target.function for target in targets}
    # Where a class assigns to the name of a renamed method, as `method = cache(method)` does, the server gives both:
    assigned = {code.positions[target.function] for target in targets}
    return [place for place, name in overrides.items() if place not in assigned and (not name or name in accepting)]


def _write(places: Iterable[Position], old: str, new: str) -> None:
    """Write the new name over the old one at the places, in every file or, where a write fails, in none."""
    # From the last place on a line to the first, so a replacement leaves the columns before it as they are:
    places = sorted(places, reverse=True)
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


def _under_headings(
    old: str, holding_old: list[str], new: str, holding_new: list[str], unclear_overrides: list[str]
) -> list[str]:
    """Return the lines to read, each once, after a heading that says why."""
    lines_to_read = {
        f"These lines still hold {old}, so change the ones that mean the renamed name:": holding_old,
        f"These lines held {new} already, so check that the renamed name does not clash with it:": holding_new,
        "These overrides are not renamed, so check that they accept the new name:": unclear_overrides,
    }
    return [line for heading, lines in lines_to_read.items() if lines for line in (heading, *dict.fromkeys(lines))]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Code:
    """What the repository's Python files define and call, the definitions and the parameters by qualified name."""

    positions: dict[str, Position]
    parameters: dict[str, Parameter]
    calls: list[Call]


def _rename_definition(qualified: str, new: str, positions: dict[str, Position], modules: dict[Path, str]) -> list[str]:
    """Write the new name wherever the definition is used, and return the lines to read, under headings."""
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
    _refuse_without_places(places, qualified)
    scopes = {namesakes[target].rpartition(".")[0] for target in targets}
    if not is_member:
        edited = {place.path.with_suffix(".py") for place in places}  # An edit can land in the stub of a module
        scopes |= {modules[path] for path in modules.keys() & edited}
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
    return _under_headings(old, _lines_holding(old, namesakes.keys() - places), new, clashing, [])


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


def _lines_holding(name: str, namesakes: Collection[Position]) -> list[str]:
    """Return each line that may mean the name where the language server cannot tell, and each namesake's line.

    The server cannot tell for an object of an unknown type, and it does not read strings and prose. Where the name
    can be an ordinary word, a line that holds the word alone does not count.
    """
    word = re.escape(name)
    is_ordinary_word = name.islower() and "_" not in name
    meaning = re.compile(rf"\.{word}\b|\b{word}[(=]|([\"'`]){word}\1" if is_ordinary_word else rf"\b{word}\b")
    return _matching_lines(meaning, listed_files(), {(place.path, place.line) for place in namesakes})
