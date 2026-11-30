"""Whether uv runs for a pyproject.toml, and uv's cooldown setting.

uv also recompiles a requirements file it compiled, as `UvPipCompile`.
"""

import os
import re
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, override

from update_time.domain.cooldown import COOLDOWN
from update_time.io.filesystem import is_scanned
from update_time.io.log import NotRunCause, get_logger
from update_time.io.process import is_installed, result_or_failure
from update_time.lock_files.uv_lock import UvLock
from update_time.manifests.pyproject_config import PyprojectConfig, read
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.package_managers.requirements_compiler import RequirementsCompiler
from update_time.primitives.command import Command

from .marker_policy import MARKER_POLICY, UNMANAGED_FILE_POLICY
from .workspace import workspace_root

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from update_time.domain.marker_policy import MarkerPolicy
    from update_time.io.log import Logger
    from update_time.manifests.python_dependency_toml import Declaration

_LOG: Final[Logger] = get_logger("pyproject.toml")
# What names the Python package manager of a pyproject.toml: its lock file, by name, and its table under
# `[tool]`, which carries the manager's name. A build backend reads its settings from the tool's table as well, so the
# lock file decides before the table, and uv's table before the others.
_LOCK_FILES: Final[MappingProxyType[str, str]] = MappingProxyType(
    {"uv.lock": "uv", "poetry.lock": "poetry", "pdm.lock": "pdm"}
)
_MANAGERS: Final[tuple[str, ...]] = tuple(_LOCK_FILES.values())

# The uv setting that holds a project's own cooldown, as the log names it.
EXCLUDE_NEWER_SETTING: Final[str] = "uv exclude-newer"
EXCLUDE_NEWER_OPTION: Final[str] = "--exclude-newer"
# What `--show-settings` prints about `exclude-newer`: `Some(…)` where the project's config, the user's config, or
# `UV_EXCLUDE_NEWER` sets one, and `None` where none of them does.
_SETTINGS_EXCLUDE_NEWER: Final[re.Pattern[str]] = re.compile(
    r"exclude_newer: ExcludeNewer \{\s*global: (?P<value>None|Some)\b"
)


def policy_for_a_project_left_as_it_is(
    pyproject_toml: Path, config: PyprojectConfig
) -> MarkerPolicy[Declaration] | None:
    """Return the policy for the markers of a pyproject.toml uv does not run for, or None where it runs.

    It logs why uv does not run. A project that another manager manages, or more than one, gets its
    warning whether or not it declares a dependency.
    """
    root = workspace_root(pyproject_toml)
    root_config = config if root == pyproject_toml else read(root)
    names = _manager_names(root, root_config)
    managers = names.managers()
    if managers and managers != ("uv",):
        _warn_about_the_managers(pyproject_toml, root, names)
        return MARKER_POLICY.policy_for_more_than_one_manager if len(managers) > 1 else UNMANAGED_FILE_POLICY
    if not config.declares_a_dependency:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NO_DEPENDENCIES_TO_RESOLVE)
        return MARKER_POLICY
    if not is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.WORKSPACE_ROOT_OUTSIDE_THE_SCAN, root)
        return MARKER_POLICY.policy_for_a_workspace_root_outside_the_scan
    if managers:
        return None
    if root_config.uv.managed:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.NOT_A_UV_PROJECT, UvLock.beside(root).path)
    else:
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.MARKED_UNMANAGED, root)
    return UNMANAGED_FILE_POLICY


def _manager_names(pyproject_toml: Path, config: PyprojectConfig) -> _ManagerNames:
    """Return what names the project's managers, without uv's lock and table where the config sets `managed = false`."""
    managers = [manager for manager in _MANAGERS if manager != "uv" or config.uv.managed]
    lock_files = tuple(
        lock_file for lock_file in _lock_files(pyproject_toml.parent) if _LOCK_FILES[lock_file.name] in managers
    )
    return _ManagerNames(lock_files=lock_files, tables=tuple(table for table in managers if table in config.tools))


def _lock_files(directory: Path) -> tuple[Path, ...]:
    """Return the lock file of each Python package manager that sits in the directory."""
    return tuple(lock_file for name in _LOCK_FILES if (lock_file := directory / name).exists())


@dataclass(frozen=True, slots=True, kw_only=True)
class _ManagerNames:
    """The lock files beside a project, and the tables of its pyproject.toml, that name a Python package manager."""

    lock_files: tuple[Path, ...]
    tables: tuple[str, ...]

    def managers(self) -> tuple[str, ...]:
        """Return the managers that the lock files name, or else uv where it has a table, or else the tables' managers.

        A `[tool.uv]` table is uv's alone, while a build backend reads the other tables as well.
        """
        if self.lock_files:
            return tuple(_LOCK_FILES[lock_file.name] for lock_file in self.lock_files)
        return ("uv",) if "uv" in self.tables else self.tables


