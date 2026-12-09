"""Unit tests for the file type each updater script scans."""

import unittest
from typing import TYPE_CHECKING, Final
from unittest.mock import patch

from mutation_time.mutation import kills
from update_time.domain.file_type import (
    CIRCLE_CI_CONFIGS,
    DEVCONTAINER_CONFIGS,
    DOCKER_COMPOSE_FILES,
    DOCKERFILES,
    GITHUB_WORKFLOWS,
    GITLAB_CI_CONFIG,
    HELM_CHARTS,
    INLINE_SCRIPT_METADATA,
    NVMRC,
    PACKAGE_JSON,
    POM_XML,
    PRE_COMMIT_CONFIG,
    PYPROJECT_TOML,
    PYTHON_VERSION_FILE,
    REQUIREMENTS_TXT,
    SPHINX_CONFIG,
)
from update_time.updaters import (
    update_dockerfile_base_image,
    update_github_action,
    update_jsdelivr,
    update_node_engine,
    update_nvmrc,
    update_pom_xml,
    update_pre_commit_config,
    update_python_inline_script_metadata,
    update_python_version_file,
    update_requirements_txt,
)
from update_time.updaters.update_container_images import _update_container_images
from update_time.updaters.update_pyproject_toml import _update_pyproject_tomls

if TYPE_CHECKING:
    from types import ModuleType

    from update_time.domain.file_type import FileType

# The file type each updater scans, and the function that scans it. `update_container_images` is left out: it scans
# five file types, so a test of its own pins them. So is `update_pyproject_toml`, which scans two. So is
# `update_package_json`, whose tests find each file by its pattern.
_SCANS: Final[tuple[tuple[ModuleType, str, FileType], ...]] = (
    (update_dockerfile_base_image, "_update_dockerfiles", DOCKERFILES),
    (update_github_action, "_update_github_actions", GITHUB_WORKFLOWS),
    (update_jsdelivr, "_update_jsdelivrs", SPHINX_CONFIG),
    (update_node_engine, "_update_node_engines", PACKAGE_JSON),
    (update_nvmrc, "_update_nvmrcs", NVMRC),
    (update_pom_xml, "_update_pom_xmls", POM_XML),
    (update_pre_commit_config, "_update_pre_commit_configs", PRE_COMMIT_CONFIG),
    (update_python_inline_script_metadata, "_update_python_inline_script_metadatas", INLINE_SCRIPT_METADATA),
    (update_python_version_file, "_update_python_version_files", PYTHON_VERSION_FILE),
    (update_requirements_txt, "_update_requirements_txts", REQUIREMENTS_TXT),
)


def _script(module: ModuleType) -> str:
    """Return the name of the updater script the module holds."""
    return module.__name__.rpartition(".")[2]


class ScannedFileTypesTest(unittest.TestCase):
    """Unit tests for which file type each updater script scans."""

    # Aliasing the import swaps the file type without changing its shape, so no other test can notice.
    @kills.each(
        _SCANS,
        lambda scan: kills.append(
            scan[0],
            "from update_time.domain.file_type import ",
            "PYPROJECT_TOML as ",
            "a script walks another file type than the one whose files it updates",
            case=_script(scan[0]),
        ),
    )
    def test_each_script_scans_its_own_file_type(self):
        """Test that each updater walks the file type declared for the files it updates."""
        self.assertNotEqual(_SCANS, ())  # An empty table would pass the assertion below without examining anything
        for module, function, expected in _SCANS:
            with self.subTest(script=_script(module)):
                with patch(f"{module.__name__}.glob_for", return_value=[]) as walk:
                    getattr(module, function)()
                walk.assert_called_once()
                self.assertEqual(walk.call_args.args, (expected,))

    @kills.replace(
        _update_pyproject_tomls,
        "glob_for(REQUIREMENTS_TXT)",
        "glob_for(PYPROJECT_TOML)",
        "the pyproject.toml script reads its own files as the requirements files a recompile reads it from",
    )
    def test_pyproject_toml_script_scans_the_requirements_files_and_the_pyproject_toml_files(self):
        """Test that the pyproject.toml script walks the requirements files and then the pyproject.toml files."""
        with patch(f"{_update_pyproject_tomls.__module__}.glob_for", return_value=[]) as walk:
            _update_pyproject_tomls()
        self.assertEqual([call.args[0] for call in walk.call_args_list], [REQUIREMENTS_TXT, PYPROJECT_TOML])

    @kills.replace(
        _update_container_images,
        "glob_for(GITLAB_CI_CONFIG)",
        "glob_for(HELM_CHARTS)",
        "the container image script walks the Helm charts in place of the GitLab CI config",
    )
    def test_container_image_script_scans_each_image_file_type(self):
        """Test that the container image script walks each file type whose images it updates, once."""
        module = _update_container_images.__module__
        with (
            patch(f"{module}.update_yaml_files") as update_yaml_files,
            patch(f"{module}.glob_for", return_value=[]) as walk,
        ):
            _update_container_images()
        walked = [call.args[0] for call in (*update_yaml_files.call_args_list, *walk.call_args_list)]
        expected = [CIRCLE_CI_CONFIGS, DOCKER_COMPOSE_FILES, GITLAB_CI_CONFIG, HELM_CHARTS, DEVCONTAINER_CONFIGS]
        self.assertEqual(walked, expected)
