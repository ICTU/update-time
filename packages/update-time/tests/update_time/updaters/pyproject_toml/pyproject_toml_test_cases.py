"""The base test cases, fixtures, and helpers the tests of the pyproject.toml updater share."""

import subprocess  # nosec
from typing import Final, override
from unittest.mock import Mock, patch
lazy from contextlib import AbstractContextManager
lazy from pathlib import Path

from update_time.primitives.command import Command
from update_time.updaters.update_pyproject_toml import _update_pyproject_tomls

from tests.update_time.fixtures import SCAN_ROOT
from tests.update_time.lock_files.lock_file_contents import locked_package
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.package_managers.python.printed_versions import PRINTED_MINIMUM_VERSIONS
from tests.update_time.updaters.scanning import PYPROJECT_TOML
from tests.update_time.updaters.uv_lock import UvLockTestCase
lazy from shared.tests.file_mocks import FakeFiles

# The commands that ask Poetry and pip-compile for their version.
POETRY_VERSION: Final[Command] = Command("poetry", "--version")
_PIP_COMPILE_VERSION: Final[Command] = Command("pip-compile", "--version")
# The commands that ask PDM for its version, and for the cutoff its config holds.
PDM_VERSION: Final[Command] = Command("pdm", "--version")
PDM_CONFIG: Final[Command] = Command("pdm", "config", "strategy.exclude-newer")

# An empty `[tool.uv]` table, which marks a pyproject.toml without a uv.lock beside it as a uv project.
UV_TABLE: Final[str] = "[tool.uv]\n"

# A `[tool.uv]` table holding uv_build's settings alone.
UV_BUILD_BACKEND_TABLE: Final[str] = '[tool.uv.build-backend]\nmodule-name = "x"\n'

# A `[tool.pdm]` table holding PDM's `distribution` setting, which names PDM as the manager of the project.
PDM_TABLE: Final[str] = "[tool.pdm]\ndistribution = true\n"

# A `[tool.pdm]` table holding pdm-backend's settings alone.
PDM_BUILD_BACKEND_TABLE: Final[str] = '[tool.pdm.build]\nincludes = ["x"]\n[tool.pdm.version]\nsource = "scm"\n'

# The root of a PDM workspace at the scan root, which includes `member` and only names itself.
PDM_ROOT: Final[str] = '[project]\nname = "root"\n[tool.pdm.workspace]\nmembers = ["member"]\n'

# A `[tool.poetry]` table, which poetry-core reads its settings from.
POETRY_TABLE: Final[str] = '[tool.poetry]\nname = "x"\n'

# The lock files of uv, Poetry, and PDM beside the pyproject.toml at the root of the scan.
UV_LOCK: Final[Path] = SCAN_ROOT / "uv.lock"
POETRY_LOCK: Final[Path] = SCAN_ROOT / "poetry.lock"
PDM_LOCK: Final[Path] = SCAN_ROOT / "pdm.lock"

# A workspace root at the root of the scan includes `member`, which declares its dependencies in this pyproject.toml.
MEMBER: Final[Path] = SCAN_ROOT / "member/pyproject.toml"

# A workspace root that includes `member` and `other`, and sources `other` from the workspace.
ROOT_SOURCING_OTHER: Final[str] = (
    '[tool.uv.workspace]\nmembers = ["member", "other"]\n\n[tool.uv.sources]\nother = { workspace = true }\n'
)


def locked_project(contents: str) -> dict[Path, str]:
    """Return a pyproject.toml holding the contents, beside a uv.lock that locks `package` at 1.0."""
    return {PYPROJECT_TOML: contents, UV_LOCK: uv_lock_contents("1.0")}


def uv_lock_contents(
    version: str, package: str = "package", project_source: str = ".", group: tuple[str, str] | None = None
) -> str:
    """Return a uv.lock that locks the package at the version, for the project at the source the lock names.

    The project's entry lists the package among its dependencies, or under the table and the group given.
    """
    project = f'[[package]]\nname = "project"\nversion = "0"\nsource = {{ virtual = "{project_source}" }}\n'
    dependency = f'[{{ name = "{package}" }}]'
    listed = f"dependencies = {dependency}" if group is None else f"[package.{group[0]}]\n{group[1]} = {dependency}"
    return f"version = 1\n\n{project}{listed}\n\n{locked_package(package, version)}"


def forked_uv_lock(below_python_3_12: str, from_python_3_12: str) -> str:
    """Return a uv.lock that locks `package` for the project at one version below Python 3.12, and at another from it.

    It also locks `package` at 1.0 for `other`, a dependency of the project that needs that version.
    """
    project = '[[package]]\nname = "project"\nversion = "0"\nsource = { virtual = "." }\ndependencies = [\n'
    project += '    { name = "other" },\n'
    forks = ((below_python_3_12, "python_full_version < '3.12'"), (from_python_3_12, "python_full_version >= '3.12'"))
    for version, marker in forks:
        project += f'    {{ name = "package", version = "{version}", marker = "{marker}" }},\n'
    packages = "\n".join(locked_package("package", version) for version in ("1.0", below_python_3_12, from_python_3_12))
    other = '[[package]]\nname = "other"\nversion = "1"\ndependencies = [{ name = "package", version = "1.0" }]\n'
    return f"version = 1\n\n{project}]\n\n{other}\n{packages}"


