"""How Update-time tells whether a package manager reaches the minimum version Update-time needs."""

import re
from dataclasses import dataclass
from typing import Final
lazy from pathlib import Path

from update_time.io.log import Logger, ToolFailure, ToolTask
from update_time.io.process import UnknownVersion, is_installed, tool_version

# The version a manager prints, as `Poetry (version 2.5.3)`, `Poetry version 1.1.15`, `PDM, version 2.29.8`, or
# `uv 0.14.0 (5fa93ac02 2026-12-17 aarch64-apple-darwin)`.
_VERSION: Final[re.Pattern[str]] = re.compile(
    r"""
    (?:version|^uv)\   # the word before the version: `version`, or uv's name where the line starts with it
    (?P<version>[^)\s]+)  # the version, up to a space or a closing parenthesis
    """,
    re.VERBOSE,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _MinimumVersion:
    """The first version of a package manager that has every feature Update-time uses."""

    numbers: tuple[int, ...]  # The version, as the numbers it starts with
    feature: str  # The feature that version is the first to have, completing "The first version that"

    @property
    def version(self) -> str:
        """Return the version, spelled with dots."""
        return ".".join(map(str, self.numbers))


# The minimum version of each package manager whose version Update-time checks, by the manager's executable.
MINIMUM_VERSIONS: Final[frozendict[str, _MinimumVersion]] = frozendict(
    {
        "bun": _MinimumVersion(numbers=(1, 4), feature="updates the entries of a workspace's catalogs"),
        "npm": _MinimumVersion(numbers=(11, 10), feature="knows `min-release-age`"),
        "pdm": _MinimumVersion(numbers=(2, 29, 1), feature="takes `--exclude-newer-override`"),
        "pip-compile": _MinimumVersion(numbers=(7, 6), feature="takes `--uploaded-prior-to`"),
        "pnpm": _MinimumVersion(numbers=(10, 23), feature="takes `--lockfile-only` for `pnpm list`"),
        "poetry": _MinimumVersion(numbers=(2, 4), feature="knows `solver.min-release-age`"),
        "uv": _MinimumVersion(numbers=(0, 9, 17), feature="reads a relative `exclude-newer`, such as `7 days`"),
        "yarn": _MinimumVersion(numbers=(4, 10), feature="knows `npmMinimalAgeGate`"),
    }
)


def rules_out_the_update(
    manager: str, file: Path, log: Logger, *, directory: Path | None = None, task: ToolTask = ToolTask.UPDATE
) -> bool:
    """Return whether the manager is not on the path, or its version in the directory rules out the task for the file.

    Where either rules the task out, report why. A version Update-time cannot read does not rule the task out, since
    it is more likely a new version than an old one.
    """
    if not is_installed(manager):
        log.tool_failed(file, task, manager, ToolFailure.NOT_ON_PATH)
        return True
    directory = file.parent if directory is None else directory
    if (printed := tool_version(manager, directory)) is None:
        return True
    if isinstance(printed, UnknownVersion):
        return False
    version = match["version"] if (match := _VERSION.search(printed)) else printed
    return not _admits(manager, version, file, directory, log)


def _admits(manager: str, version: str, path: Path, directory: Path, log: Logger) -> bool:
    """Return whether the version the manager reports in the directory reaches its minimum, or is not a version.

    Update-time warns where the manager reports what is not a version, and logs an error where it reports an earlier
    version.
    """
    minimum = MINIMUM_VERSIONS[manager]
    if (numbers := _numbers(version, len(minimum.numbers))) is None:
        log.tool_version_unknown(manager, directory, f"it printed {version}, which is not a version")
        return True
    if numbers >= minimum.numbers:
        return True
    log.manager_too_old(path, manager, directory, version, minimum=minimum.version)
    return False


def _numbers(version: str, count: int) -> tuple[int, ...] | None:
    """Return the first numbers of the version, or None where they are not numbers."""
    numbers = version.split(".")[:count]
    return tuple(map(int, numbers)) if all(number.isdigit() for number in numbers) else None
