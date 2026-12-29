"""Unit tests for the OCI registry module."""

import unittest
from http import HTTPStatus
from typing import Final
from unittest.mock import Mock, PropertyMock
lazy from datetime import datetime

import requests
from mutation_time.mutation import kills

from update_time.domain.bound import BLOCK_ALL_UPDATES, NO_BOUND, UpdateLevel, Verb, VersionBound, level_bound
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency import (
    DependencyVersion,
    FloatingPin,
    PinnedDependency,
    Unserved,
)
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.release import Release
from update_time.domain.source import NotLookedUp, Source
from update_time.io.log import _UNDATED_TAG, _undated_candidate_inquiry
from update_time.sources.docker_hub import _MAX_TAG_LISTING_PAGES, _TAG_LISTING_PAGE_SIZE
from update_time.sources.oci import (
    _MAX_FLOATING_TAG_PROBES,
    _annotations,
    _descriptions,
    _labels,
    _latest_tag,
    _project,
    _refuses_the_repository,
    _registry_token,
    _resolved_tag,
    _source_repository,
    _tag_names,
    _walked_floating_tag,
    image_source,
)
lazy from update_time.formats.json import JSON
lazy from update_time.primitives.lookup import LookedUp

from tests.environment import patch_environ
from tests.http_mocks import (
    RequestStub,
    mock_response,
    patch_get,
    patch_post,
    requested_urls,
    respond_per_url,
    unparsable_response,
)
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.domain_objects import bound, days_ago
from tests.update_time.fixtures import DIGEST, DIGEST1, DIGEST2, DIGEST3, FRESH_DATE, PAST_COOLDOWN_DATE, STALE_DATE
from tests.update_time.io.log_messages import cooldown_not_verified
from tests.update_time.registry import (
    Endpoint,
    RegistryRequestsMixin,
    RepositoryState,
    blob_url,
    config_descriptor,
    image_config,
    manifest_url,
    mock_docker_registry,
    probe_response,
    registry_serving_one_digest,
    service_unavailable,
    token_endpoint,
    unauthorized,
)

from .docker_hub_answers import docker_tag

# The URLs of an image on ghcr.io: its manifest, the manifest of its first platform, and its config.
_MANIFEST_URL: Final[str] = manifest_url("owner/python", "3.14")
_PLATFORM_URL: Final[str] = manifest_url("owner/python", DIGEST2)
_CONFIG_URL: Final[str] = blob_url("owner/python", DIGEST)

# The first page of the `python` image's tag names, as Docker Hub's registry lists them.
_PYTHON_TAG_NAMES_URL: Final[str] = "https://registry-1.docker.io/v2/library/python/tags/list?n=1000"


