"""Read the images that CI configs and manifests written in YAML name under an `image:` key, and the ones not pulled."""

import re
from dataclasses import dataclass
from functools import cached_property
from typing import Final

from update_time.domain.dependency import PinnedDependency, tag_of
lazy from update_time.domain.source import NotLookedUp

from .image_reference import OPTIONALLY_TAGGED_IMAGE_REFERENCE

# An image reference under a YAML `image:` key, as CircleCI, GitLab CI, Docker Compose, and Helm files write it. Its
# tag is optional, an `image:` naming none as readable a reference as one that names a tag.
YAML_IMAGE_REFERENCE: Final[re.Pattern[str]] = re.compile(rf"image: {OPTIONALLY_TAGGED_IMAGE_REFERENCE}")


@dataclass(frozen=True, kw_only=True)
class ImagesNotPulled:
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
