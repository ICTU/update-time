"""Update the base images of Dockerfiles, writing a version that a build argument holds onto that argument's line."""

from typing import Final

from update_time.domain.file_type import DOCKERFILES
from update_time.domain.source import NotLookedUp, Source
from update_time.io.file import rewrite_file
from update_time.io.filesystem import glob_for
from update_time.io.log import Logger, get_logger
from update_time.manifests.dockerfile import (
    BASE_IMAGE_REFERENCE,
    DIGESTLESS_BASE_IMAGE_REFERENCE,
    Dockerfile,
    ReferencePart,
    base_image_match,
    lines_with_new_axes,
    pins_a_digest_beside_a_variable,
    unwritable_reasons,
)
from update_time.references.match import matched_reference
from update_time.references.rewrite import update_references_in_lines
from update_time.sources.oci import image_source
lazy from update_time.primitives.line import Line

_LOG: Final[Logger] = get_logger("dockerfile")


def _refusal(reason: NotLookedUp) -> Source:
    """Return the source that leaves every reference as it is for the reason, whatever the reference names."""
    return Source(why_not_looked_up=lambda _pinned: reason)


def _updated_lines(lines: list[Line]) -> list[str]:
    """Return the Dockerfile's lines with each base image it pulls updated, each version axis where it is written."""
    dockerfile = Dockerfile(lines)
    tag_source = image_source(dockerfile.images_not_pulled())
    substituted_lines = dockerfile.substituted_lines()
    reasons = unwritable_reasons(substituted_lines)
    result = [line.text for line in lines]
    # The new version axis of each part. A part that several `FROM` lines write gets its new axis once.
    rewrites: dict[ReferencePart, str] = {}
    for index, (line, substituted, reason) in enumerate(zip(lines, substituted_lines, reasons, strict=True)):
        if substituted is None:
            digest_overrules = pins_a_digest_beside_a_variable(line.text)
            source = _refusal(NotLookedUp.DIGEST_OVERRULES_BUILD_ARGUMENTS) if digest_overrules else tag_source
            [result[index]] = update_references_in_lines([line], BASE_IMAGE_REFERENCE, source=source, logger=_LOG)
            continue
        reference = matched_reference(base_image_match(line.text), line.location)
        _LOG.substituted_reference(reference, substituted.substituted_reference)
        source = tag_source if reason is None else _refusal(reason)
        [updated_line] = update_references_in_lines(
            [substituted], DIGESTLESS_BASE_IMAGE_REFERENCE, source=source, logger=_LOG
        )
        if reason is None:
            rewrites.update(substituted.axis_rewrites(updated_line))
    return lines_with_new_axes(result, rewrites)


def _update_dockerfiles() -> None:
    """Update the base image of Dockerfiles."""
    for dockerfile in glob_for(DOCKERFILES):
        rewrite_file(dockerfile, _updated_lines, _LOG)


if __name__ == "__main__":
    _update_dockerfiles()
