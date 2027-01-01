"""Find files and folders, such as the files to scan for references."""

from pathlib import Path, PurePath
from typing import Final
lazy from collections.abc import Iterable, Iterator

from update_time.primitives.environment import EnvVar
from update_time.primitives.text import comma_separated
lazy from update_time.domain.file_type import FileType

lazy from .log import Logger

# Private channel that passes --exclude-path from the CLI to the updater subprocesses. The scan-root-relative
# directories to skip, validated by the CLI (relative, non-escaping) so they are trusted here.
_EXCLUDE_PATHS: Final[EnvVar[list[Path]]] = EnvVar(
    "_UPDATE_TIME_EXCLUDE_PATHS",
    default=[],
    parse=lambda value: [Path(entry) for entry in comma_separated(value)],
    serialize=lambda paths: ",".join(str(path) for path in paths),
)

# Directories whose contents `glob_for` always skips.
ALWAYS_IGNORED_DIRECTORIES: Final[tuple[str, ...]] = ("build", "target", "node_modules", "__pycache__")


def is_scanned(path: Path) -> bool:
    """Return whether the scan reaches the file, under the scan root and outside the directories it skips."""
    root = Path.cwd()
    if not path.is_relative_to(root):
        return False
    relative_path = path.relative_to(root)
    return not _is_skipped(relative_path, [], case_sensitive=None) and not _is_excluded(relative_path)


def _is_skipped(relative_path: Path, hidden_segments: list[str], *, case_sensitive: bool | None) -> bool:
    """Return whether the path holds a hidden part the pattern does not name, or an ignored directory."""
    if _holds_unnamed_hidden_part(relative_path, hidden_segments, case_sensitive=case_sensitive):
        return True
    return any(part in ALWAYS_IGNORED_DIRECTORIES for part in relative_path.parts)


def _holds_unnamed_hidden_part(relative_path: Path, hidden_segments: list[str], *, case_sensitive: bool | None) -> bool:
    """Return whether a hidden part of the path does not match any of the pattern's hidden segments."""
    return any(
        not any(PurePath(part).full_match(segment, case_sensitive=case_sensitive) for segment in hidden_segments)
        for part in _hidden(relative_path.parts)
    )


def _hidden(names: Iterable[str]) -> list[str]:
    """Return the hidden (dot-prefixed) names."""
    return [name for name in names if name.startswith(".")]


def _is_excluded(relative_path: Path) -> bool:
    """Return whether the path, relative to the scan root, lies in a directory passed to `--exclude-path`."""
    return any(relative_path.is_relative_to(excluded_dir) for excluded_dir in _EXCLUDE_PATHS.get())


def inside_git_repository(start: Path | None = None) -> bool:
    """Return whether the given directory (default: the working directory) sits inside a git repository.

    Looks for a `.git` entry in the directory or above it, a file as much as a directory, since git worktrees and
    submodules record `.git` as a file (a pointer). Checking for the entry directly keeps Update-time dependency-free
    and works even where `git` is not installed.
    """
    return nearest_path(Path.cwd() if start is None else start, ".git") is not None


def nearest_path(directory: Path, name: str) -> Path | None:
    """Return the nearest path of the name, from the directory upwards, or None where the ancestors hold none."""
    return next((path for ancestor in (directory, *directory.parents) if (path := ancestor / name).exists()), None)


def matching_paths(folder: Path, patterns: Iterable[str]) -> set[Path]:
    """Return the paths in the folder that the patterns match, and the folder itself where a pattern names it.

    The patterns are relative to the folder. An absolute pattern does not match a path.
    """
    # `Path.glob` raises on an absolute pattern, and on one that names the folder itself, such as `.` or `./`.
    relative_patterns = [pattern for pattern in patterns if not Path(pattern).is_absolute()]
    return {*([folder] if Path(pattern) == Path() else folder.glob(pattern)) for pattern in relative_patterns}


def glob_for(file_type: FileType) -> Iterator[Path]:
    """Return an iterator over the paths of this kind of file, walked where and how its declaration says.

    Hidden folders and files (dot-prefixed, e.g. `.git`, `.venv`) and build-output folders are skipped, so a broad
    pattern like `*.yml` doesn't reach into them. A hidden folder or file that a hidden segment of the pattern matches
    is the exception: a `.devcontainer/devcontainer.json` pattern visits `.devcontainer`, and a `.*.Dockerfile` pattern
    visits `.gitpod.Dockerfile`. These rules read the path relative to the start directory.
    Directories passed to `--exclude-path` (see `_EXCLUDE_PATHS`) are skipped as well, relative to the scan root. A walk
    that is not recursive searches the start directory alone, which is what a file its format keeps in one place needs.
    """
    root = Path.cwd()
    start = root / file_type.start
    for glob_pattern in file_type.patterns:
        hidden_segments = _hidden(PurePath(glob_pattern).parts)
        case_sensitive = file_type.case_sensitivity(glob_pattern)
        for path in (start.rglob if file_type.recursive else start.glob)(glob_pattern, case_sensitive=case_sensitive):
            if _is_excluded(path.relative_to(root)):
                continue
            if not _is_skipped(path.relative_to(start), hidden_segments, case_sensitive=case_sensitive):
                yield path


def configure_excluded_paths(paths: list[Path], logger: Logger) -> None:
    """Set the excluded directories that exist for `glob_for` to skip, and log each directory given.

    A directory is checked relative to the current one. One that does not exist is warned about and left out.
    """
    existing = []
    for path in paths:
        if path.exists():
            logger.excluded_path(path)
            existing.append(path)
        else:
            logger.missing_excluded_path(path)
    _EXCLUDE_PATHS.set(existing)
