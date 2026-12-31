"""uv's cooldown: the cutoffs Update-time configures for a project, and what uv's settings hold already."""

import os
import re
from typing import Final
lazy from collections.abc import Collection, Mapping
lazy from pathlib import Path

from update_time.domain.cooldown import COOLDOWN
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.io.log import Logger, get_logger
from update_time.io.process import result_or_failure
from update_time.manifests.pyproject_config import read, uv_workspace_root
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.package_managers.manager_settings import UnreadableSettings
from update_time.primitives.command import Command
lazy from update_time.formats.toml import CommentedValue
lazy from update_time.manifests.python_dependency_toml import PythonDependencyToml

_LOG: Final[Logger] = get_logger("pyproject.toml")
# The key of uv's settings that holds the user's own cooldown.
_EXCLUDE_NEWER: Final[str] = "exclude-newer"
# The key of uv's settings that holds the cutoffs of packages.
_EXCLUDE_NEWER_PACKAGE: Final[str] = "exclude-newer-package"
# The uv setting that holds the user's own cooldown, as the log names it.
EXCLUDE_NEWER_SETTING: Final[str] = f"uv {_EXCLUDE_NEWER}"
# What `--show-settings` prints about `exclude-newer`: `Some(…)` where the project's config, the user's config, or
# `UV_EXCLUDE_NEWER` sets one, and `None` where none of them does.
_SETTINGS_EXCLUDE_NEWER: Final[re.Pattern[str]] = re.compile(
    r"exclude_newer: ExcludeNewer \{\s*global: (?P<value>None|Some)\b"
)


def configure_cooldown(pyproject_toml: Path) -> bool:
    """Write `exclude-newer = "<N> days"`, with the managed-by comment, to the workspace root, unless a user set it.

    uv's `exclude-newer` is a publish-date cutoff that works as a cooldown (it accepts a relative duration such as
    `7 days`). Passing it only on the command line makes uv bake it into the lockfile and then treat a later `uv
    sync --locked` (without the flag) as stale, so Update-time writes it to config instead: uv reads the same cutoff
    on every command and the lockfile stays reproducible. The `UV_EXCLUDE_NEWER` environment variable is the user's own
    global override, so when it is set Update-time adds nothing.

    A file whose `tool` or `tool.uv` is not a table gets a warning instead. Return whether the run's cooldown applies.
    """
    if os.environ.get("UV_EXCLUDE_NEWER"):
        _LOG.cooldown_already_set(pyproject_toml, "UV_EXCLUDE_NEWER")
        return False
    file = PyprojectToml(pyproject_toml)
    existing = file.tool_key("uv", _EXCLUDE_NEWER)
    if _user_sets_exclude_newer(pyproject_toml, existing):
        _LOG.cooldown_already_set(pyproject_toml, EXCLUDE_NEWER_SETTING)
        return False
    cooldown = exclude_newer_duration(COOLDOWN.get())
    if existing is not None and existing.value == cooldown:
        return True  # Already Update-time's and already current.
    managed_by_comment = "managed by Update-time — remove this comment to set exclude-newer yourself"
    if not file.set_tool_key("uv", _EXCLUDE_NEWER, cooldown, comment=managed_by_comment):
        _LOG.uv_cooldown_not_set(pyproject_toml)
        return False
    _LOG.configured_cooldown(pyproject_toml, pyproject_toml, cooldown, EXCLUDE_NEWER_SETTING)
    return True


def _user_sets_exclude_newer(pyproject_toml: Path, existing: CommentedValue | None) -> bool:
    """Return whether the user sets exclude-newer: in the file without the managed-by comment, or in uv's settings."""
    if existing is None:
        return settings_hold_exclude_newer(Command("uv", "lock"), pyproject_toml, _LOG)
    return not _is_managed(existing)


