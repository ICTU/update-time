"""Container image updater script finds the images in CI configs, manifests, and devcontainers and updates them."""

from itertools import chain
from typing import Final
lazy import re
lazy from collections.abc import Callable

from update_time.domain.file_type import (
    CIRCLE_CI_CONFIGS,
    DEVCONTAINER_CONFIGS,
    DOCKER_COMPOSE_FILES,
    GITLAB_CI_CONFIG,
    HELM_CHARTS,
    FileType,
)
from update_time.formats.parse_error import parse_error
from update_time.formats.yaml import FORMAT, Document, parse
from update_time.io.file import readable_text
from update_time.io.filesystem import glob_for
from update_time.io.log import FileContent, Logger, get_logger
from update_time.manifests.circle_ci_config import machine_images_not_pulled
from update_time.manifests.devcontainer_json import BASE_IMAGE_REFERENCE, FEATURE_REFERENCE
from update_time.manifests.docker_compose import built_images_not_pulled
from update_time.manifests.yaml_image import YAML_IMAGE_REFERENCE
from update_time.references.file import update_file
from update_time.sources.oci import image_source
lazy from update_time.domain.dependency import PinnedDependency
lazy from update_time.domain.source import NotLookedUp

_LOG: Final[Logger] = get_logger("container images")


def _update_container_images() -> None:
    """Update the images in the CircleCI, GitLab CI, Docker Compose, Helm, and devcontainer files.

    A CircleCI config and a Compose file are parsed, so one whose YAML does not parse is skipped. A Helm chart is read
    line by line, because a Go-templated chart is not valid YAML.
    """
    _update_yaml_files(
        CIRCLE_CI_CONFIGS,
        regexp=YAML_IMAGE_REFERENCE,
        images_not_pulled=machine_images_not_pulled,
        logger=_LOG,
    )
    _update_yaml_files(
        DOCKER_COMPOSE_FILES,
        regexp=YAML_IMAGE_REFERENCE,
        images_not_pulled=built_images_not_pulled,
        logger=_LOG,
    )
    for path in chain(glob_for(GITLAB_CI_CONFIG), glob_for(HELM_CHARTS)):
        update_file(path, YAML_IMAGE_REFERENCE, source=image_source(), logger=_LOG)
    # A Dockerfile or a Compose file that a devcontainer.json points at is updated as a file of its own.
    for devcontainer in glob_for(DEVCONTAINER_CONFIGS):
        update_file(devcontainer, BASE_IMAGE_REFERENCE, FEATURE_REFERENCE, source=image_source(), logger=_LOG)


def _update_yaml_files(
    file_type: FileType,
    *,
    regexp: str | re.Pattern[str],
    images_not_pulled: Callable[[Document], Callable[[PinnedDependency], NotLookedUp | None]],
    logger: Logger,
) -> None:
    """Update the images in the files of this kind, leaving the ones `images_not_pulled` reads from each file as is."""
    for path in glob_for(file_type):
        if (text := readable_text(path, logger, FileContent.DEPENDENCIES)) is None:
            continue
        if (document := parse(text)) is None:
            logger.unreadable_file(path, parse_error(FORMAT), FileContent.DEPENDENCIES)
        else:
            update_file(path, regexp, source=image_source(images_not_pulled(document)), logger=logger)


if __name__ == "__main__":
    _update_container_images()
