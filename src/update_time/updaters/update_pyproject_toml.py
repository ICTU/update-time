"""Find pyproject.toml files, check their dependencies, and update those of the files uv or Poetry runs for."""

from typing import Final

from update_time.domain.file_type import PYPROJECT_TOML, REQUIREMENTS_TXT
from update_time.formats.parse_error import parse_error
from update_time.formats.toml import FORMAT, parse
from update_time.io.file import readable_text
from update_time.io.filesystem import glob_for
from update_time.io.log import SILENT_LOGGER, FileContent, Logger, get_logger
from update_time.manifests import pyproject_toml as pyproject_toml_manifest
from update_time.manifests.pyproject_config import from_table
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.manifests.requirements_txt_source import is_pyproject_toml
from update_time.markers.report import report_markers
from update_time.package_managers.python.manager_choice import PythonManager, manager_choice
from update_time.package_managers.python.pdm.pdm import update_pdm_projects
from update_time.package_managers.python.poetry import update_poetry_projects
from update_time.package_managers.python.requirements_txt_files import requirements_txt_files
from update_time.package_managers.python.uv.lock import update_workspaces
from update_time.package_managers.python.uv.workspace import declarations_of
from update_time.updaters.uv_pins import warn_about_pins
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml

_LOG: Final[Logger] = get_logger("pyproject.toml")


def _update_pyproject_tomls() -> None:
    """Find the pyproject.toml files, check their pins, and update the pins and lock of each that a manager manages.

    Where uv, Poetry, or PDM cannot lock the new pins, each pyproject.toml the run rewrote gets back the pins it held
    before. A file whose manager is not on the path or too old is not checked, and neither is a file without a manager
    whose compiled file's tool is not on the path or too old.
    """
    pyproject_tomls: list[PyprojectToml] = []
    projects_to_update: dict[PythonManager, list[PyprojectToml]] = {manager: [] for manager in PythonManager}
    projects_left_as_they_are: dict[PythonDependencyToml, MarkerPolicy[Declaration]] = {}
    requirements_txts = requirements_txt_files(
        glob_for(REQUIREMENTS_TXT), SILENT_LOGGER, compiled_from=is_pyproject_toml
    )
    for path in glob_for(PYPROJECT_TOML):
        if path in requirements_txts.pyproject_tomls_left_alone:
            continue
        _LOG.path(path)
        if (text := readable_text(path, _LOG, FileContent.DEPENDENCIES)) is None:
            continue
        if (table := parse(text)) is None:
            _LOG.unreadable_file(path, parse_error(FORMAT), FileContent.DEPENDENCIES)
        elif (config := from_table(table)) is None:
            _LOG.unreadable_file(path, parse_error(pyproject_toml_manifest.FORMAT), FileContent.DEPENDENCIES)
        elif (choice := manager_choice(path, config)) is not None:
            pyproject_toml = PyprojectToml(path)
            pyproject_tomls.append(pyproject_toml)
            if isinstance(choice, PythonManager):
                projects_to_update[choice].append(pyproject_toml)
            else:
                projects_left_as_they_are[pyproject_toml] = choice
    updated = {
        **update_workspaces(projects_to_update[PythonManager.UV], _LOG),
        **update_poetry_projects(projects_to_update[PythonManager.POETRY], _LOG),
        **update_pdm_projects(projects_to_update[PythonManager.PDM], _LOG),
    }
    updated_policies = {file: result.policy for file, result in updated.items()}
    policies = {
        file: requirements_txts.source_policy(file.path, policy)
        for file, policy in {**updated_policies, **projects_left_as_they_are}.items()
    }
    for project in projects_left_as_they_are:
        report_markers(declarations_of(project), _LOG, policies[project])
    recorded_versions = {file: result.recorded_versions for file, result in updated.items()}
    warn_about_pins(
        pyproject_tomls,
        _LOG,
        policies,
        left_out=requirements_txts.updates_the_pin,
        recorded_versions=recorded_versions,
    )


if __name__ == "__main__":
    _update_pyproject_tomls()
