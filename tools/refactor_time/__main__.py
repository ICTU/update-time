"""The command line, which has a subcommand for each tool."""

import argparse
import sys

from .definitions import UnresolvedNameError
from .files import ListingError
from .language_server import LanguageServerError
from .rename import RENAME_EXPLANATION, RefusedRenameError, rename
from .usages import USAGES_EXPLANATION, usages


def main() -> int:
    """Run the subcommand the command line names, and return the exit status."""
    arguments = _arguments()
    try:
        lines = usages(arguments.name) if arguments.command == "usages" else rename(arguments.old, arguments.new)
    except (ListingError, UnresolvedNameError, LanguageServerError, RefusedRenameError, OSError) as error:
        sys.stderr.write(f"Error: {error}\n")
        return 1
    sys.stdout.writelines(f"{line}\n" for line in lines)
    return 0


def _arguments() -> argparse.Namespace:
    """Return the arguments the command line passes."""
    parser = argparse.ArgumentParser(prog="refactor-time")
    subcommands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)
    # Argparse would run the paragraphs of an explanation together:
    as_written = argparse.RawDescriptionHelpFormatter
    usages_parser = subcommands.add_parser(
        "usages",
        help="report where a name is used, and how many usages it has",
        description=USAGES_EXPLANATION,
        formatter_class=as_written,
    )
    usages_parser.add_argument("name", metavar="NAME", help="the name, qualified or the end of a qualified name")
    rename_parser = subcommands.add_parser(
        "rename",
        help="rename a name everywhere the repository uses it",
        description=RENAME_EXPLANATION,
        formatter_class=as_written,
    )
    rename_parser.add_argument("old", metavar="OLD", help="the name, qualified or the end of a qualified name")
    rename_parser.add_argument("new", metavar="NEW", help="the new name, without a module or class")
    return parser.parse_args()


if __name__ == "__main__":
    sys.exit(main())
