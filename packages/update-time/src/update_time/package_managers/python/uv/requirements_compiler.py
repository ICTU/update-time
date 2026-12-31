"""uv as the tool that recompiles a requirements file it compiled."""

from typing import ClassVar, override

from update_time.lock_files.compiled_requirements_txt import EXCLUDE_NEWER_OPTION, EXCLUDE_NEWER_PACKAGE_OPTION
from update_time.package_managers.python.requirements_compiler import RequirementsCompiler
lazy from update_time.primitives.command import Command

from .cooldown import EXCLUDE_NEWER_SETTING, exclude_newer_duration, settings_hold_exclude_newer, uses_managed_cooldown


class UvPipCompile(RequirementsCompiler):
    """uv as the tool that recompiles a requirements file it compiled, with its `exclude-newer` as the cutoff."""

    tool: ClassVar[str] = "uv pip compile"
    setting: ClassVar[str] = EXCLUDE_NEWER_SETTING
    cutoff_option: ClassVar[str] = EXCLUDE_NEWER_OPTION
    package_cooldown_option: ClassVar[str | None] = EXCLUDE_NEWER_PACKAGE_OPTION

    @override
    def settings_hold_cutoff(self, command: Command) -> bool:
        """Return whether uv's settings for the command hold an `exclude-newer`."""
        return settings_hold_exclude_newer(command, self.compiled.path, self.log, self.compiled.compile_directory)

    @override
    def settings_hold_managed_cooldown(self) -> bool:
        """Return whether uv reads the `exclude-newer` that Update-time wrote for the project it compiles in."""
        return uses_managed_cooldown(self.compiled.compile_directory)

    @override
    def duration(self, days: int) -> str:
        """Return the number of days as uv reads a relative `exclude-newer`."""
        return exclude_newer_duration(days)
