"""Read the images Docker Compose files build."""

from update_time.domain.source import NotLookedUp
lazy from update_time.formats.yaml import Document

from .yaml_image import ImagesNotPulled


def built_images_not_pulled(document: Document) -> ImagesNotPulled:
    """Return the images the Compose file builds, as not pulled: the `image:` of each service declaring a `build:`."""
    return ImagesNotPulled(
        images={
            image
            for service in document["services"].values()
            if "build" in service and (image := service["image"].string()) is not None
        },
        reason=NotLookedUp.BUILT_IMAGE,
    )
