"""A faked uv lock, for the tests of the updaters that delegate to uv, and the test case that fakes it."""

import subprocess  # nosec
from itertools import pairwise, repeat
from typing import ClassVar, Final, NoReturn, override
from unittest.mock import DEFAULT, Mock, patch
lazy from collections.abc import Callable, Mapping, Sequence
lazy from pathlib import Path

from update_time.io.log import Logger
from update_time.primitives.command import Command

from shared.tests.file_mocks import FakeFiles
from tests.http_mocks import patch_get
from tests.process_mocks import RunStub, executed_commands
from tests.update_time.base_test_cases import ExecutablesOnPathTestCase
from tests.update_time.io.log_fields import published_version
from tests.update_time.package_managers.python.uv.uv_settings import UNSET_EXCLUDE_NEWER, uv_settings_answer
from tests.update_time.sources.pypi_answers import UPLOAD_TIME_WITHOUT_CHANGELOG, pypi_answer, pypi_index, yanked_file

from .scanning import ScanTestCase

# The lock after that `UvLockTestCase.files_after_update` takes for a uv lock that fails.
LOCK_FAILS: Final[None] = None


# What uv lock writes to stderr where the pins contradict each other.
NO_SOLUTION: Final[str] = "error: No solution found when resolving dependencies"

# What the log renders for version 1.1, whose changelog PyPI does not name in `files_after_update`.
NEW_VERSION: Final[str] = published_version("1.1", UPLOAD_TIME_WITHOUT_CHANGELOG)
# The command that asks uv for its version.
UV_VERSION: Final[Command] = Command("uv", "--version")


