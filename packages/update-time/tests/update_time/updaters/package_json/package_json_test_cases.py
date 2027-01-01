"""Base test cases, fixtures, and helpers the tests of the package.json updater share."""

import json
import os
from pathlib import Path
from typing import ClassVar, Final, cast, override
from unittest.mock import (
    Mock,
    _Call,  # simplint: ignore[private-import-path] # no public call type
    call,
    patch,
)
from urllib.parse import urlparse
lazy from collections.abc import Mapping
lazy from datetime import datetime

from update_time.domain.cooldown import COOLDOWN
from update_time.io.log import (
    FileContent,
    Logger,
    NotRunCause,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _FieldValue,  # simplint: ignore[private-import-path] # annotates with it
    _locked_version,
)
from update_time.primitives.command import Command
from update_time.primitives.location import Location
from update_time.primitives.timestamp import SECONDS_PER_DAY
from update_time.updaters.update_package_json import _update_package_jsons

from shared.tests.file_mocks import FakeFiles
from tests.http_mocks import mock_response, patch_get
from tests.process_mocks import SUBPROCESS_RUN_OPTIONS, RunAnswer, RunStub, executed_commands
from tests.update_time.base_test_cases import ExecutablesOnPathTestCase
from tests.update_time.fixtures import FRESH_DATE, SCAN_ROOT
from tests.update_time.io.log_fields import not_run, published_version
from tests.update_time.lock_files.lock_file_contents import bun_lock_contents
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.github_answers import github_release_json
from tests.update_time.sources.npm_answers import npm_registry
from tests.update_time.updaters.scanning import ScanTestCase, discovered_file

# The cooldown option Update-time passes bun by default.
_BUN_COOLDOWN_OPTION: Final[str] = f"--minimum-release-age={COOLDOWN.default * SECONDS_PER_DAY}"

# When the registry fixture below says version 1.1 was published.
_PUBLICATION_TIME: Final[str] = "20260530T10:26:45.543Z"
PUBLISHED_1_1: Final[str] = published_version("1.1", _PUBLICATION_TIME)


def package_lookup_responses() -> Mock:
    """Return a `Session.get` mock for the npmjs/GitHub lookups that describe an update to version 1.1.

    After a manager reports a package updated to 1.1, Update-time resolves its changelog and push date: the npm
    registry's package document names the repository and dates the version, and GitHub serves its releases. Each
    request is answered by the URL it names, so the answers do not depend on how many of them the lookups' caches
    already hold.
    """

    def serve(url: str, **_kwargs: object) -> Mock:
        parsed = urlparse(url)
        if parsed.hostname == "registry.npmjs.org":
            repository = {"url": "https://github.com/package/1.1"}
            return mock_response({"time": {"1.1": _PUBLICATION_TIME}, "versions": {"1.1": {"repository": repository}}})
        if parsed.path.endswith("/releases"):
            return mock_response([github_release_json("v1.1", body="Changelog")])
        unexpected = f"No answer for a request for {url}"
        raise AssertionError(unexpected)

    return Mock(side_effect=serve)


# A workspace root's package.json that declares its members under `packages/`, but does not declare a dependency.
WORKSPACE_ROOT_WITHOUT_DEPENDENCIES: Final[str] = '{\n  "workspaces": ["packages/*"]\n}\n'


YARN_VERSION: Final[Command] = Command("yarn", "--version")


# The variables Update-time adds to the environment of every yarn command.
YARN_ENVIRONMENT: Final[frozendict[str, str]] = frozendict({"NO_COLOR": "1"})


# What `yarn --version` prints where modern yarn runs.
_MODERN_YARN_VERSION: Final[Mock] = Mock(stdout="4.18.1\n")


def registry_publishing_version_1_1() -> Mock:
    """Return a `Session.get` mock answering every request with an npm registry document publishing version 1.1."""
    return Mock(return_value=npm_registry({"1.1": _PUBLICATION_TIME}))


# A package.json with an exact pin on the version that `registry_publishing_a_young_version` publishes.
YOUNG_PIN: Final[str] = '{"dependencies": {"young": "1.1.0"}}'


def registry_publishing_a_young_version() -> Mock:
    """Return a `Session.get` mock answering every request with a document that dates 1.1.0 within the cooldown."""
    return Mock(return_value=npm_registry({"1.1.0": FRESH_DATE.isoformat()}))


