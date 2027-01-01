"""The base test case, fixtures, and helpers the tests of the requirements.txt updater share."""

from typing import Final, override
from unittest.mock import Mock, patch
lazy from collections.abc import Iterable, Mapping
lazy from pathlib import Path

from update_time.package_managers.python.requirements_compiler import RequirementsCompiler
from update_time.updaters.update_requirements_txt import _update_requirements_txts
lazy from update_time.formats.json import JSON
lazy from update_time.primitives.command import Command

from shared.tests.file_mocks import FakeFiles
from tests.http_mocks import patch_get, requested_urls
from tests.update_time.base_test_cases import ExecutablesOnPathTestCase
from tests.update_time.io.log_fields import published_version
from tests.update_time.lock_files.lock_file_contents import (
    COMPILED_FILE,
    WORKING_DIRECTORY,
    requirements_compiled_by_uv,
)
from tests.update_time.manifests.manifest_contents import requirements_file
from tests.update_time.package_managers.python.printed_versions import PRINTED_MINIMUM_VERSIONS
from tests.update_time.sources.pypi_answers import PYPI_OLD_UPLOAD, dated_pypi_index, pypi_index, pypi_release
from tests.update_time.updaters.fixtures import PYPI_PAST_COOLDOWN_UPLOAD
from tests.update_time.updaters.scanning import ScanTestCase

PUBLISHED: Final[str] = published_version("1.1", PYPI_PAST_COOLDOWN_UPLOAD)

# A pyproject.toml in the working directory, and a requirements file that uv compiled from it, pinning `flask==1.0`.
PYPROJECT_TOML_SOURCE: Final[Path] = WORKING_DIRECTORY / "pyproject.toml"
COMPILED_FROM_PYPROJECT: Final[str] = requirements_compiled_by_uv("pyproject.toml")


def uv_workspace_root_files(members: str) -> dict[Path, str]:
    """Return a uv workspace root in the working directory, including the members, beside the uv.lock it keeps."""
    return {
        PYPROJECT_TOML_SOURCE: f'[project]\nname = "root"\n[tool.uv.workspace]\nmembers = ["{members}"]\n',
        WORKING_DIRECTORY / "uv.lock": "",
    }


class RequirementsTxtTestCase(ScanTestCase, ExecutablesOnPathTestCase):
    """Base for the tests that run the requirements.txt updater, with PyPI patched."""

    working_directory = WORKING_DIRECTORY
    # What each tool prints when asked for its version: its minimum, unless a test sets another.
    printed_versions: Mapping[str, str] = PRINTED_MINIMUM_VERSIONS

    @override
    def setUp(self) -> None:
        """Patch PyPI, and stub out the recompile, so a run is asked for without starting a compiler."""
        super().setUp()
        self.mock_get = self.enterContext(patch_get())
        self.mock_recompile = self.enterContext(patch.object(RequirementsCompiler, "recompile", autospec=True))
        self.mock_run = self.enterContext(patch("subprocess.run", side_effect=self.printed_version))

    def printed_version(self, command: Command, /, **_options: object) -> Mock:
        """Answer the tool's version query with the version the test has it print."""
        return Mock(stdout=f"{self.printed_versions[command[0]]}\n", stderr="")

    def updated(self, contents: str, answers: list[Mock]) -> Mock:
        """Return the requirements file holding the contents, once the run updated it against the PyPI answers."""
        requirements_txt = self.discovered_requirements_txt(contents)
        self.mock_get.side_effect = answers
        _update_requirements_txts()
        return requirements_txt

    def discovered_requirements_txt(self, contents: str) -> Mock:
        """Return the single requirements file the scan discovers, holding the contents."""
        requirements_txt = requirements_file(contents)
        self.mock_glob.return_value = [requirements_txt]
        return requirements_txt

    def stale_pypi(
        self, *versions: str, upload_time: str = PYPI_OLD_UPLOAD, project_status: Mapping[str, JSON] | None = None
    ) -> list[Mock]:
        """Return a mock Index API response listing the versions and a distribution file with the given upload time."""
        return [dated_pypi_index(*versions, upload_time=upload_time, project_status=project_status)]

    def queried_packages(self) -> list[str]:
        """Return the packages whose PyPI index was fetched, in the order they were fetched."""
        pypi_index_url = "https://pypi.org/simple/"
        urls = [url for url in requested_urls(self.mock_get) if url.startswith(pypi_index_url)]
        return [url.removeprefix(pypi_index_url).removesuffix("/") for url in urls]

    def run_update(  # noqa: PLR0913 — the files, and what the scan and PyPI answer
        self,
        files: Mapping[Path, str],
        *,
        discovered: Iterable[Path] = (COMPILED_FILE,),
        directories: Iterable[Path] = (),
        responses: list | None = None,
        read_errors: Mapping[Path, Exception] | None = None,
        failing_writes: Iterable[OSError] = (),
    ) -> FakeFiles:
        """Run the update over the files, PyPI giving the responses, and return the files the run left.

        Without responses, PyPI offers flask 1.1 over 1.0. Reading a file named in the read errors raises its error,
        and the first writes raise the failing writes' errors.
        """
        fake_files = FakeFiles(files, directories=directories, failing_writes=failing_writes)
        fake_files.read_errors = dict(read_errors or {})
        self.mock_recompile.reset_mock()  # So a case of a table sees only the recompiles its own run asked for
        self.mock_glob.return_value = list(discovered)
        self.mock_get.side_effect = self.pypi("1.0", "1.1", bump=True) if responses is None else responses
        with fake_files.patched():
            _update_requirements_txts()
        return fake_files

    def pypi(
        self,
        *versions: str,
        bump: bool = False,
        upload_time: str = PYPI_PAST_COOLDOWN_UPLOAD,
        project_status: Mapping[str, JSON] | None = None,
    ) -> list:
        """Return mock PyPI responses: the Index API versions, plus the newest's date and metadata for a bump."""
        if not bump:
            return [pypi_index(*versions, project_status=project_status)]
        return [dated_pypi_index(*versions, upload_time=upload_time, project_status=project_status), pypi_release()]

    def assert_recompiled(self, *compiled_files: Path) -> None:
        """Assert that the run handed exactly the compiled files to the recompile, in order."""
        recompiled = [call.args[0].compiled.path for call in self.mock_recompile.call_args_list]
        self.assertEqual(recompiled, list(compiled_files))