def _warn_about_the_managers(pyproject_toml: Path, root: Path, names: _ManagerNames) -> None:
    """Warn where the lock files and tables name a manager other than uv, or more than one.

    A member is pointed at its root's warning. A member whose workspace root lies outside the scan gets the warning
    itself, since the root gets none.
    """
    if pyproject_toml != root and is_scanned(root):
        _LOG.manager_not_run(pyproject_toml, "uv", NotRunCause.LEFT_WITH_THE_WORKSPACE_ROOT, root)
    elif len(managers := names.managers()) > 1:
        _LOG.signals_of_more_than_one_manager(pyproject_toml, names.lock_files, names.tables)
    else:
        _LOG.unsupported_package_manager(pyproject_toml, managers[0], "uv")


def configure_cooldown(pyproject_toml: Path) -> None:
    """Write `exclude-newer = "<N> days"`, with the managed-by comment, to the workspace root, unless a user set it.

    uv's `exclude-newer` is a publish-date cutoff that works as a cooldown (it accepts a relative duration such as
    `7 days`). Passing it only on the command line makes uv bake it into the lockfile and then treat a later `uv
    sync --locked` (without the flag) as stale, so Update-time writes it to config instead: uv reads the same cutoff
    on every command and the lockfile stays reproducible. The `UV_EXCLUDE_NEWER` environment variable is the user's own
    global override, so when it is set Update-time adds nothing.

    A file whose `tool` or `tool.uv` is not a table gets a warning instead.
    """
    if os.environ.get("UV_EXCLUDE_NEWER"):
        _LOG.project_cooldown(pyproject_toml, "UV_EXCLUDE_NEWER", COOLDOWN.get())
        return
    if not is_installed("uv"):
        return
    file = PyprojectToml(pyproject_toml)
    existing = file.tool_key("uv", "exclude-newer")
    cooldown = _duration(COOLDOWN.get())
    if existing is None and settings_hold_exclude_newer(Command("uv", "lock"), pyproject_toml, _LOG):
        # An exclude-newer set outside the file, such as in a uv.toml: leave it alone.
        _LOG.project_cooldown(pyproject_toml, EXCLUDE_NEWER_SETTING, COOLDOWN.get())
        return
    if existing is not None:
        value, comment = existing
        if "update-time" not in comment.lower():
            # A user-set exclude-newer: leave it alone.
            _LOG.project_cooldown(pyproject_toml, EXCLUDE_NEWER_SETTING, COOLDOWN.get())
            return
        if value == cooldown:
            return  # Already Update-time's and already current.
    managed_by_comment = "managed by Update-time — remove this comment to set exclude-newer yourself"
    if file.set_tool_key("uv", "exclude-newer", cooldown, comment=managed_by_comment):
        _LOG.configured_cooldown(pyproject_toml, pyproject_toml, cooldown, EXCLUDE_NEWER_SETTING)
    else:
        _LOG.uv_cooldown_not_set(pyproject_toml)


def _duration(days: int) -> str:
    """Return the number of days as uv reads a relative `exclude-newer`."""
    return f"{days} days"


def settings_hold_exclude_newer(command: Command, file: Path, log: Logger, directory: Path | None = None) -> bool:
    """Return whether uv's settings for the file's command, run in the directory or the file's, hold an `exclude-newer`.

    The settings include an `exclude-newer` in the file itself. Without uv on the path, uv is not asked, and its
    settings hold none. Where Update-time cannot read from uv's settings whether they hold one, it warns and treats
    them as holding none.
    """
    if not is_installed("uv"):
        return False
    settings = result_or_failure(Command(*command, "--show-settings"), directory or file.parent)
    if isinstance(settings, str):
        reason = settings
    elif match := _SETTINGS_EXCLUDE_NEWER.search(settings.stdout):
        return match["value"] == "Some"
    else:
        reason = "uv lists its settings in a form Update-time does not read"
    log.settings_unreadable(file, "uv", "exclude-newer", reason)
    return False


class UvPipCompile(RequirementsCompiler):
    """uv as the tool that recompiles a requirements file it compiled, with its `exclude-newer` as the cutoff."""

    tool: ClassVar[str] = "uv pip compile"
    setting: ClassVar[str] = EXCLUDE_NEWER_SETTING
    cutoff_option: ClassVar[str] = EXCLUDE_NEWER_OPTION
    package_cooldown_option: ClassVar[str | None] = "--exclude-newer-package"

    @override
    def settings_hold_cutoff(self, command: Command) -> bool:
        """Return whether uv's settings for the command hold an `exclude-newer`."""
        return settings_hold_exclude_newer(command, self.compiled.path, self.log, self.compiled.compile_directory)

    @override
    def duration(self, days: int) -> str:
        """Return the number of days as uv reads a relative `exclude-newer`."""
        return _duration(days)


def pypi_served(declarations: Iterable[Declaration]) -> list[Declaration]:
    """Return each of the declarations that PyPI serves a release for."""
    return [declaration for declaration in declarations if declaration.names_a_release]
