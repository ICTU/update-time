"""uv as the tool that recompiles a requirements file it compiled."""

from typing import TYPE_CHECKING, ClassVar, override

from update_time.package_managers.requirements_compiler import RequirementsCompiler

from .uv import EXCLUDE_NEWER_OPTION, EXCLUDE_NEWER_SETTING, exclude_newer_duration, settings_hold_exclude_newer

if TYPE_CHECKING:
    from update_time.primitives.command import Command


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
        return exclude_newer_duration(days)