def settings_hold_exclude_newer(command: Command, file: Path, log: Logger, directory: Path | None = None) -> bool:
    """Return whether uv's settings for the file's command, run in the directory or the file's, hold an `exclude-newer`.

    Where Update-time cannot read from uv's settings whether they hold one, it warns and treats them as holding none.
    """
    match exclude_newer_setting(command, directory or file.parent):
        case UnreadableSettings(key, reason):
            log.settings_unreadable(file, "uv", key, reason)
            return False
        case setting:
            return setting is not None


def exclude_newer_setting(command: Command, directory: Path) -> str | UnreadableSettings | None:
    """Return `exclude-newer` where uv's settings for the command, run in the directory, hold one, or why uv cannot say.

    The settings include an `exclude-newer` in the project's own pyproject.toml.
    """
    settings = result_or_failure(Command(*command, "--show-settings"), directory)
    if isinstance(settings, str):
        return UnreadableSettings(_EXCLUDE_NEWER, settings)
    if match := _SETTINGS_EXCLUDE_NEWER.search(settings.stdout):
        return _EXCLUDE_NEWER if match["value"] == "Some" else None
    return UnreadableSettings(_EXCLUDE_NEWER, "uv lists its settings in a form Update-time does not read")


def _is_managed(value: CommentedValue) -> bool:
    """Return whether Update-time manages the value, as the comment trailing the value says."""
    return "managed by update-time" in value.comment.lower()


def exclude_newer_duration(days: int) -> str:
    """Return the number of days as uv reads a relative `exclude-newer`."""
    return f"{days} days"


def uses_managed_cooldown(directory: Path) -> bool:
    """Return whether uv, run in the directory, reads its `exclude-newer` from a project where Update-time manages it.

    uv reads the settings of the nearest project with a `[tool.uv]` table, or of the root of its workspace.
    """
    pyproject_tomls = (ancestor / "pyproject.toml" for ancestor in (directory, *directory.parents))
    project = next((path for path in pyproject_tomls if "uv" in read(path).tools), None)
    return (
        not os.environ.get("UV_EXCLUDE_NEWER")
        and project is not None
        and holds_managed_cooldown(uv_workspace_root(project))
    )


def holds_managed_cooldown(pyproject_toml: Path) -> bool:
    """Return whether the file holds an `exclude-newer` that Update-time manages."""
    exclude_newer = PyprojectToml(pyproject_toml).tool_key("uv", _EXCLUDE_NEWER)
    return exclude_newer is not None and _is_managed(exclude_newer)


def configure_package_cutoffs(
    pyproject_toml: Path, cutoffs: Mapping[DependencyName, str], undated: Collection[DependencyName] = ()
) -> None:
    """Write each package's cutoff to the workspace root, with the managed-by comment.

    uv reads the cutoffs from the root on every command, as it does the `exclude-newer`. A cutoff that Update-time
    manages is removed once its package is not among the cutoffs. The cutoff of an undated pin stays, since the pin may
    still need it.
    """
    file = PyprojectToml(pyproject_toml)
    managed = {
        name: value.value
        for name, value in file.tool_table("uv", _EXCLUDE_NEWER_PACKAGE).items()
        if value is not None and _is_managed(value)
    }
    for name in [name for name in managed if name not in cutoffs and name not in undated]:
        file.remove_tool_table_key("uv", _EXCLUDE_NEWER_PACKAGE, name)
        _LOG.removed_package_cutoff(pyproject_toml, name)
    for name, cutoff in cutoffs.items():
        if managed.get(name) == cutoff:
            continue
        file.set_tool_table_key("uv", _EXCLUDE_NEWER_PACKAGE, name, cutoff, comment="managed by Update-time")
        _LOG.configured_cooldown(pyproject_toml, pyproject_toml, cutoff, f"uv {_EXCLUDE_NEWER_PACKAGE}.{name}")


def packages_with_a_user_cutoff(file: PythonDependencyToml) -> set[DependencyName]:
    """Return the packages that the user gives a cutoff in the file's `[tool.uv]` table."""
    return {
        normalized_python_name(name)
        for name, value in file.tool_table("uv", _EXCLUDE_NEWER_PACKAGE).items()
        if value is None or not _is_managed(value)
    }