class ImageArchivalTest(RegistryRequestsMixin, LoggingTestCase):
    """Unit tests for telling the images whose archival GitHub may declare from the rest."""

    @kills.replace(_source_repository, "described.failure()", "LookedUp(None, absent=True)", case="the manifest")
    @kills.replace(_labels, "config.failure()", "LookedUp({})", case="the config")
    def test_archival_may_be_declared_where_a_document_fails_to_fetch(self):
        """Test that an image whose manifest or config fails to fetch may have its archival declared."""
        for case, (url, responses) in {
            "the manifest": (_MANIFEST_URL, {_MANIFEST_URL: service_unavailable(_MANIFEST_URL)}),
            "the config": (
                _CONFIG_URL,
                {
                    _MANIFEST_URL: mock_response({"config": config_descriptor(DIGEST)}),
                    _CONFIG_URL: service_unavailable(_CONFIG_URL),
                },
            ),
        }.items():
            with self.subTest(case):
                self.assertFalse(self.source_repository(responses).absent)
                self.assert_could_not_fetch_logged(url, status=503)

    def source_repository(self, responses: dict[str, Mock]) -> LookedUp[GitHubRepository]:
        """Return the GitHub repository looked up for the image, when ghcr.io answers with the responses."""
        probe = "https://ghcr.io/v2/"
        served = {
            probe: probe_response(probe, challenge=False),
            f"{probe}owner/python/tags/list?n=1000": mock_response({"tags": ["3.14"]}),
        }
        respond_per_url(self.requests, {**served, **responses})
        return _source_repository(PinnedDependency("ghcr.io/owner/python", "3.14"))

    @kills.replace(
        _descriptions,
        '(manifest.value or {}).get("config", {})',
        'manifest.value["config"]',
        case="no config",
        raises="KeyError: 'config'",
    )
    @kills.replace(
        _labels,
        '(config.value.get("config") or {})',
        'config.value["config"]',
        case="no container settings",
        raises="KeyError: 'config'",
    )
    @kills.replace(_labels, '.get("Labels") or {}', '.get("Labels", {})', case="empty labels", raises=AttributeError)
    @kills.force_false(_source_repository, "repository is None", case="a source outside GitHub")
    def test_archival_is_not_declared_for_an_image_without_a_github_repository(self):
        """Test that an image has no archival declared where its manifest and config do not name a repository."""
        for case, config in {
            "no config": {},
            "no container settings": {_CONFIG_URL: mock_response({})},
            "empty labels": {_CONFIG_URL: mock_response({"config": {"Labels": None}})},
            "a source outside GitHub": {_CONFIG_URL: mock_response(image_config("https://gitlab.com/owner/python"))},
        }.items():
            with self.subTest(case):
                manifest = {"config": config_descriptor(DIGEST)} if config else {}
                self.assertTrue(self.source_repository({_MANIFEST_URL: mock_response(manifest), **config}).absent)
                self.assert_no_warnings_logged()

    @kills.replace(
        _descriptions,
        'descriptor.get("mediaType") in _IMAGE_CONFIG_MEDIA_TYPES',
        "descriptor",
        raises=f"KeyError: '{_CONFIG_URL}'",
    )
    def test_config_of_an_artefact_other_than_an_image_is_not_requested(self):
        """Test that the config of a devcontainer feature is not requested, since it does not hold labels."""
        feature = {"config": config_descriptor(DIGEST, "application/vnd.devcontainers")}
        self.assertTrue(self.source_repository({_MANIFEST_URL: mock_response(feature)}).absent)

    @kills.force_false(_source_repository, "_tag_names(image).absent")
    def test_repository_the_registry_does_not_serve(self):
        """Test that the source of an image is absent where the registry does not serve its repository."""
        self.requests.side_effect = mock_docker_registry(repository=RepositoryState.UNSERVED)
        self.assertTrue(_source_repository(PinnedDependency("ghcr.io/owner/python", "3.14")).absent)
        self.assert_no_warnings_logged()

    @kills.replace(
        _descriptions,
        "manifests/{platforms[0]",
        "manifests/{platforms[-1]",
        raises=f"KeyError: '{manifest_url('owner/python', DIGEST3)}'",
    )
    def test_repository_of_a_multi_platform_image(self):
        """Test that the label of a multi-platform image is read from the config of its first platform."""
        docker_config = "application/vnd.docker.container.image.v1+json"
        responses = {
            _MANIFEST_URL: mock_response({"manifests": [{"digest": DIGEST2}, {"digest": DIGEST3}]}),
            _PLATFORM_URL: mock_response({"config": config_descriptor(DIGEST, docker_config)}),
            _CONFIG_URL: mock_response(image_config("https://github.com/owner/python")),
        }
        self.assertEqual(self.source_repository(responses).value, GitHubRepository("owner", "python"))

    @kills.replace(
        _annotations,
        'manifest.value.get("annotations") or {}',
        "{}",
        case="of the index",
        raises=f"KeyError: '{_PLATFORM_URL}'",
    )
    @kills.replace(
        _descriptions,
        'platforms[0].get("annotations") or {}',
        "{}",
        case="of the platform in the index",
        raises=f"KeyError: '{_PLATFORM_URL}'",
    )
    @kills.replace(
        _descriptions,
        "yield _annotations(manifest)\n    descriptor",
        "pass\n    descriptor",
        case="of the platform's manifest",
        raises=f"KeyError: '{_CONFIG_URL}'",
    )
    def test_repository_an_annotation_names(self):
        """Test that an annotation naming the repository saves the requests for the documents after it."""
        platform = {"digest": DIGEST2}
        config = {"config": config_descriptor(DIGEST)}
        annotated = {"annotations": {"org.opencontainers.image.source": "https://github.com/owner/python"}}
        for case, documents in {
            "of the index": {_MANIFEST_URL: {**annotated, "manifests": [platform]}},
            "of the platform in the index": {_MANIFEST_URL: {"manifests": [{**annotated, **platform}]}},
            "of the platform's manifest": {
                _MANIFEST_URL: {"manifests": [platform]},
                _PLATFORM_URL: {**annotated, **config},
            },
        }.items():
            with self.subTest(case):
                responses = {url: mock_response(document) for url, document in documents.items()}
                self.assertEqual(self.source_repository(responses).value, GitHubRepository("owner", "python"))

    @kills.replace(_annotations, '"annotations") or {}', '"annotations", {})')
    @kills.replace(_descriptions, '"annotations") or {}', '"annotations", {})')
    def test_repository_of_an_image_whose_annotations_are_null(self):
        """Test that the label is read where the index, the platform in it, and the platform's manifest hold null."""
        null: dict[str, JSON] = {"annotations": None}
        responses = {
            _MANIFEST_URL: mock_response({**null, "manifests": [{**null, "digest": DIGEST2}]}),
            _PLATFORM_URL: mock_response({**null, "config": config_descriptor(DIGEST)}),
            _CONFIG_URL: mock_response(image_config("https://github.com/owner/python")),
        }
        self.assertEqual(self.source_repository(responses).value, GitHubRepository("owner", "python"))

    @kills.delete(_source_repository, " or DEFAULT_TAG")
    def test_repository_of_an_image_without_a_tag(self):
        """Test that the source of an image without a tag is read from its `latest` tag."""
        self.requests.side_effect = mock_docker_registry(
            documents={
                manifest_url("owner/python", "latest"): {"config": config_descriptor(DIGEST)},
                _CONFIG_URL: image_config("https://github.com/owner/python"),
            }
        )
        repository = _source_repository(PinnedDependency("ghcr.io/owner/python", "")).value
        self.assertEqual(repository, GitHubRepository("owner", "python"))


@patch_environ()
class ImageSourceNotPulledTest(RegistryRequestsMixin, unittest.TestCase):
    """Unit tests for the source dating a reference to an image the file does not pull."""

    REASON = NotLookedUp.MACHINE_EXECUTOR_IMAGE

    def test_a_reference_not_pulled_is_dated_by_nothing(self):
        """Test that the source does not date the versions of a reference not pulled."""
        self.assertFalse(self.source().reports_publication_dates(PinnedDependency("ubuntu-2204", "2024.01.1")))

    def source(self) -> Source:
        """Return a source that does not look up `ubuntu-2204`, as an updater builds it from what its file declares."""
        return image_source(lambda pinned: self.REASON if pinned.name == "ubuntu-2204" else None)

    def test_a_reference_pulled_is_dated_by_docker_hub(self):
        """Test that a reference the source resolves on Docker Hub is dated, since Docker Hub dates its tags."""
        self.assertTrue(self.source().reports_publication_dates(PinnedDependency("python", "3.14")))


