"""Report where a name is used, as the type checker's language server finds its usages."""

import sys

from .definitions import UnresolvedNameError, definitions, qualified_name
from .language_server import LanguageServerError, language_server


def main() -> int:
    """Report where the name given on the command line is used, and how many usages there are."""
    try:
        positions = definitions()
        definition = positions[qualified_name(sys.argv[1], positions)]
        with language_server() as server:
            usages = server.usages(definition)
    except (UnresolvedNameError, LanguageServerError) as error:
        sys.stderr.write(f"Error: {error}\n")
        return 1
    for usage in usages:
        sys.stdout.write(f"{usage.path}:{usage.line + 1}: {usage.path.read_text().splitlines()[usage.line].strip()}\n")
    sys.stdout.write(f"usages: {len(usages)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
