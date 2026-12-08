"""Find pyproject.toml files, check their dependencies, and update those of the files uv runs for."""

from typing import TYPE_CHECKING, Final

from update_time.domain.file_type import PYPROJECT_TOML, REQUIREMENTS_TXT
from update_time.formats.toml import FORMAT, parse
from update_time.io.file import readable_text
from update_time.io.filesystem import glob_for
from update_time.io.log import SILENT_LOGGER, FileContent, get_logger
from update_time.manifests import pyproject_toml as pyproject_toml_manifest
from update_time.manifests.pyproject_config import from_table
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.package_managers.requirements_txt_files import requirements_txt_files
from update_time.package_managers.uv.lock import update_workspaces
from update_time.package_managers.uv.manager_choice import policy_for_a_project_left_as_it_is
from update_time.package_managers.uv.marker_policy import report_file_markers
from update_time.updaters.uv_pins import warn_about_pins

if TYPE_CHECKING:
    from update_time.domain.marker_policy import MarkerPolicy
    from update_time.io.log import Logger
    from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml

_LOG: Final[Logger] = get_logger("pyproject.toml")


def _update_pyproject_tomls() -> None:
    """Find the pyproject.toml files, check their pins, and update the pins, and any uv.lock, of each that uv manages.

    Where uv cannot lock a workspace's new pins, each pyproject.toml the run rewrote gets back the pins it held before.
    """
    pyproject_tomls: list[PyprojectToml] = []
    projects_for_uv: list[PyprojectToml] = []
    projects_left_as_they_are: dict[PythonDependencyToml, MarkerPolicy[Declaration]] = {}
    requirements_txts = requirements_txt_files(glob_for(REQUIREMENTS_TXT), SILENT_LOGGER)
    for path in glob_for(PYPROJECT_TOML):
        _LOG.path(path)
        if (text := readable_text(path, _LOG, FileContent.DEPENDENCIES)) is None:
            continue
        if (table := parse(text)) is None:
            _LOG.invalid_file(path, FORMAT)  # Exists but isn't valid TOML: skip rather than crash on it.
        elif (config := from_table(table)) is None:
            _LOG.invalid_file(path, pyproject_toml_manifest.FORMAT)
        else:
            pyproject_toml = PyprojectToml(path)
            pyproject_tomls.append(pyproject_toml)
            if (policy := policy_for_a_project_left_as_it_is(path, config)) is None:
                projects_for_uv.append(pyproject_toml)
            else:
                projects_left_as_they_are[pyproject_toml] = policy
    policies = {
        file: requirements_txts.source_policy(file.path, policy)
        for file, policy in {**update_workspaces(projects_for_uv, _LOG), **projects_left_as_they_are}.items()
    }
    for project in projects_left_as_they_are:
        report_file_markers(project, _LOG, policies[project])
    warn_about_pins(pyproject_tomls, _LOG, policies, left_out=requirements_txts.updates_the_pin)


if __name__ == "__main__":
    _update_pyproject_tomls()
