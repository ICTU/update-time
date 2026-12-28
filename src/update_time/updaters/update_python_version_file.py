"""Python version file updater bumps the CPython version pinned in `.python-version` files within `requires-python`."""

from functools import cache
from typing import Final
lazy from pathlib import Path

from update_time.domain.bound import pep_440_bound
from update_time.domain.file_type import PYTHON_VERSION_FILE
from update_time.io.filesystem import glob_for, nearest_path
from update_time.io.log import REQUIRES_PYTHON, FileContent, Logger, get_logger
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.manifests.python_version import PYTHON, PYTHON_VERSION_REFERENCE
from update_time.package_managers.python.uv.workspace import uv_workspace_pyproject_tomls
from update_time.updaters.runtime_version_files import RuntimeVersionFiles
lazy from update_time.domain.reference import Reference

_LOG: Final[Logger] = get_logger("python version file")

_PYTHON_VERSION_FILES: Final[RuntimeVersionFiles] = RuntimeVersionFiles(
    regexp=PYTHON_VERSION_REFERENCE, runtime=PYTHON, version_range=REQUIRES_PYTHON, bound=pep_440_bound, log=_LOG
)


def _update_python_version_files() -> None:
    """Update the CPython version in all `.python-version` files found recursively from the start directory."""
    for version_file in glob_for(PYTHON_VERSION_FILE):
        _PYTHON_VERSION_FILES.update(version_file, _requires_pythons(version_file.parent))


def _requires_pythons(directory: Path) -> list[Reference]:
    """Return the `requires-python` of each project in the workspace of the nearest pyproject.toml: what uv checks.

    The nearest pyproject.toml at or above the directory is the project uv runs the entry for.
    """
    if (pyproject_toml := nearest_path(directory, "pyproject.toml")) is None:
        return []
    projects = uv_workspace_pyproject_tomls(pyproject_toml)
    return [requires_python for project in projects if (requires_python := _requires_python(project)) is not None]


@cache
def _requires_python(pyproject_toml: Path) -> Reference | None:
    """Return the `requires-python` of the project, warning where it cannot be read or is not a version specifier."""
    try:
        requires_python = PyprojectToml(pyproject_toml).requires_python()
    except (OSError, UnicodeDecodeError) as error:
        _LOG.unreadable_file(pyproject_toml, error, FileContent.REQUIRES_PYTHON)
        return None
    return None if requires_python is None else _PYTHON_VERSION_FILES.readable(requires_python)


if __name__ == "__main__":
    _update_python_version_files()
