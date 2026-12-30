"""List the files of this repository."""

import subprocess  # nosec
from pathlib import Path


def listed_files(*patterns: str) -> list[Path]:
    """Return the files that match one of git's patterns, or all files without a pattern, but for those git ignores.

    A file not added to git yet is included.
    """
    listing = ("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    try:
        listed = subprocess.run((*listing, *patterns), check=True, capture_output=True, text=True)  # noqa: S603 # nosec
    except (OSError, subprocess.CalledProcessError) as error:
        reason = error.stderr.strip() if isinstance(error, subprocess.CalledProcessError) else error
        complaint = f"git did not list the files: {reason}"
        raise ListingError(complaint) from error
    # In a subdirectory, git leaves out the files outside it. In a worktree, .git is a file:
    if not Path(".git").exists():
        complaint = "run this in the root of the git repository, or it misses files"
        raise ListingError(complaint)
    # Git lists a file until its deletion is staged:
    return [path for name in listed.stdout.split("\0") if name and (path := Path(name)).is_file()]


class ListingError(Exception):
    """A git that did not start or that failed to list the files, or a run outside the root of the repository."""


def text_lines(text: str) -> list[str]:
    """Return the lines of the text as Python and the language server count them, which a form feed does not end."""
    return text.split("\n")