class GetLatestTagTest(RegistryRequestsMixin, LoggingTestCase):
    """Unit tests for getting the latest tag."""

    def test_no_tags(self):
        """Test that the current tag is returned if the image has no tags."""
        self.requests.side_effect = mock_docker_registry()
        self.assertEqual(_latest("no_tags", "1.0").version, "1.0")

    def test_tag_names_unavailable(self):
        """Test that a reference whose tag names can't be fetched is left unchanged, and the failure logged."""
        self.requests.side_effect = mock_docker_registry(unavailable=Endpoint.TAG_NAMES)
        self.assertEqual(_latest("python", "3.14.6").version, "3.14.6")
        self.assert_could_not_fetch_logged(_PYTHON_TAG_NAMES_URL, status=HTTPStatus.SERVICE_UNAVAILABLE)

    @kills.replace(
        _tag_names,
        "if response is None:\n            break",
        "if response is None:\n            return LookedUp(None, absent=True)",
    )
    def test_tag_names_request_that_fails_takes_the_repository_as_served(self):
        """Test that a tag names request failing in transport leaves the reference on a repository taken as served."""
        self.requests.side_effect = requests.exceptions.Timeout
        latest = _latest("python", "3.14.6")
        self.assertEqual(latest.version, "3.14.6")
        self.assertIsNone(latest.unserved)

    @kills.delete(_refuses_the_repository, " and _AUTHORIZATION_REFUSED not in challenge")
    def test_tag_names_refused_for_an_invalid_token_are_warned_about(self):
        """Test that tag names refused for an invalid token are warned about, on a repository taken as served."""
        challenge = 'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",error="invalid_token"'
        refusal = unauthorized(_PYTHON_TAG_NAMES_URL, headers={"WWW-Authenticate": challenge})
        self.requests.side_effect = _registry_answering_tag_names_with(refusal)
        self.assertIsNone(_latest("python", "3.14.6").unserved)
        self.assert_could_not_fetch_logged(_PYTHON_TAG_NAMES_URL, status=HTTPStatus.UNAUTHORIZED)

    @kills.uncache(_tag_names)
    def test_tag_names_that_are_not_json_are_warned_about_once(self):
        """Test that tag names that are not JSON are warned about once, on a repository taken as served."""
        not_json = unparsable_response(ok=True, url=_PYTHON_TAG_NAMES_URL)
        self.requests.side_effect = _registry_answering_tag_names_with(not_json)
        latest = _latest("python", "3.14.6")
        self.assertEqual(latest.version, "3.14.6")
        self.assertIsNone(latest.unserved)
        self.assertEqual(_latest("python", "3.14.5").version, "3.14.5")
        self.assert_invalid_json_logged(_PYTHON_TAG_NAMES_URL)

    @kills.replace(_tag_names, "in visited:", "in ():")
    def test_tag_names_linking_to_a_page_already_read_end_the_listing_and_are_warned_about(self):
        """Test that a page linking to a page the listing already read ends the listing, keeping the names read."""
        page = mock_response({"tags": ["3.14.6"]}, ok=True, url=_PYTHON_TAG_NAMES_URL)
        next_link = {"next": {"url": _PYTHON_TAG_NAMES_URL}}
        endless = AssertionError("the listing kept following a link to a page it already read")
        type(page).links = PropertyMock(side_effect=[next_link, endless])
        self.requests.side_effect = _registry_answering_tag_names_with(page)
        self.assertEqual(_latest("python", "3.14.6").version, "3.14.6")
        reason = "the response links to a page already read"
        self.assert_invalid_response_logged(_PYTHON_TAG_NAMES_URL, reason, among_others=True)

    def test_tag_of_a_repository_the_registry_does_not_serve_costs_no_request_to_date_it(self):
        """Test that a version tag of a repository the registry does not serve is left undated, without asking."""
        self.requests.side_effect = mock_docker_registry(repository=RepositoryState.UNSERVED)
        self.assertEqual(_latest("spark-rm-base", "3.5.1").unserved, Unserved.REPOSITORY)
        requested = requested_urls(self.requests)
        self.assertIn("https://registry-1.docker.io/v2/library/spark-rm-base/tags/list?n=1000", requested)
        self.assertFalse([url for url in requested if url.startswith("https://registry.hub.docker.com/")])

    def test_other_registry_image_resolved(self):
        """Test that an image on a registry other than Docker Hub is resolved against that registry's host."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.1", DIGEST))
        latest = _latest("registry.gitlab.com/group/image", "1.0")
        self.assertEqual(latest.version, "1.1")
        self.assertEqual(DIGEST, latest.sha)
        self.assertIsNone(latest.publication.value)  # No push date (and so no cooldown) outside Docker Hub.
        self.assertTrue(any("registry.gitlab.com" in url for url in requested_urls(self.requests)))

    def test_other_registry_repository_path_excludes_host(self):
        """Test that the API repository path drops the registry host (a strict registry 404s on a host-prefixed one)."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.1", DIGEST))
        _latest("mcr.microsoft.com/devcontainers/typescript-node", "1.0")
        tags_list_urls = [url for url in requested_urls(self.requests) if "/tags/list" in url]
        self.assertTrue(tags_list_urls)
        for url in tags_list_urls:
            with self.subTest(url=url):
                self.assertIn("https://mcr.microsoft.com/v2/devcontainers/typescript-node/tags/list", url)
                self.assertNotIn("/v2/mcr.microsoft.com/", url)  # The host must not leak into the repository path.

    def test_explicit_docker_hub_host(self):
        """Test that an image with an explicit docker.io host is updated, querying the host-less Docker Hub URL."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.1", DIGEST))
        self.assertEqual(_latest("docker.io/library/redis", "1.0").version, "1.1")
        self.assertIn("/namespaces/library/repositories/redis/", self.requests.call_args.args[0])

    def test_up_to_date(self):
        """Test that the current tag and its digest are returned if it's up to date, so it can be pinned."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.0", DIGEST))
        latest = _latest("up_to_date", "1.0")
        self.assertEqual(latest.version, "1.0")
        self.assertEqual(DIGEST, latest.sha)

    def test_new_version_available(self):
        """Test that the new tag is returned if it's newer, its push date as its publication date."""
        self.requests.side_effect = mock_docker_registry(docker_tag("2.1", DIGEST))
        latest = _latest("new_version_available", "1.2")
        self.assertEqual(latest.version, "2.1")
        self.assertEqual(latest.publication.value, PAST_COOLDOWN_DATE)

    def test_which_listed_tag_the_reference_moves_to(self):
        """Test which listed tag the reference moves to, and that it takes that tag's digest."""
        for case, (image, current_tag, listed_tags, expected_tag) in {
            "the newest of several newer tags": ("new-versions", "1.2", ("2.2", "2.1", "2.3"), "2.3"),
            "the precise spelling of a version listed twice": (
                "two-spellings",
                "22.15.0",
                ("22.16", "22.16.0"),
                "22.16.0",
            ),
            "an eight-digit version that does not name a date": (
                "no-calendar-date",
                "3.24.1",
                ("20261332",),
                "20261332",
            ),
            "a version in the suffix": ("python", "3.14.6-alpine3.23", ("3.14.6-alpine3.24",), "3.14.6-alpine3.24"),
            "the main and the suffix version together": (
                "python",
                "3.14.6-alpine3.23",
                ("3.14.6-alpine3.23", "3.14.6-alpine3.24", "3.15.0-alpine3.24"),
                "3.15.0-alpine3.24",
            ),
            "a label prefix": (
                "ghcr.io/astral-sh/uv",
                "python3.12-bookworm-slim",
                ("python3.13-bookworm-slim",),
                "python3.13-bookworm-slim",
            ),
            "the spelling the registry lists": ("cimg/base", "2023.12", ("2024.01",), "2024.01"),
        }.items():
            with self.subTest(case=case):
                digests = dict(zip(listed_tags, (DIGEST1, DIGEST2, DIGEST3), strict=False))
                self.requests.side_effect = mock_docker_registry(*(docker_tag(*tag) for tag in digests.items()))
                latest = _latest(image, current_tag)
                self.assertEqual((latest.version, latest.sha), (expected_tag, digests[expected_tag]))

    def test_ignore_tags_without_digest(self):
        """Test that tags without digests are ignored, falling back to the next-highest version."""
        self.requests.side_effect = mock_docker_registry(docker_tag("2.2", DIGEST), docker_tag("2.3"))
        self.assertEqual(_latest("ignore_tags_without_digest", "1.2").version, "2.2")

    def test_equal_version_alias_tag_does_not_lend_its_digest(self):
        """Test that the current spelling keeps its own digest, not a co-listed alias tag's differing digest.

        The alias is spelled less precisely in one case, and more precisely in the other.
        """
        self.requests.side_effect = mock_docker_registry(docker_tag("22.15", DIGEST2), docker_tag("22.15.0", DIGEST1))
        for image, (current, digest) in {"alias": ("22.15.0", DIGEST1), "precise-alias": ("22.15", DIGEST2)}.items():
            with self.subTest(current):
                latest = _latest(image, current)
                self.assertEqual(latest.version, current)
                self.assertEqual(latest.sha, digest)

    def test_level_bound_anchors_to_the_current_tag(self):
        """Test that a level bound is anchored to the current tag, keeping updates within the pinned minor line."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.12.9", DIGEST1), docker_tag("3.13.0", DIGEST2))
        self.assertEqual(_latest("level-bounded", "3.12.1", level_bound(UpdateLevel.PATCH)).version, "3.12.9")

    def test_bound_narrows_candidates(self):
        """Test that a version bound drops out-of-bound tags so a bounded tag wins over a higher one, which it names."""
        self.requests.side_effect = mock_docker_registry(
            docker_tag("2.2-slim", DIGEST2), docker_tag("2.1-slim", DIGEST1), docker_tag("2.3-slim", DIGEST3)
        )
        latest = _latest("bounded", "1.2-slim", bound(Verb.ALLOW, "update<2.3"))
        self.assertEqual((latest.version, latest.excluded_version), ("2.2-slim", "2.3-slim"))

    def test_bound_excluding_the_current_tag_leaves_the_tag_its_digest(self):
        """Test that a tag its own bound excludes stays, and still gets the digest it serves."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.2", DIGEST1), docker_tag("1.3", DIGEST2))
        latest = _latest("bound_excluding_current", "1.2", bound(Verb.ALLOW, "update<1.1"))
        self.assertEqual((latest.version, latest.sha), ("1.2", DIGEST1))

    @kills.force_false(_resolved_tag, "version_bound == BLOCK_ALL_UPDATES")
    def test_tag_whose_update_is_ignored_costs_no_request_for_its_digest(self):
        """Test that a tag with an `ignore[update]` has its image's tag names listed, but its manifest not requested."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.2", DIGEST1), docker_tag("1.3", DIGEST2))
        self.assertEqual(_latest("ignored", "1.2", BLOCK_ALL_UPDATES).version, "1.2")
        requested = requested_urls(self.requests)
        self.assertIn("https://registry-1.docker.io/v2/library/ignored/tags/list?n=1000", requested)
        self.assertFalse([url for url in requested if "/manifests/" in url])

    def test_tag_names_paginated(self):
        """Test that the newest tag is returned even if the tag names listing is paginated."""
        self.requests.side_effect = mock_docker_registry(
            docker_tag("2.1", DIGEST1), docker_tag("2.2", DIGEST2), page_size=1
        )
        self.assertEqual(_latest("pagination", "1.2").version, "2.2")

    def test_tag_manifest_not_found(self):
        """Test that a listed tag whose manifest can't be fetched is skipped, leaving the current tag unchanged."""
        self.requests.side_effect = mock_docker_registry(names=["2.2"])
        self.assertEqual(_latest("manifest_not_found", "1.2").version, "1.2")
        url = "https://registry-1.docker.io/v2/library/manifest_not_found/manifests/2.2"
        self.assert_could_not_fetch_logged(url, status=HTTPStatus.NOT_FOUND)

    def test_cooldown_decides_eligibility(self):
        """Test that a tag is held back or adopted according to the cooldown the getter is passed."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.4", DIGEST, tag_last_pushed=days_ago(10)))
        for cooldown_days, expected in ((30, "1.3"), (5, "1.4")):
            with self.subTest(cooldown_days=cooldown_days):
                self.assertEqual(_latest("cooldown_argument", "1.3", cooldown_days=cooldown_days).version, expected)

    def test_newest_release_ignores_labels(self):
        """Test that the newest release is the image's, whatever labels its tag carries.

        The update keeps the reference's `slim` label, while the release that dates the image carries none.
        """
        recent = days_ago(10)
        old = days_ago(400)
        self.requests.side_effect = mock_docker_registry(  # Docker Hub lists the most recently pushed tag first
            docker_tag("3.14.7", DIGEST2, tag_last_pushed=recent), docker_tag("3.13-slim", DIGEST1, tag_last_pushed=old)
        )
        self.assertEqual(_latest("python", "3.12-slim").version, "3.13-slim")  # The update keeps the slim line...
        self.assertEqual(Release("3.14.7", recent), _newest_release("python"))  # ...staleness does not.

    def test_dated_snapshot_within_the_cooldown_is_held_back(self):
        """Test that a snapshot pushed too recently is held back, and the sibling below it adopted instead."""
        fresh = days_ago(2)
        eligible = days_ago(200)
        current = days_ago(955)
        self.requests.side_effect = mock_docker_registry(
            docker_tag("bookworm-20260803", DIGEST3, tag_last_pushed=fresh),
            docker_tag("bookworm-20250101", DIGEST2, tag_last_pushed=eligible),
            docker_tag("bookworm-20240110", DIGEST1, tag_last_pushed=current),
        )
        latest = _latest("debian", "bookworm-20240110")
        self.assertEqual(latest.version, "bookworm-20250101")
        self.assertEqual(latest.sha, DIGEST2)

    def test_newest_release_names_the_most_precise_tag(self):
        """Test that the release is named by the most precise of the tags pushed at that moment.

        Docker Hub pushes a tag together with the tags serving the same image, so `latest`, `3`, `3.14` and
        `3.14.7` carry one push date between them.
        """
        pushed = days_ago(10)
        self.requests.side_effect = registry_serving_one_digest("latest", "3", "3.14", "3.14.7", pushed=pushed)
        self.assertEqual(Release("3.14.7", pushed), _newest_release("python"))

    def test_newest_release_ignores_cooldown(self):
        """Test that the newest release is the newest tag even when that tag is held back by the cooldown."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.4", DIGEST, tag_last_pushed=FRESH_DATE))
        self.assertEqual(_latest("newest_release", "1.3").version, "1.3")  # 1.4 is held back by the cooldown...
        self.assertEqual(Release("1.4", FRESH_DATE), _newest_release("newest_release"))

    def test_newest_release_ignores_version_bound(self):
        """Test that the newest release is the newest tag even when a bound excludes it from the update."""
        old = days_ago(400)
        newest = days_ago(10)
        self.requests.side_effect = mock_docker_registry(
            docker_tag("1.4", DIGEST1, tag_last_pushed=old), docker_tag("2.0", DIGEST2, tag_last_pushed=newest)
        )
        self.assertEqual(
            _latest("bounded_staleness", "1.3", bound(Verb.ALLOW, "update<2")).version, "1.4"
        )  # The bound keeps the update below 2.0...
        # ...but 2.0 still defines staleness:
        self.assertEqual(Release("2.0", newest), _newest_release("bounded_staleness"))

    def test_no_newest_release_for_other_registry(self):
        """Test that no newest release is reported for non-Docker-Hub registries, which expose no push date."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.1", DIGEST), challenge=False)
        self.assertIsNone(_newest_release("mcr.microsoft.com/dotnet/sdk"))

    def test_no_newest_release_without_tags(self):
        """Test that no newest release is set when the registry lists no tags at all."""
        self.requests.side_effect = mock_docker_registry()
        self.assertIsNone(_newest_release("no_tags"))

    @patch_environ({"DOCKER_HUB_USERNAME": "joe_doe", "DOCKER_HUB_TOKEN": "pat123"})  # nosec
    @patch_post()
    def test_user_bearer_token(self, mock_post: Mock):
        """Test that the credentials are used for both the per-tag metadata and the OCI registry token requests."""
        self.requests.side_effect = mock_docker_registry(docker_tag("2.1", DIGEST))
        self.assertEqual(_latest("new_version_available_with_credentials", "1.2").version, "2.1")
        mock_post.assert_called_once_with(
            "https://hub.docker.com/v2/auth/token",
            timeout=10,
            json={"identifier": "joe_doe", "secret": "pat123"},  # nosec
        )
        token_call = next(call for call in self.requests.call_args_list if "auth.docker.io" in call.args[0])
        self.assertEqual(token_call.kwargs["auth"], ("joe_doe", "pat123"))  # nosec

    def test_anonymous_registry_token_without_credentials(self):
        """Test that an anonymous registry token is requested (no basic auth) when no credentials are set."""
        self.requests.side_effect = mock_docker_registry(docker_tag("2.1", DIGEST))
        _latest("new_version_available", "1.2")
        token_call = next(call for call in self.requests.call_args_list if "auth.docker.io" in call.args[0])
        self.assertIsNone(token_call.kwargs["auth"])

    def test_registry_without_auth_challenge(self):
        """Test that a registry that doesn't challenge for auth (e.g. mcr.microsoft.com) is queried without a token."""
        self.requests.side_effect = mock_docker_registry(docker_tag("1.1", DIGEST), challenge=False)
        latest = _latest("mcr.microsoft.com/dotnet/sdk", "1.0")
        self.assertEqual(latest.version, "1.1")
        self.assertEqual(DIGEST, latest.sha)
        tags_call = next(call for call in self.requests.call_args_list if "/tags/list" in call.args[0])
        self.assertEqual(tags_call.kwargs["headers"], {})  # No Authorization header for an anonymous registry.

    def test_tag_whose_push_date_cannot_be_fetched_holds_back_the_tags_in_between(self):
        """Test that a Docker Hub tag whose push date can't be fetched holds back the tags in between, logging why."""
        self.requests.side_effect = mock_docker_registry(
            docker_tag("1.0", DIGEST1),
            docker_tag("1.1", DIGEST2),
            docker_tag("1.2", DIGEST3),
            unavailable=Endpoint.PUSH_DATE,
        )
        latest = _latest("push_date_unavailable", "1.0")
        self.assertEqual(latest.version, "1.0")
        self.assertEqual(DIGEST1, latest.sha)
        requested = requested_urls(self.requests)
        tags = "https://registry.hub.docker.com/v2/namespaces/library/repositories/push_date_unavailable/tags/"
        self.assertEqual([url for url in requested if url.startswith(tags)], [f"{tags}1.2"])
        log_method, fields = cooldown_not_verified(
            _undated_candidate_inquiry(_UNDATED_TAG, "push_date_unavailable", "1.2", "1.0"),
            "HTTP 503 Service Unavailable",
        )
        self.assert_error_logged(log_method, **fields)


