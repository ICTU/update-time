"""Unit tests for the image module."""

import unittest

from mutation_time.mutation import kills
from update_time.domain.image import Image


class OnDockerHubTest(unittest.TestCase):
    """Unit tests for distinguishing Docker Hub images from other-registry references."""

    def test_docker_hub_images(self):
        """Test that images without a registry host, or with an explicit Docker Hub host, are Docker Hub images."""
        for image in ("python", "library/ubuntu", "cimg/go", "docker.io/library/redis", "index.docker.io/org/app"):
            with self.subTest(image=image):
                self.assertTrue(Image.of(image).on_docker_hub)

    def test_other_registry_images(self):
        """Test that images with a registry host as their first path component are not Docker Hub images."""
        for image in ("registry.gitlab.com/group/image", "gcr.io/proj/image", "localhost:5000/i", "Host/image"):
            with self.subTest(image=image):
                self.assertFalse(Image.of(image).on_docker_hub)


class RepositoryTest(unittest.TestCase):
    """Unit tests for the repository an image name gives on its registry."""

    @kills.replace(
        Image.of,
        'path = f"library/{path}"',
        "path = path",
        "a Docker Hub image without a namespace is looked up outside the `library/` namespace it lives in",
        case="node",
    )
    @kills.replace(
        Image.of,
        "if _is_docker_hub(host) and",
        "if host is None and",
        "an image named with an explicit `docker.io` host is looked up outside the `library/` namespace",
        case="docker.io/redis",
    )
    @kills.delete(
        Image.of,
        ' and "/" not in path',
        "an image that names its namespace is looked up under `library/` as well",
        case="docker.io/library/redis",
    )
    @kills.replace(
        Image.of,
        "host, path = first, remainder",
        "host, path = first, name",
        "the registry host is kept in the repository path, which a strict registry answers with a 404",
        case="ghcr.io/owner/repo",
    )
    def test_the_repository_drops_the_host_and_adds_docker_hubs_namespace(self):
        """Test that the repository drops the host, and puts a Docker Hub name without a namespace in `library/`."""
        cases = {
            "node": "library/node",
            "docker.io/redis": "library/redis",
            "docker.io/library/redis": "library/redis",
            "ghcr.io/owner/repo": "owner/repo",
        }
        for name, repository in cases.items():
            with self.subTest(case=name):
                self.assertEqual(Image.of(name).repository, repository)