# A package.json section declaring a git dependency: the package manager runs for it, and the checks pass it over.
GIT_DEPENDENCY: Final[frozendict[str, dict[str, str]]] = frozendict(
    {"devDependencies": {"bats": "git+https://github.com/calj/bats.git"}}
)


# A package.json declaring package with the range ^1.0.0, on line 3.
PACKAGE_RANGE: Final[str] = '{\n  "dependencies": {\n    "package": "^1.0.0"\n  }\n}\n'


# The fields npm's rewrite of minimatch's range to ^3.1.5 is logged with, where the lock file held 3.1.5 already.
MINIMATCH_REWRITE: Final[frozendict[str, str]] = frozendict(
    {
        "dependency": "minimatch",
        "range": "^3.1.2",
        "new_range": "^3.1.5",
        "version": "3.1.5",
    }
)

# The log fields of a rewrite of package's range from ^1.0.0 to ^1.1.0, with 1.1 in the lock file already.
PACKAGE_REWRITE: Final[frozendict[str, str]] = frozendict(
    {
        "dependency": "package",
        "range": "^1.0.0",
        "new_range": "^1.1.0",
        "version": "1.1",
    }
)


# What a package.json holds that cannot be read, and the error reading it raises.
UNREADABLE: Final[str] = "{"
UNREADABLE_ERROR: Final[json.JSONDecodeError] = json.JSONDecodeError(
    "Expecting property name enclosed in double quotes", UNREADABLE, 1
)


class PatchedScanTestCase(ScanTestCase):
    """Base for the tests that scan package.json files, with the walk of the scan and the commands it runs patched."""

    run_side_effect: ClassVar[type[Exception] | None] = None

    @override
    def setUp(self) -> None:
        """Start each test with the walk of the scan and the commands patched."""
        super().setUp()
        self.mock_run = self.enterContext(patch("subprocess.run", side_effect=self.run_side_effect))

    @override
    def walk(self) -> Mock:
        """Return a walk that finds the paths its return value holds where it looks for package.json files."""
        walk = Mock(return_value=[])
        walk.side_effect = lambda pattern, **_kwargs: walk.return_value if pattern == "package.json" else []
        return walk

    def assert_bun_updated(self, *, cooldown: bool = True, directory: Path = SCAN_ROOT) -> None:
        """Assert that bun updated every workspace once, from the directory (with the cooldown option when expected)."""
        update = Command("bun", "update", "-r", *([_BUN_COOLDOWN_OPTION] if cooldown else []))
        self.assertEqual(executed_commands(self.mock_run), [Command("bun", "--version"), update])
        self.mock_run.assert_called_with(update, **SUBPROCESS_RUN_OPTIONS, cwd=directory)


class _CheckedPackageJsonTestCase(PatchedScanTestCase):
    """Base for the tests that check the dependencies the scan finds, against registry answers the test sets."""

    @override
    def setUp(self) -> None:
        """Start each test with the registry patched."""
        super().setUp()
        self.get = self.enterContext(patch_get())


class PackageJsonFilesTestCase(ExecutablesOnPathTestCase):
    """Base for the tests that read and write package.json files in a file system in memory."""

    lock_file_name: ClassVar[str]

    @override
    def setUp(self) -> None:
        """Start each test with a file system in memory holding the lock file of a project in the root directory."""
        super().setUp()
        self.files = FakeFiles(self.lock_file(SCAN_ROOT))
        self.enterContext(self.files.patched())

    def lock_file(self, directory: Path) -> dict[Path, str]:
        """Return the lock file of the package manager under test in the directory, as a file system holds it."""
        return {directory / self.lock_file_name: ""}

    def write_package_json(self, contents: str, directory: Path = SCAN_ROOT) -> Path:
        """Write a package.json with the contents in the directory, where the walk finds it, and return its path."""
        path = directory / "package.json"
        self.files[path] = contents
        if path not in (walked := cast("Mock", Path.rglob).return_value):
            walked.append(path)
        return path

    def assert_range_rewrite_logged(self, **fields: _FieldValue) -> None:
        """Assert that the rewrite of a range was the only record logged at its level, with the given fields."""
        self.assert_logged(Logger.range_rewrite, **range_rewrite_fields(**fields))

    def assert_unreadable_package_json_warned(self, path: Path, error: Exception = UNREADABLE_ERROR) -> None:
        """Assert that a warning about the unreadable package.json was the only one logged, with the error."""
        self.assert_unreadable_file_logged(path, FileContent.DEPENDENCY_LINES, error)

    def assert_no_range_rewrite_logged(self) -> None:
        """Assert that no rewrite of a range was logged."""
        self.assert_none_logged(Logger.range_rewrite, "range rewrite")

    def update_stub(self, path: Path, saved: str, results: list) -> RunStub:
        """Return a `subprocess.run` stub that answers with the results and saves the file on an update."""
        answers = iter(results)

        def run(command: Command, **_kwargs: object) -> Mock:
            """Answer the next run, raising an error as the run's answer, and save the file on an update."""
            if command[1] == "update":
                self.files[path] = saved
            if isinstance(answer := next(answers), BaseException):
                raise answer
            return answer

        return run