def _latest(
    image: str, current_tag: str, version_bound: VersionBound = NO_BOUND, cooldown_days: int = COOLDOWN.default
) -> DependencyVersion:
    """Return what the source resolves for the image and tag, as a test writes them."""
    return _latest_tag(PinnedDependency(image, current_tag), version_bound, cooldown_days)


def _registry_answering_tag_names_with(answer: Mock) -> RequestStub:
    """Return what the registry answers a request with: the answer for its tag names, and a mock for the rest."""
    registry = mock_docker_registry()

    def get(url: str, **request: object) -> Mock:
        return answer if "/tags/list" in url else registry(url, **request)

    return get


def _newest_release(image: str) -> Release | None:
    """Return the image's newest release, as the source reports it about the image."""
    return _project(PinnedDependency(image, "latest")).newest


@patch_environ()
class GetLatestTagForFloatingTagTest(RegistryRequestsMixin, LoggingTestCase):
    """Unit tests for resolving a tag that names no version: a floating tag, a snapshot, or a tag that is neither."""

    def test_highest_concrete_alias(self):
        """Test that a floating tag resolves to the highest-versioned tag sharing its digest, and to that digest."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7", "3.14", "3")
        latest = _latest("python", "latest")
        self.assertEqual(latest.version, "3.14.7")
        self.assertEqual(latest.sha, DIGEST)

    def test_alias_the_floating_tag_lands_on(self):
        """Test that a floating tag lands on the alias carrying its labels, at the most precise version they name."""
        for case, (aliases, image, tag, version) in {
            # The floating tag's words beat a suffixless alias it ties with.
            "the floating tag's labels": (
                ("trixie", "26.7.0-trixie", "26.7-trixie", "26-trixie", "26.7.0", "26.7", "26"),
                "node",
                "trixie",
                "26.7.0-trixie",
            ),
            # The variant word carrying the most precise version wins.
            "the most precise suffix version": (
                ("lts-alpine", "lts-alpine3.24", "24-alpine", "24-alpine3.24", "24.19.0-alpine", "24.19.0-alpine3.24"),
                "node",
                "lts-alpine",
                "24.19.0-alpine3.24",
            ),
            # A label for a bundled component, such as `php8.3`, is not read as a version.
            "another label": (
                ("latest", "php8.3", "php8.3-apache", "7.1.0", "7.1.0-apache", "7.1", "7"),
                "wordpress",
                "latest",
                "7.1.0",
            ),
        }.items():
            with self.subTest(case):
                self.requests.side_effect = registry_serving_one_digest(*aliases)
                self.assertEqual(_latest(image, tag).version, version)

    def test_alias_carrying_the_variant_of_the_floating_tag_but_not_its_channel(self):
        """Test that a floating tag lands on the alias carrying its variant, not on one carrying its channel.

        An alias carrying the channel floats on, `24-lts` naming whichever 24 release is the LTS one, so the pin
        keeps the variant word and drops the channel word even where a version tag carries it.
        """
        self.requests.side_effect = registry_serving_one_digest("lts-alpine", "24-alpine", "24-lts")
        latest = _latest("node", "lts-alpine")
        self.assertEqual(latest.version, "24-alpine")
        self.assertEqual(latest.floating, FloatingPin.RESOLVED)

    def test_alias_on_a_later_page(self):
        """Test that a floating tag whose aliases the listing pages past the first is resolved all the same."""
        first_page = [docker_tag(f"1.{index}", DIGEST2) for index in range(100)]
        aliases = [docker_tag("lts-alpine", DIGEST1), docker_tag("24.19.0-alpine3.24", DIGEST1)]
        self.requests.side_effect = mock_docker_registry(*first_page, *aliases)
        self.assertEqual(_latest("node", "lts-alpine").version, "24.19.0-alpine3.24")

    def test_alias_on_a_page_after_one_holding_other_digests(self):
        """Test that an alias is found on a later page, the aliases of one digest being interleaved with other tags."""
        listed = [docker_tag("latest", DIGEST1), docker_tag("3", DIGEST1)]
        listed += [docker_tag(f"1.{index}", DIGEST2) for index in range(98)]  # The page ends on another digest.
        listed.append(docker_tag("3.14.7", DIGEST1))  # The most precise alias, on the page after it.
        self.requests.side_effect = mock_docker_registry(*listed, page_size=100)
        self.assertEqual(_latest("python", "latest").version, "3.14.7")

    def test_tag_listed_below_the_page_cap(self):
        """Test that a floating tag the listing pages past the cap is left as it is, at a bounded cost."""
        self.requests.side_effect = mock_docker_registry(*_tags_past_the_page_cap())
        latest = _latest("node", "lts-alpine")
        self.assertEqual(latest.version, "lts-alpine")
        self.assertEqual(latest.floating, FloatingPin.NOT_AMONG_EXAMINED)
        listings = [call for call in self.requests.call_args_list if "/tags?" in call.args[0]]
        self.assertEqual(len(listings), _MAX_TAG_LISTING_PAGES)

    @kills.append(
        FloatingPin,
        "if self in (FloatingPin.NOT_LISTED, FloatingPin.NO_MANIFEST",
        ", FloatingPin.NOT_AMONG_EXAMINED",
    )
    def test_newest_release_when_the_listing_was_cut_short(self):
        """Test that a floating tag the listing may hold below the page cap is dated by the image's newest release."""
        self.requests.side_effect = mock_docker_registry(*_tags_past_the_page_cap(STALE_DATE))
        latest = _latest("node", "lts-alpine")
        newest_on_the_first_page = f"1.{_TAG_LISTING_PAGE_SIZE - 1}"
        self.assertIsNone(latest.unserved)  # The registry may well serve the tag, so the newest release dates it.
        self.assertEqual(Release(newest_on_the_first_page, STALE_DATE), _newest_release("node"))

    def test_listing_read_one_page_past_the_aliases(self):
        """Test that the listing is read until a page holds no alias, which is what says the aliases are exhausted."""
        aliases = [docker_tag("latest", DIGEST1), docker_tag("3.14.7", DIGEST1)]
        listed_below = [docker_tag(f"1.{index}", DIGEST2) for index in range(198)]
        self.requests.side_effect = mock_docker_registry(*aliases, *listed_below)
        self.assertEqual(_latest("python", "latest").version, "3.14.7")
        self.assertEqual(
            len([call for call in self.requests.call_args_list if "/tags?" in call.args[0]]), 2
        )  # The aliases sit on the first page, and the second holds none of them.

    def test_an_up_to_date_tag_costs_no_push_date_request(self):
        """Test that a tag with no newer one is resolved without asking Docker Hub when it was pushed."""
        self.requests.side_effect = mock_docker_registry(docker_tag("12.15", DIGEST))
        self.assertEqual(_latest("debian", "12.15").sha, DIGEST)
        requested = requested_urls(self.requests)
        self.assertNotIn(
            "https://registry.hub.docker.com/v2/namespaces/library/repositories/debian/tags/12.15", requested
        )

    def test_dated_snapshot_tag_without_a_manifest(self):
        """Test that a snapshot tag the registry serves no manifest for keeps its tag, with no digest to pin it.

        The tag names a version, so the image's newest release dates it whether or not the registry serves it.
        """
        pushed = days_ago(10)
        self.requests.side_effect = mock_docker_registry(
            docker_tag("12.15", DIGEST, tag_last_pushed=pushed), names=["bookworm-20260803"]
        )
        latest = _latest("debian", "bookworm-20260803")
        self.assertEqual(latest.version, "bookworm-20260803")
        self.assertEqual(latest.sha, "")
        self.assertIsNone(latest.unserved)

    def test_newest_release_for_a_floating_tag(self):
        """Test that a reference on a floating tag is measured against the image's newest release.

        The run pins the tag to the version it serves, and that version names the same dependency as any other.
        """
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7", pushed=STALE_DATE)
        latest = _latest("python", "latest")
        self.assertEqual(latest.version, "3.14.7")
        self.assertIsNone(latest.unserved)

    @kills.delete(_resolved_tag, "sha=tag.digest, ")
    @kills.append(
        _resolved_tag,
        "return DependencyVersion(version=current.name, sha=tag.digest, publication=tag.pushed",
        ", unserved=Unserved.VERSION",
    )
    def test_tag_naming_neither_a_version_nor_a_channel(self):
        """Test that a tag such as `dev-2024` keeps its tag, is pinned to the digest it serves, and is dated."""
        self.requests.side_effect = registry_serving_one_digest("dev-2024", "dev", "12.15", "12", pushed=STALE_DATE)
        latest = _latest("debian", "dev-2024")
        self.assertEqual(latest.version, "dev-2024")
        self.assertEqual(latest.sha, DIGEST)
        self.assertIsNone(latest.floating)  # The tag names no channel, so no pin of its floats.
        self.assertIsNone(latest.unserved)

    @kills.delete(_resolved_tag, ", unserved=Unserved.VERSION")
    def test_no_newest_release_when_the_registry_serves_no_manifest(self):
        """Test that a tag such as `dev-2024` the registry serves no manifest for is dated by no release."""
        self.requests.side_effect = mock_docker_registry(docker_tag("4.7.0", DIGEST, tag_last_pushed=STALE_DATE))
        latest = _latest("acme/api", "dev-2024")
        self.assertEqual(latest.version, "dev-2024")
        self.assertEqual(latest.sha, "")  # The registry serves no manifest, so there is no digest to pin.
        self.assertEqual(latest.unserved, Unserved.VERSION)

    def test_shortest_alias_wins_when_the_tag_names_no_variant(self):
        """Test that a floating tag naming no variant lands on the alias that adds none, versioned or not."""
        for case, image, aliases, expected in (
            ("unversioned variant", "node", ("latest", "26.7.0", "26.7", "26", "26.7.0-trixie", "26-trixie"), "26.7.0"),
            ("versioned variant", "amazoncorretto", ("latest", "8u504", "8-al2023", "8-al2023-jdk", "8-jdk", "8"), "8"),
        ):
            with self.subTest(case=case):
                self.requests.side_effect = registry_serving_one_digest(*aliases)
                self.assertEqual(_latest(image, "latest").version, expected)

    def test_tag_not_listed(self):
        """Test that a floating tag the registry does not list is left as it is, and dated by no release."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14.7", DIGEST, tag_last_pushed=STALE_DATE))
        latest = _latest("python", "latest")
        self.assertEqual(latest.version, "latest")
        self.assertEqual(latest.floating, FloatingPin.NOT_LISTED)
        self.assertEqual(latest.unserved, Unserved.VERSION)

    def test_listing_unavailable(self):
        """Test that a floating tag is left as it is when the tag listing can't be fetched, and the failure logged."""
        self.requests.side_effect = mock_docker_registry(unavailable=Endpoint.TAG_DIGESTS)
        self.assertEqual(_latest("python", "latest").version, "latest")
        url = "https://registry.hub.docker.com/v2/namespaces/library/repositories/python/tags?page_size=100"
        self.assert_could_not_fetch_logged(url, status=HTTPStatus.SERVICE_UNAVAILABLE)

    @kills.prepend(
        _walked_floating_tag,
        "for candidate in ordered",
        "_ = [_manifest_digest(image, tag.name) for tag in ordered[:_MAX_FLOATING_TAG_PROBES]]\n    ",
    )
    def test_walk_stops_at_the_first_tag_serving_the_digest(self):
        """Test that the walk asks for one manifest per candidate down to the match, and for none below it."""
        served = ("latest", "3.14.7", "3.14", "3")  # `3.15.0` is newer than the image the floating tag serves.
        tags = [docker_tag(name, DIGEST1) for name in served] + [docker_tag("3.15.0", DIGEST2)]
        self.requests.side_effect = mock_docker_registry(*tags)
        self.assertEqual(_latest("ghcr.io/owner/python", "latest").version, "3.14.7")
        manifests = [
            call.args[0].rsplit("/", maxsplit=1)[-1]
            for call in self.requests.call_args_list
            if "/manifests/" in call.args[0]
        ]
        self.assertEqual(manifests, ["latest", "3.15.0", "3.14.7"])  # `3.14` and `3` sort below the match.

    def test_walk_keeps_the_words_of_the_floating_tag(self):
        """Test that the walk lands on an alias carrying the floating tag's words, not on a shorter one it ties with."""
        served = ("trixie", "26.7.0-trixie", "26.7-trixie", "26.7.0", "26.7", "26")
        self.requests.side_effect = registry_serving_one_digest(*served)
        self.assertEqual(_latest("ghcr.io/owner/node", "trixie").version, "26.7.0-trixie")

    def test_walk_gives_up_before_examining_every_tag(self):
        """Test that a floating tag no version tag near the top of the listing serves is left as it is."""
        listed = [docker_tag(f"3.0.{index}", DIGEST2) for index in range(100)]
        self.requests.side_effect = mock_docker_registry(docker_tag("latest", DIGEST1), *listed)
        latest = _latest("ghcr.io/owner/python", "latest")
        self.assertEqual(latest.version, "latest")
        self.assertEqual(latest.floating, FloatingPin.NO_VERSION_TAG_EXAMINED)
        self.assertEqual(latest.sha, DIGEST1)
        manifests = [call for call in self.requests.call_args_list if "/manifests/" in call.args[0]]
        # The walk asked the floating tag for its digest, then spent its budget on the newest version tags:
        self.assertEqual(len(manifests), _MAX_FLOATING_TAG_PROBES + 1)

    def test_floating_tag_on_another_registry_the_walk_finds_no_match_for(self):
        """Test that a floating tag no version tag of the registry serves is left as it is."""
        self.requests.side_effect = mock_docker_registry(docker_tag("latest", DIGEST1), docker_tag("3.14.7", DIGEST2))
        latest = _latest("ghcr.io/owner/python", "latest")
        self.assertEqual(latest.version, "latest")
        self.assertEqual(latest.floating, FloatingPin.NO_VERSION_TAG)

    def test_floating_tag_on_another_registry_without_a_manifest(self):
        """Test that a floating tag the registry serves no manifest for is left as it is, its digest unknown."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14.7", DIGEST), names=["latest", "3.14.7"])
        latest = _latest("ghcr.io/owner/python", "latest")
        self.assertEqual(latest.version, "latest")
        self.assertEqual(latest.floating, FloatingPin.NO_MANIFEST)

    def test_digest_without_concrete_tag(self):
        """Test that a floating tag whose digest no concrete tag serves is left as it is."""
        self.requests.side_effect = registry_serving_one_digest("dev", "prod")
        latest = _latest("acme/api", "dev")
        self.assertEqual(latest.version, "dev")
        self.assertEqual(latest.floating, FloatingPin.NO_VERSION_TAG)

    def test_floating_tag_on_another_registry(self):
        """Test that a floating tag on a registry other than Docker Hub resolves to the tag serving its digest."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7", "3.14", "3")
        latest = _latest("ghcr.io/owner/python", "latest")
        self.assertEqual(latest.version, "3.14.7")
        self.assertEqual(latest.sha, DIGEST)
        self.assertEqual(latest.floating, FloatingPin.RESOLVED)


