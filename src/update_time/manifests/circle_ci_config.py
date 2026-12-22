"""Read the machine-executor images of CircleCI configs."""

from update_time.domain.source import NotLookedUp
lazy from update_time.formats.yaml import Document

from .yaml_image import ImagesNotPulled


def machine_images_not_pulled(document: Document) -> ImagesNotPulled:
    """Return the machine-executor images (the `image:` under any `machine:` key) of a parsed config, as not pulled."""
    return ImagesNotPulled(
        images={image for node in document.nodes() if (image := node["machine"]["image"].string()) is not None},
        reason=NotLookedUp.MACHINE_EXECUTOR_IMAGE,
    )