def range_rewrite_fields(**fields: _FieldValue) -> _Fields:
    """Return the fields of the report that a range was rewritten, wording the version the lock file held as it does."""
    version = cast("str", fields.pop("version", ""))  # Popped first, so the fields below no longer hold it
    return {**fields, "locked": _locked_version(version)}


class UpdatedPackageJsonTestCase(PatchedScanTestCase, PackageJsonFilesTestCase):
    """Base for the tests of a package manager updating the package.json files that the walk of the scan finds."""

    exemption_option: ClassVar[str]  # The option that exempts a package from the cooldown, up to the package

    @override
    def setUp(self) -> None:
        """Start each test with the staleness check switched off, and a registry that deprecates nothing.

        The staleness check makes registry requests of its own. The yank check asks the registry about each version
        the lock records, so a test about something else has the registry answer that it deprecates nothing.
        """
        super().setUp()
        self.enterContext(staleness_disabled())
        self.enterContext(patch_get(Mock(return_value=npm_registry({}))))

    def exemptions(self) -> list[str]:
        """Return what the only update command exempts from the cooldown."""
        [update] = [command for command in executed_commands(self.mock_run) if command[1] == "update"]
        option = self.exemption_option
        return [argument.removeprefix(option) for argument in update if argument.startswith(option)]

    def assert_updated_by_the_workspace_root_logged(self, member: Path, manager: str, root: Path) -> None:
        """Assert that the member was logged as left to the manager's run at the root of its workspace."""
        self.assert_logged_among_others(
            Logger.manager_not_run,
            location=Location(member),
            **not_run(manager, NotRunCause.UPDATED_BY_THE_WORKSPACE_ROOT, root),
        )


def npm_unmoved(locked: Mock) -> list:
    """Return the npm runs of an update that leaves the lock file's versions as the listing holds them."""
    return npm_runs(*listed_update(locked))


def listed_update(before: RunAnswer, after: RunAnswer | None = None) -> list[RunAnswer]:
    """Return the answers of a listing, an update that prints nothing, and a listing after it, the first by default."""
    return [before, Mock(stdout=""), before if after is None else after]


# What a listing prints for a lock without dependencies.
_EMPTY_LISTING: Final[Mock] = Mock(stdout="{}")


def exempting_update(exemptions: RunAnswer, listing: RunAnswer = _EMPTY_LISTING) -> list[RunAnswer]:
    """Return the answers of an update that asks for the exemptions the settings hold, and leaves the lock as it is."""
    return [listing, exemptions, Mock(stdout=""), listing]


# What `npm config get <cooldown key>` prints when the key is not set.
_UNSET_NPM_SETTING: Final[Mock] = Mock(stdout="null\n")


def npm_runs(
    *results: RunAnswer, probes: tuple[RunAnswer, ...] = (_UNSET_NPM_SETTING, _UNSET_NPM_SETTING)
) -> list[RunAnswer]:
    """Prepend the answers of `npm --version`, at its minimum, and of the cooldown probes, by default unset."""
    return [Mock(stdout="11.17.0\n"), *probes, *results]


def assert_manager_called(mock_run: Mock, locked: Command, update: Command, directory: Path) -> None:
    """Assert the manager listed the locked versions, updated, and listed them again, each in the directory."""
    run_kwargs = {**SUBPROCESS_RUN_OPTIONS, "cwd": directory}
    mock_run.assert_has_calls((call(locked, **run_kwargs), call(update, **run_kwargs), call(locked, **run_kwargs)))


def declared_twice(name: str, spec: str, dev_spec: str | None = None) -> str:
    """Return a package.json declaring the dependency under both `dependencies` and `devDependencies`."""
    return f"{json.dumps({'dependencies': {name: spec}, 'devDependencies': {name: dev_spec or spec}}, indent=2)}\n"