def _tags_past_the_page_cap(pushed: datetime | None = None) -> list[dict[str, JSON]]:
    """Return more tags than the page cap reaches, so the listing is cut short before it has been read out."""
    listed = _MAX_TAG_LISTING_PAGES * _TAG_LISTING_PAGE_SIZE + 1
    return [docker_tag(f"1.{index}", DIGEST, tag_last_pushed=pushed) for index in range(listed)]


class RegistryTokenTest(LoggingTestCase):
    """Unit tests for discovering and fetching a registry pull token."""

    @patch_get(Mock(side_effect=requests.exceptions.ConnectionError))
    def test_probe_network_error(self):
        """Test that a network error probing the registry yields no token (anonymous) instead of crashing."""
        self.assertIsNone(_registry_token("ghcr.io", "owner/repo"))

    @patch_get()
    def test_token_request_failure(self, mock_get: Mock):
        """Test that a failed token request (after a valid auth challenge) yields no token instead of crashing."""
        probe = "https://ghcr.io/v2/"
        mock_get.side_effect = [probe_response(probe, challenge=True), service_unavailable(token_endpoint(probe))]
        self.assertIsNone(_registry_token("ghcr.io", "owner/repo"))
        self.assert_could_not_fetch_logged(token_endpoint(probe), status=HTTPStatus.SERVICE_UNAVAILABLE)
