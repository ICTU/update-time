"""Unit tests for the images under a YAML `image:` key that a file does not pull."""

import unittest

from mutation_time.mutation import kills

from update_time.domain.dependency import PinnedDependency
from update_time.domain.source import NotLookedUp
from update_time.manifests.yaml_image import _ImagesNotPulled

from tests.update_time.fixtures import DIGEST


class ImagesNotPulledTest(unittest.TestCase):
    """Unit tests for telling which references name an image the file does not pull."""

    # How a file writes a reference to an image it does not pull: one naming a tag, one naming none, and one naming a
    # digest beside its tag.
    NOT_PULLED = ("ubuntu-2204:2024.01.1", "default", f"acme/api:1.2.3@{DIGEST}")
    REASON = NotLookedUp.MACHINE_EXECUTOR_IMAGE

    @kills.replace(
        _ImagesNotPulled.__call__,
        'f"{pinned.name}{tag_of(pinned.version)}" in self._without_digests',
        'pinned.name in {i.partition(":")[0] for i in self._without_digests}',
    )
    def test_a_reference_not_pulled_gets_the_reason_where_another_gets_none(self):
        """Test that a reference not pulled gets the reason, and one pulled, or naming another tag, gets none."""
        self.assertEqual(self.why_not_looked_up("ubuntu-2204", "2024.01.1"), self.REASON)
        self.assertIsNone(self.why_not_looked_up("python", "3.14"))
        self.assertIsNone(self.why_not_looked_up("ubuntu-2204", "2024.04.1"))

    def why_not_looked_up(self, image: str, tag: str) -> NotLookedUp | None:
        """Return why the reference's image is not looked up, or None where it is."""
        return _ImagesNotPulled(images=set(self.NOT_PULLED), reason=self.REASON)(PinnedDependency(image, tag))

    def test_a_reference_not_pulled_naming_no_tag_gets_the_reason(self):
        """Test that an entry listed without a tag matches the reference that names none."""
        self.assertEqual(self.why_not_looked_up("default", ""), self.REASON)

    @kills.delete(_ImagesNotPulled, 'image.partition("@")[0] for image in ')
    def test_an_entry_naming_a_digest_matches_the_reference_by_its_tag(self):
        """Test that an entry listed with a digest beside its tag matches the reference naming that tag."""
        self.assertEqual(self.why_not_looked_up("acme/api", "1.2.3"), self.REASON)