# What `bun --version` prints for bun's minimum version.
_BUN_MINIMUM: Final[str] = "1.4.0\n"


def bun_runs(*results: RunAnswer) -> list[RunAnswer]:
    """Prepend the answer of `bun --version`, at its minimum, to the results."""
    return [Mock(stdout=_BUN_MINIMUM), *results]


def bun_answer(command: Command, **_kwargs: object) -> Mock:
    """Answer `bun --version` with bun's minimum version, and any other bun command with nothing."""
    return Mock(stdout=_BUN_MINIMUM if command[1:] == ("--version",) else "")


def pnpm_unmoved(listing: RunAnswer) -> list:
    """Return the pnpm runs of an update that leaves the lock's versions as the listing holds them."""
    return pnpm_runs(*listed_update(listing))


# What `pnpm config get minimumReleaseAge` prints when the key is not set.
_UNSET_PNPM_SETTING: Final[Mock] = Mock(stdout="undefined\n")


def pnpm_runs(*results: object, probe: RunAnswer = _UNSET_PNPM_SETTING) -> list:
    """Prepend the answers of `pnpm --version`, at its minimum, and of the cooldown probe, by default unset."""
    return [Mock(stdout="11.23.0\n"), probe, *results]


def bun_lock_at(**versions: str) -> str:
    """Return a bun.lock whose root declares the packages as ^1.0.0 dependencies, locked at the versions."""
    root = {"dependencies": dict.fromkeys(versions, "^1.0.0")}
    return bun_lock_contents({"": root}, {name: f"{name}@{version}" for name, version in versions.items()})


def yarn_runs(
    *results: RunAnswer, version: RunAnswer = _MODERN_YARN_VERSION, config: RunAnswer | None = None
) -> list[RunAnswer]:
    """Prepend the answers of `yarn --version` and of `yarn config`, by default modern yarn and its default cooldown."""
    return [version, yarn_config() if config is None else config, *results]


def yarn_config(source: str = "<default>") -> Mock:
    """Return what `yarn config` prints where its cooldown setting comes from the source, as a line per setting."""
    settings = [
        {"key": "enableTelemetry", "effective": True, "source": "<default>"},
        {"key": "npmMinimalAgeGate", "effective": 1440, "source": source},
    ]
    return Mock(stdout="".join(f"{json.dumps(setting)}\n" for setting in settings))


def yarn_call(command: Command, variables: Mapping[str, str] | None = None) -> _Call:
    """Return the call running the yarn command in the scan root without color, with the variables added."""
    environment = {**os.environ, **YARN_ENVIRONMENT, **(variables or {})}
    return call(command, **(SUBPROCESS_RUN_OPTIONS | {"env": environment}), cwd=SCAN_ROOT)


class NoUpdateTestCase(_CheckedPackageJsonTestCase, ExecutablesOnPathTestCase):
    """Base for the tests of the checks over the dependencies a package.json declares, run while none is updated."""

    @staticmethod
    def clipboard_contents(marker: str = "", spec: str = "^2.0.11") -> str:
        """Return a package.json depending on `clipboard`, whose entry sits on line 4."""
        field = f',\n  "update-time": {{"dependencies": {{"clipboard": "{marker}"}}}}' if marker else ""
        return f'{{\n  "name": "app",\n  "dependencies": {{\n    "clipboard": "{spec}"\n  }}{field}\n}}\n'

    def run_on_package_json(self, contents: str, published: datetime = FRESH_DATE) -> Mock:
        """Run Update-time on the only package.json, holding the contents, its newest release published then."""
        self.fail_on_any_command()
        self.serve_clipboard(published)
        package_json = discovered_file(self.mock_glob, contents)
        _update_package_jsons()
        return package_json

    def fail_on_any_command(self) -> None:
        """Fail the run on any command."""
        self.mock_run.side_effect = []

    def serve_clipboard(self, published: datetime = FRESH_DATE) -> None:
        """Have the npm registry date `clipboard` 2.0.11, the version `clipboard_contents` depends on."""
        self.get.return_value = mock_response({"time": {"2.0.11": published.isoformat()}})


def find_workspace_files(walk: Mock, *workspace_files: Path | Mock) -> None:
    """Make the walk find the files holding catalogs given, each by its name, as the only files of the scan."""
    walk.side_effect = lambda pattern, **_kwargs: [file for file in workspace_files if file.parts[-1] == pattern]
