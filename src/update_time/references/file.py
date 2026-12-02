"""Rewrite the references in files with the line-rewrite engine, one file or every file of a kind."""

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

from update_time.domain.dependency import tag_of
from update_time.formats.yaml import FORMAT, parse
from update_time.io.file import readable_text, rewrite_file
from update_time.io.filesystem import glob_for
from update_time.io.log import FileContent
from update_time.sources.oci import image_source

from .rewrite import update_references_in_lines

if TYPE_CHECKING:
    import re
    from collections.abc import Callable
    from pathlib import Path

    from update_time.domain.dependency import PinnedDependency
    from update_time.domain.file_type import FileType
    from update_time.domain.image import ImageNotLookedUp
    from update_time.domain.reference import Reference
    from update_time.domain.source import Source
    from update_time.formats.yaml import Document
    from update_time.io.log import Logger
    from update_time.primitives.line import Line


def update_yaml_files(
    file_type: FileType,
    *,
    regexp: str | re.Pattern[str],
    find_images: Callable[[Document], set[str]],
    reason: ImageNotLookedUp,
    logger: Logger,
) -> None:
    """Update the images in the files of this kind, leaving the ones `find_images` reads from each file unchanged."""
    for path in glob_for(file_type):
        if (text := readable_text(path, logger, FileContent.DEPENDENCIES)) is None:
            continue
        if (document := parse(text)) is None:
            logger.invalid_file(path, FORMAT)
        else:
            tag_source = image_source(_ImagesNotPulled(images=find_images(document), reason=reason))
            update_file(path, regexp, source=tag_source, logger=logger)


@dataclass(  # simplint: ignore[dataclass-slots] # its cached property needs the instance's __dict__
    frozen=True, kw_only=True
)
class _ImagesNotPulled:
    """Which images a file does not pull, and why."""

    images: set[str]
    reason: ImageNotLookedUp

    def __call__(self, pinned: PinnedDependency) -> ImageNotLookedUp | None:
        """Return the reason when the reference is among the images, or None when it is not."""
        return self.reason if f"{pinned.name}{tag_of(pinned.version)}" in self._without_digests else None

    @cached_property
    def _without_digests(self) -> frozenset[str]:
        """Return the images without their digests, since a reference is matched by name and tag."""
        return frozenset(image.partition("@")[0] for image in self.images)


def update_file(
    path: Path,
    *regexps: str | re.Pattern[str],
    source: Source,
    logger: Logger,
    dependency: str = "",
    declared: Reference | None = None,
) -> list[Line]:
    """Update the references in the file, write it back if the new lines differ from the old ones, and return them.

    Multiple regexps are applied in turn to the same content, so a file that pins more than one kind of reference (a
    devcontainer.json's base `image` and its `features`) is read and written once, not once per regexp.
    """
    return rewrite_file(
        path,
        lambda lines: update_references_in_lines(
            lines, *regexps, source=source, logger=logger, dependency=dependency, declared=declared
        ),
        logger,
    )