def workspace_above_the_scan(member: str) -> dict[Path, str]:
    """Return the pyproject.toml of `member`, and of a workspace root that includes it and declares a dependency."""
    return {PYPROJECT_TOML: root_declaring("other==1.0"), MEMBER: member}


def root_declaring(spec: str) -> str:
    """Return a workspace root that includes `member` and declares the dependency."""
    return f'[project]\nname = "root"\ndependencies = ["{spec}"]\n[tool.uv.workspace]\nmembers = ["member"]\n'


def pdm_workspace_above_the_scan(member: str) -> dict[Path, str]:
    """Return the pyproject.toml of `member`, and of the PDM workspace root that includes it, beside a pdm.lock."""
    return {PYPROJECT_TOML: PDM_ROOT, PDM_LOCK: locked_package("package", "1.0"), MEMBER: member}


def scan_from_the_member() -> AbstractContextManager[Mock]:
    """Return a patch that makes the directory of `member` the scan root, which leaves the workspace root out."""
    return patch("pathlib.Path.cwd", return_value=MEMBER.parent)


class PyprojectTomlTestCase(UvLockTestCase):
    """Base for the tests that run the pyproject.toml updater with uv lock faked."""

    manifest = PYPROJECT_TOML
    lock_file = UV_LOCK
    # What `poetry config solver.min-release-age` prints: 0 where nothing sets a cooldown.
    configured_cooldown = "0"
    # What `poetry config solver.min-release-age-exclude` prints, or None where it fails.
    configured_exclusions: str | None = "null"
    printed_poetry_version = "Poetry (version 2.5.3)"  # What `poetry --version` prints
    printed_pdm_version = "PDM, version 2.29.8"  # What `pdm --version` prints
    configured_pdm_cutoff: str | None = None  # What `pdm config strategy.exclude-newer` prints, or None where it fails
    # What a config command fails with, where what it prints is None.
    config_error = "[NoConfigError]: No such config key: 'strategy.exclude-newer'"

    @override
    def setUp(self) -> None:
        """Start each test with `configure_cooldown` stubbed out: the uv package manager's tests pin what it writes."""
        super().setUp()
        self.configure_cooldown = self.enterContext(
            patch("update_time.package_managers.python.uv.lock.configure_cooldown")
        )

    @override
    def answer_to_query(self, command: Command) -> Mock | None:
        """Return what Poetry or PDM answers when asked for its cooldown or its version, and else what uv answers."""
        printed = {
            POETRY_VERSION: self.printed_poetry_version,
            Command("poetry", "config", "solver.min-release-age"): self.configured_cooldown,
            Command("poetry", "config", "solver.min-release-age-exclude"): self.configured_exclusions,
            PDM_VERSION: self.printed_pdm_version,
            PDM_CONFIG: self.configured_pdm_cutoff,
            _PIP_COMPILE_VERSION: PRINTED_MINIMUM_VERSIONS["pip-compile"],
        }
        if command in printed:
            if printed[command] is None:
                raise subprocess.CalledProcessError(1, command, "", self.config_error)
            return Mock(stdout=f"{printed[command]}\n", stderr="")
        return super().answer_to_query(command)

    @override
    def walk(self) -> Mock:
        """Return a walk that finds the paths its return value holds, each where the pattern it walks for matches."""
        walk = Mock(return_value=[])
        walk.side_effect = lambda pattern, **_kwargs: [path for path in walk.return_value if path.match(pattern)]
        return walk

    @override
    def update(self) -> None:
        """Run the pyproject.toml updater."""
        _update_pyproject_tomls()

    def assert_left_alone(self, mock_file: Mock) -> None:
        """Assert that the run neither ran a command nor asked a source, and did not write the file."""
        self.mock_run.assert_not_called()
        self.mock_get.assert_not_called()
        mock_file.write_text.assert_not_called()


class UpdatedPyprojectTomlTestCase(PyprojectTomlTestCase):
    """Base for the tests of the pins a run moves, with the checks over the dependencies stubbed out."""

    @override
    def setUp(self) -> None:
        """Start each test with the checks stubbed out, since `test_python_dependency_checks.py` tests them."""
        super().setUp()
        self.enterContext(patch("update_time.updaters.update_pyproject_toml.warn_about_python_dependencies", Mock()))

    def updated_pin(self, *, package: str = "package", marker: str = "", latest: str = "1.1") -> FakeFiles:
        """Update a pyproject.toml whose only dependency pins the package on 1.0, which uv lock moves to the latest."""
        files = {PYPROJECT_TOML: pyproject(f"{package}==1.0", marker=marker), UV_LOCK: uv_lock_contents("1.0", package)}
        return self.files_after_update(files, uv_lock_contents(latest, package))
