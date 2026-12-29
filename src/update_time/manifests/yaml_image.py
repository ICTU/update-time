"""Read the images that CI configs and manifests written in YAML name under an `image:` key, and the ones not pulled."""

import re
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from update_time.domain.dependency import PinnedDependency, tag_of
from update_time.domain.source import NotLookedUp
lazy from update_time.formats.yaml import Document

from .image_reference import OPTIONALLY_TAGGED_IMAGE_REFERENCE

# An image reference under a YAML `image:` key, as CircleCI, GitLab CI, Docker Compose, and Helm files write it. Its
# tag is optional, an `image:` naming none as readable a reference as one that names a tag.
YAML_IMAGE_REFERENCE: Final[re.Pattern[str]] = re.compile(rf"image: {OPTIONALLY_TAGGED_IMAGE_REFERENCE}")


def machine_images_not_pulled(document: Document) -> _ImagesNotPulled:
    """Return the machine-executor images of the CircleCI config, as not pulled: each `image:` under a `machine:`."""
    return _ImagesNotPulled(
        images={image for node in document.nodes() if (image := node["machine"]["image"].string()) is not None},
        reason=NotLookedUp.MACHINE_EXECUTOR_IMAGE,
    )


@dataclass(frozen=True, kw_only=True)
class _ImagesNotPulled:
    """Which images a file does not pull, and why."""

    images: set[str]
    reason: NotLookedUp

    def __call__(self, pinned: PinnedDependency) -> NotLookedUp | None:
        """Return the reason when the reference is among the images, or None when it is not."""
        return self.reason if f"{pinned.name}{tag_of(pinned.version)}" in self._without_digests else None

    @cached_property
    def _without_digests(self) -> frozenset[str]:
        """Return the images without their digests, since a reference is matched by name and tag."""
        return frozenset(image.partition("@")[0] for image in self.images)


def built_images_not_pulled(document: Document) -> _ImagesNotPulled:
    """Return the images the Compose file builds, as not pulled: the `image:` of each service declaring a `build:`."""
    return _ImagesNotPulled(
        images={
            image
            for service in document["services"].values()
            if "build" in service and (image := service["image"].string()) is not None
        },
        reason=NotLookedUp.BUILT_IMAGE,
    )
