"""Report where a name is used, as the type checker's language server finds its usages."""

from typing import Final
lazy from collections.abc import Iterable

from .definitions import definitions, qualified_name, source_files
from .files import text_lines
from .language_server import Position, language_server
from .parameters import find_parameter, parameters

# What the help of the subcommand says.
USAGES_EXPLANATION: Final[str] = """\
Report where the repository uses NAME, one usage per line, and how many usages it has. So you can count the size of a
change to the name instead of guessing it. For example:

    refactor-time usages package.module.Class.method

The usages come from ty's language server. So a method called on self or on an instance counts, and so do an import,
an alias, and a name passed as a value.

NAME can be a function, a class, a method, a constant, or a type alias. It can also be an attribute of a class, or one
that the class's __init__ assigns on self, named through the class.

NAME can also be a parameter, with at least the name of its function in front, such as function.parameter or
Class.method.parameter. Where a definition has that name as well, NAME stands for the definition.
A function inside another function does not count.

Give NAME qualified, or give the end of one, such as method or Class.method. A name that ends several definitions
fails the run and lists them. A name nothing defines fails the run too. A definition inside an if, a try, or a with
statement does not count. The run also fails where two files define the same qualified name, as mod.py and
mod/__init__.py can.

A qualified name leaves out the folders up to and including the first src. So the names in
packages/tool/src/package/module.py start with package.module. Modules that would get the same name that way are named
by their whole paths, such as packages.tool.src.package.module. So is a module in a src folder with an __init__.py.

A report that counts 0 usages says that ty found none. There can still be one that ty cannot tell, such as a method
called on a parameter without a type. Of a parameter, ty leaves out the keyword in a call of an overloaded function, or
of a function decorated with @cache.
"""


def usages(name: str) -> list[str]:
    """Return the line of each usage of the name, after its file and number, and how many usages there are."""
    files = source_files()
    positions = definitions(files)
    parameter = find_parameter(name, positions, parameters(files))
    defined_at = parameter.position if parameter else positions[qualified_name(name, positions)]
    with language_server() as server:
        places = server.usages(defined_at)
    return [*lines_at(places), f"usages: {len(places)}"]


def lines_at(places: Iterable[Position]) -> list[str]:
    """Return the line that holds each place, after its file and number."""
    return [
        f"{place.path}:{place.line + 1}: {text_lines(place.path.read_text())[place.line].strip()}" for place in places
    ]
