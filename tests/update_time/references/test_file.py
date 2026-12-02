"""Unit tests for the file-rewrite orchestration."""

import unittest
from typing import TYPE_CHECKING
from unittest.mock import Mock, patch

from mutation_time.mutation import kills
from update_time.domain.dependency import PinnedDependency
from update_time.domain.file_type import FileType
from update_time.domain.image import ImageNotLookedUp
from update_time.domain.source import Source
from update_time.io.log import FileContent
from update_time.references import file
from update_time.references.file import _ImagesNotPulled, update_file, update_yaml_files

from tests.file_mocks import mock_path
from tests.update_time.fixtures import DIGEST, IMAGE_REGEXP

from .getters import new_version_getter

if TYPE_CHECKING:
    from update_time.domain.bound import NewVersionGetter


class UpdateFileTest(unittest.TestCase):
    """Unit tests for `update_file`'s single-pass read/rewrite/write of one file."""

    def test_multiple_regexps_applied_in_one_pass(self):
        """Test that several regexps are applied to the same content, reading and writing the file once."""
        mock_file = mock_path("image: python:3.14\nmount: redis:1.0\n")
        mount_regexp = r"mount: (?P<dependency>[\w\d\./-]+):(?P<version>[\d\w\.\-]+)"
        update_file(
            mock_file, IMAGE_REGEXP, mount_regexp, source=Source(new_version=new_version_getter("9.9")), logger=Mock()
        )
        mock_file.read_text.assert_called_once_with(newline="")
        mock_file.write_text.assert_called_once_with("image: python:9.9\nmount: redis:9.9\n")


@patch("pathlib.Path.glob")
class UpdateYamlFilesTest(unittest.TestCase):
    """Unit tests for the update YAML files function."""

    FILE_TYPE = FileType("YAML files", ("*.yml",))
    # A reference the regexp matches, so skipping is what leaves it alone, followed by an unclosed flow sequence.
    UNPARSABLE = "image: python:3.14\nbroken: [\n"

    @kills.replace(
        file.update_yaml_files,
        "else:\n",
        "if True:\n",
        "a file that does not parse is rewritten anyway, having been reported",
    )
    @kills.append(
        file.update_yaml_files,
        "logger.invalid_file(path, FORMAT)",
        "; return",
        "a file that does not parse ends the walk, so the files after it are never updated",
    )
    def test_file_that_does_not_parse_is_reported_and_skipped(self, mock_glob: Mock):
        """Test that a file whose YAML does not parse is reported and left as it is, and the walk goes on."""
        unparsable_file = mock_path(self.UNPARSABLE)
        next_file = mock_path("image: python:3.14\n")
        mock_glob.return_value = [unparsable_file, next_file]
        logger = Mock()
        self.update(logger, new_version_getter("3.15"))
        unparsable_file.write_text.assert_not_called()
        next_file.write_text.assert_called_once_with("image: python:3.15\n")
        logger.invalid_file.assert_called_once_with(unparsable_file, "YAML")

    def update(self, logger: Mock, get_new_version: NewVersionGetter) -> None:
        """Update the discovered files, each with the given getter."""
        with patch.object(file, "image_source", Mock(return_value=Source(new_version=get_new_version))):
            update_yaml_files(
                self.FILE_TYPE,
                regexp=IMAGE_REGEXP,
                find_images=lambda _document: set(),
                reason=ImageNotLookedUp.BUILT_IMAGE,
                logger=logger,
            )

    @kills.replace(
        file.update_yaml_files,
        "FileContent.DEPENDENCIES)) is None:\n            continue",
        "FileContent.DEPENDENCIES)) is None:\n            return",
        "a file that cannot be read ends the walk, so the files after it are never updated",
    )
    @kills.replace(
        file.update_yaml_files,
        "(text := readable_text(path, logger, FileContent.DEPENDENCIES))",
        '(text := path.read_text(newline=""))',
        "a file that cannot be read stops the updater that walks the files",
        raises="PermissionError: [Errno 13] Permission denied: 'docker-compose.yml'",
    )
    def test_file_that_cannot_be_read_is_reported_and_skipped(self, mock_glob: Mock):
        """Test that a file the walk cannot read is reported and left as it is, and the walk goes on."""
        unreadable_file = mock_path("image: python:3.14\n")
        denied = unreadable_file.read_text.side_effect = PermissionError(13, "Permission denied", "docker-compose.yml")
        next_file = mock_path("image: python:3.14\n")
        mock_glob.return_value = [unreadable_file, next_file]
        logger = Mock()
        self.update(logger, new_version_getter("3.15"))
        unreadable_file.write_text.assert_not_called()
        next_file.write_text.assert_called_once_with("image: python:3.15\n")
        logger.unreadable_file.assert_called_once_with(unreadable_file, denied, FileContent.DEPENDENCIES)


class ImagesNotPulledTest(unittest.TestCase):
    """Unit tests for telling which references name an image the file does not pull."""

    # How a file writes a reference to an image it does not pull: one naming a tag, one naming none, and one naming a
    # digest beside its tag.
    NOT_PULLED = ("ubuntu-2204:2024.01.1", "default", f"acme/api:1.2.3@{DIGEST}")
    REASON = ImageNotLookedUp.MACHINE_EXECUTOR_IMAGE

    @kills.replace(
        _ImagesNotPulled.__call__,
        'f"{pinned.name}{tag_of(pinned.version)}" in self._without_digests',
        'pinned.name in {i.partition(":")[0] for i in self._without_digests}',
        "a reference is matched on its name alone, so every tag of an image not pulled is left alone",
    )
    def test_a_reference_not_pulled_gets_the_reason_where_another_gets_none(self):
        """Test that a reference not pulled gets the reason, and one pulled, or naming another tag, gets none."""
        self.assertEqual(self.why_not_looked_up("ubuntu-2204", "2024.01.1"), self.REASON)
        self.assertIsNone(self.why_not_looked_up("python", "3.14"))
        self.assertIsNone(self.why_not_looked_up("ubuntu-2204", "2024.04.1"))

    def why_not_looked_up(self, image: str, tag: str) -> ImageNotLookedUp | None:
        """Return why the reference's image is not looked up, or None where it is."""
        return _ImagesNotPulled(images=set(self.NOT_PULLED), reason=self.REASON)(PinnedDependency(image, tag))

    def test_a_reference_not_pulled_naming_no_tag_gets_the_reason(self):
        """Test that an entry listed without a tag matches the reference that names none."""
        self.assertEqual(self.why_not_looked_up("default", ""), self.REASON)

    @kills.delete(
        _ImagesNotPulled,
        'image.partition("@")[0] for image in ',
        "an entry's digest survives into the match, so the image is looked up",
    )
    def test_an_entry_naming_a_digest_matches_the_reference_by_its_tag(self):
        """Test that an entry listed with a digest beside its tag matches the reference naming that tag."""
        self.assertEqual(self.why_not_looked_up("acme/api", "1.2.3"), self.REASON)
