"""Command-line interface."""

import argparse
import os
from importlib.metadata import version
from pathlib import Path
from typing import Final

from update_time.domain.bound import MAX_UPDATE_LEVEL, UPDATE_LEVELS
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency_type import DEPENDENCY_TYPES
from update_time.domain.staleness import STALE_AFTER
from update_time.domain.vulnerability import IGNORE_VULNERABILITIES, RISK_LEVELS, VULNERABILITY_LEVEL
from update_time.primitives.iterables import unique
from update_time.primitives.text import prose_list

from .filesystem import ALWAYS_IGNORED_DIRECTORIES, inside_git_repository
from .log import LOG_LEVEL, LOG_LEVELS

VERSION: Final[str] = version("update-time")


def parse_args() -> argparse.Namespace:
    """Parse the command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="update-time",
        description="Scan the PATH for pinned dependencies and update them to their latest versions, rewriting the "
        f"pinned versions in place. Looks at {_scanned_file_types()}. A cooldown period holds back releases that are "
        " too fresh to trust.",
        epilog="Update-time exits with status 0 when it ran successfully, 1 when an error prevented it from finishing, "
        "and 2 when any command-line argument was invalid, including a PATH that is not inside a git repository "
        "(unless `--force` is passed). When a signal stops the run, Update-time exits with status 128 plus the "
        "signal's number, such as 130 for Ctrl-C. Exit status does not indicate whether anything was updated. Inspect "
        "the diff or the `INFO`-level log for that.",
    )
    parser.add_argument("-V", "--version", action="version", version=f"v{VERSION}")
    parser.add_argument(
        "path",
        nargs="?",
        type=_directory,
        default=Path(),
        metavar="PATH",
        help="the directory to scan recursively for dependencies to update; paths in the log are reported relative to "
        "it (default: the current directory)",
    )
    parser.add_argument(
        "--cooldown",
        type=days,
        default=COOLDOWN.default,
        metavar="DAYS",
        help="number of days to hold back a newly published version, except for references that set a cooldown of "
        "their own with an `# update-time: set[cooldown=DAYS]` marker (default: %(default)s)",
    )
    parser.add_argument(
        "--max-update-level",
        type=str.lower,
        choices=list(UPDATE_LEVELS),
        default=str(MAX_UPDATE_LEVEL.default),
        help="hold back the updates above this level of a dependency's version: `minor` takes minor and patch "
        "updates, and `patch` takes patch updates alone, except for references that set a level of their own with an "
        "`# update-time: set[max-update-level=LEVEL]` marker. npm, pnpm, yarn, and bun keep a dependency within the "
        "range its package.json or catalog declares instead (default: %(default)s)",
    )
    parser.add_argument(
        "--stale-after",
        type=days,
        default=STALE_AFTER.default,
        metavar="DAYS",
        help="warn when a dependency's newest release is older than this many days; `0` disables the check, except "
        "for references that set a threshold of their own with an `# update-time: set[stale-after=DAYS]` marker "
        "(default: %(default)s)",
    )
    parser.add_argument(
        "--vulnerability-level",
        type=str.lower,
        choices=RISK_LEVELS,
        default=VULNERABILITY_LEVEL.default,
        help="warn about a known vulnerability in the version a dependency is pinned to when the advisory's risk "
        "level is at least this severe, except for references that set a level of their own with an `# update-time: "
        "set[vulnerability-level=LEVEL]` marker. A vulnerability whose risk level cannot be read is warned about at "
        "every level (default: %(default)s)",
    )
    parser.add_argument(
        "--ignore-vulnerability",
        type=_advisories,
        default=IGNORE_VULNERABILITIES.default,
        metavar="IDS",
        help="comma-separated list of advisories to never warn about, wherever in the run they turn up, for "
        "example `GHSA-2gwj-7jmv-h26r,CVE-2021-31542`. An advisory can be named by any of the identifiers it is known "
        "by. To silence one for a single reference instead, mark that reference with an `# update-time: "
        "ignore[vulnerable=ID]` marker",
    )
    parser.add_argument(
        "--exclude-path",
        type=_exclude_paths,
        default=[],
        metavar="PATHS",
        help="comma-separated list of directories, relative to the scan root, to exclude from the scan, for example "
        "`vendor,packages/legacy`. Every file under an excluded directory is skipped, on top of the always-ignored "
        f"directories {prose_list(f'`{directory}`' for directory in ALWAYS_IGNORED_DIRECTORIES)}. "
        "Directories are matched by relative path, not by name: "
        "`--exclude-path vendor` excludes `vendor/` at the root but not `sub/vendor/`. "
        "Absolute paths, or paths that escape the scan root (`../…`), are rejected",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="run even when not inside a git repository (changes are made in place and cannot be reverted)",
    )
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=LOG_LEVELS,
        default=LOG_LEVEL.default,
        help="the minimum severity of messages to log; available new versions are logged at `INFO` (default: "
        "%(default)s)",
    )
    args = parser.parse_args()
    # Treat a PATH outside a git repository as an invalid argument and exit with status 2, unless overridden by --force.
    # Resolve the (possibly relative) PATH first so the walk up to the root has parents to visit.
    if not args.force and not inside_git_repository(args.path.resolve()):
        parser.error(
            f"{args.path} is not inside a git repository; rerun inside a repository so changes can be reverted, or "
            "pass --force to run anyway"
        )
    return args


def _scanned_file_types() -> str:
    """Return the file types the dependency types declare, listed.

    A file type two dependency types declare, such as the `package.json` holding both npm dependencies and the Node
    engine version, is named once.
    """
    names = (file_type.name for dependency_type in DEPENDENCY_TYPES for file_type in dependency_type.file_types)
    return prose_list(unique(names))


def _directory(value: str) -> Path:
    """Parse the value as the path to an existing directory."""
    if not (path := Path(value)).is_dir():
        message = f"{value} is not an existing directory"
        raise argparse.ArgumentTypeError(message)
    return path


def days(value: str) -> int:
    """Parse the value as a non-negative integer number of days."""
    if (number := int(value)) < 0:
        message = f"{value} is not a non-negative integer"
        raise argparse.ArgumentTypeError(message)
    return number


def _advisories(value: str) -> frozenset[str]:
    """Parse a comma-separated list of advisory identifiers, each naming an advisory not to warn about."""
    return frozenset(stripped for entry in value.split(",") if (stripped := entry.strip()))


def _exclude_paths(value: str) -> list[Path]:
    """Parse a comma-separated list of directories to exclude from the walk, each relative to the scan root.

    Entries are normalised (trailing separators and redundant `.`/`..` segments collapsed). An absolute path, or one
    that escapes the scan root (`../…`), is rejected: the option only narrows the tree, it can't redirect the walk.
    """
    paths = []
    for entry in value.split(","):
        if not (stripped := entry.strip()):
            continue
        if (path := Path(stripped)).is_absolute():
            message = f"{stripped} is not a relative path"
            raise argparse.ArgumentTypeError(message)
        normalized = Path(os.path.normpath(path))
        if normalized.parts and normalized.parts[0] == "..":
            message = f"{stripped} is outside the scan root"
            raise argparse.ArgumentTypeError(message)
        paths.append(normalized)
    return paths
