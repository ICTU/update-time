"""What uv answers about its version and its `exclude-newer`, and how Update-time marks the one it manages."""

from subprocess import CalledProcessError  # nosec
from typing import Final, override
from unittest.mock import Mock, patch

lazy from update_time.primitives.command import Command

from tests.update_time.base_test_cases import ExecutablesOnPathTestCase
lazy from tests.process_mocks import RunAnswer

# The comment Update-time writes beside the exclude-newer it manages in a pyproject.toml.
MANAGED_BY_COMMENT: Final[str] = "managed by Update-time — remove this comment to set exclude-newer yourself"

# How `uv --show-settings` prints an `exclude-newer` that is set, and one that is not.
CONFIGURED_EXCLUDE_NEWER: Final[str] = "Some(Absolute(2024-06-01T22:00:00Z))"
UNSET_EXCLUDE_NEWER: Final[str] = "None"

# What each tool that recompiles a requirements file prints when asked for its version, at its minimum version.
PRINTED_MINIMUM_VERSIONS: Final[frozendict[str, str]] = frozendict(
    {"uv": "uv 0.9.17 (fb9ce1e5b 2025-12-10 aarch64-apple-darwin)", "pip-compile": "pip-compile, version 7.6.0"}
)

# What `uv --version` prints for the last uv before Update-time's minimum version.
UV_BEFORE_ITS_MINIMUM: Final[str] = "uv 0.9.16 (2bd27b5f8 2025-12-08 aarch64-apple-darwin)"

# Answers to `uv --show-settings` that do not say whether uv's settings hold an `exclude-newer`, and the reason the
# warning about them gives.
UNREADABLE_SETTINGS: Final[frozendict[str, tuple[RunAnswer, str]]] = frozendict(
    {
        "a format without the exclude-newer": (
            Mock(stdout="ResolverSettings {}\n", stderr=""),
            "uv lists its settings in a form Update-time does not read",
        ),
        "a uv that fails": (
            CalledProcessError(2, "uv", "", "error: unexpected argument '--show-settings'\n"),
            "error: unexpected argument '--show-settings'",
        ),
    }
)


def unreadable_settings_fields(reason: str) -> dict[str, str]:
    """Return the fields of the warning that uv's settings do not say whether they hold an `exclude-newer`."""
    return {"tool": "uv", "setting": "exclude-newer", "reason": reason}


class UvSettingsTestCase(ExecutablesOnPathTestCase):
    """A test case whose stubbed processes answer `uv --show-settings`, without an `exclude-newer` unless set."""

    @override
    def setUp(self) -> None:
        """Stub out subprocess.run, so a test does not start a process."""
        super().setUp()
        self.configured_exclude_newer = UNSET_EXCLUDE_NEWER
        self.settings_answer: RunAnswer | None = None
        self.mock_run = self.enterContext(patch("subprocess.run", side_effect=self.run_tool))

    def run_tool(self, _command: Command, /, **_options: object) -> Mock:
        """Answer the command as `uv --show-settings` does."""
        return self.uv_settings(self.configured_exclude_newer)

    def uv_settings(self, exclude_newer: str) -> Mock:
        """Return what `uv --show-settings` answers: the answer the test sets, or else the `exclude-newer`."""
        if isinstance(self.settings_answer, BaseException):
            raise self.settings_answer
        if self.settings_answer is not None:
            return self.settings_answer
        return uv_settings_answer(exclude_newer)


def uv_settings_answer(exclude_newer: str) -> Mock:
    """Return what `uv --show-settings` answers about the `exclude-newer`, spelled as uv prints it."""
    return Mock(stdout=f"        exclude_newer: ExcludeNewer {{\n            global: {exclude_newer},\n", stderr="")