class UvLockTestCase(ScanTestCase, ExecutablesOnPathTestCase):
    """Base for the tests that run an updater delegating to uv, with uv lock faked."""

    manifest: ClassVar[Path]
    lock_file: ClassVar[Path]
    # The word that marks the command upgrading the lock, rather than locking the files as written.
    upgrade_word: ClassVar[str] = "--upgrade"
    locks: list[tuple[Command, dict[Path, str]]]
    configured_exclude_newer = UNSET_EXCLUDE_NEWER
    printed_uv_version = "uv 0.14.0 (5fa93ac02 2026-12-17 aarch64-apple-darwin)"  # What `uv --version` prints

    @override
    def setUp(self) -> None:
        """Start each test with the scan, the registry, and the commands patched."""
        super().setUp()
        self.mock_get = self.enterContext(patch_get())
        self.mock_run = self.enterContext(patch("subprocess.run"))

    def yank_releases(self, *versions: str) -> None:
        """Have PyPI's Index API list the releases of `package`, each yanked, and its JSON API answer as usual."""
        index = pypi_index(*versions, files=[yanked_file(f"package-{version}.tar.gz") for version in versions])
        self.mock_get.side_effect = lambda url, **_options: index if "/simple/" in url else pypi_answer(url)

    def flag_passed_per_lock(self, flag: str) -> list[bool]:
        """Return, for each uv lock the run started, in order, whether it passed the flag."""
        return [flag in command for command in uv_locks(self.mock_run)]

    def package_cutoffs_per_lock(self) -> list[list[str]]:
        """Return, for each uv lock the run started, in order, the package cutoffs it passed."""
        return [
            [value for option, value in pairwise(command) if option == "--exclude-newer-package"]
            for command in uv_locks(self.mock_run)
        ]

    def assert_no_changelog_requested(self) -> None:
        """Assert that the run asked PyPI for its index alone, which dates the versions, and not for a changelog."""
        requests = [request.args[0] for request in self.mock_get.call_args_list]
        self.assertEqual([url for url in requests if "/simple/" not in url], [])

    def assert_not_checked(self, files: Mapping[Path, str]) -> FakeFiles:
        """Assert that a run over the files neither checks their marked pin nor reports its marker, and return them."""
        self.mock_get.reset_mock()
        left = self.files_after_update(files, None)
        self.mock_get.assert_not_called()
        self.assert_none_logged(Logger.recognised_marker, "recognised marker")
        return left

    def files_after_update(
        self,
        files: Mapping[Path, str],
        lock_after: str | tuple[str | None, ...] | None,
        *,
        discovered: Sequence[Path] = (),
        lock_as_written: str | None = None,
    ) -> FakeFiles:
        """Update the files that the scan discovers, the manifest where the test names none, and return the files.

        Each lock from the first upgrade on writes the lock after, or fails for `LOCK_FAILS`, and a tuple
        gives the lock after of each of them in turn. uv writes past the write errors the files hold, since it is a
        process of its own.
        """
        fake_files = files if isinstance(files, FakeFiles) else FakeFiles(files)
        locks_after = iter(lock_after) if isinstance(lock_after, tuple) else repeat(lock_after)
        self.locks = []

        def uv_lock(command: Command) -> Mock:
            as_written = (
                not any(self.upgrade_word in locked for locked, _files in self.locks)
                and self.upgrade_word not in command
            )
            self.locks.append((command, dict(fake_files)))
            if as_written:
                if lock_as_written is not None:
                    fake_files[self.lock_file] = lock_as_written
                return DEFAULT
            if (lock := next(locks_after)) is None:
                failing_uv_lock()
            fake_files[self.lock_file] = lock
            return DEFAULT

        self.mock_run.side_effect = self._answering_queries(uv_lock)
        self.mock_run.return_value = Mock(stdout="", stderr="")
        self.mock_get.side_effect = self.mock_get.side_effect or pypi_answer
        self.mock_glob.return_value = list(discovered) or [self.manifest]
        with fake_files.patched():
            self.update()
        return fake_files

    def _answering_queries(self, uv_lock: Callable[[Command], Mock]) -> RunStub:
        """Return the stub of uv lock, answering a command that asks about the manager as the manager does."""

        def stub(command: Command, *_arguments: object, **_options: object) -> Mock:
            answer = self.answer_to_query(command)
            return uv_lock(command) if answer is None else answer

        return stub

    def answer_to_query(self, command: Command) -> Mock | None:
        """Return what the manager answers to a command that asks about it rather than locking, or else None."""
        if command == UV_VERSION:
            return Mock(stdout=f"{self.printed_uv_version}\n", stderr="")
        return uv_settings_answer(self.configured_exclude_newer) if _asks_for_settings(command) else None

    def update(self) -> None:
        """Run the updater."""
        raise NotImplementedError

    def updated_with_failing_lock(self, contents: str, lock: str | None = None) -> FakeFiles:
        """Update the manifest holding the contents, beside the lock if any, with every uv lock failing."""
        files = FakeFiles({self.manifest: contents} | ({} if lock is None else {self.lock_file: lock}))
        self.mock_run.side_effect = self._answering_queries(failing_uv_lock)
        self.mock_get.side_effect = pypi_answer
        self.mock_glob.return_value = [self.manifest]
        with files.patched():
            self.update()
        return files

    def text_locked_with_upgrade(self) -> str:
        """Return the text the manifest held when the update upgraded the lock."""
        return next(files[self.manifest] for command, files in self.locks if self.upgrade_word in command)


def uv_locks(run: Mock) -> list[Command]:
    """Return the uv lock commands the mock of `subprocess.run` received, in the order of the calls."""
    return [
        command
        for command in executed_commands(run)
        if command[:2] == ("uv", "lock") and not _asks_for_settings(command)
    ]


def failing_uv_lock(*_arguments: object, **_options: object) -> NoReturn:
    """Fail `uv lock` with the error uv gives for pins that contradict each other."""
    raise subprocess.CalledProcessError(cmd="", returncode=1, output="", stderr=NO_SOLUTION)


def _asks_for_settings(command: Command) -> bool:
    """Return whether the command asks uv for its settings rather than to lock."""
    return "--show-settings" in command
