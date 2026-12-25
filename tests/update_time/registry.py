"""Test helpers that simulate an OCI registry (plus Docker Hub) and the shared image-updater test suite."""

import unittest
from enum import Enum, auto
from http import HTTPStatus
from typing import Final, cast
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse
lazy from collections.abc import Mapping
lazy from datetime import datetime

from mutation_time.mutation import kills

from update_time.domain import redundancy
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency import DependencyVersion, FloatingPin, Unserved
from update_time.domain.redundancy import Cause, CauseAndConsequence, Consequence
from update_time.domain.reference import DriftedPin, DriftKind
from update_time.domain.source import NotLookedUp, Source
from update_time.primitives.location import Location
from update_time.references.resolve import _warn_about_redundant_update_directives, latest_version
from update_time.references.rewrite import _Rewriter
from update_time.sources import oci
from update_time.sources.docker_hub import _listing_page
lazy from update_time.formats.json import JSON

from tests.file_mocks import mock_path
from tests.http_mocks import RequestStub, error_response, mock_response

from .base_test_cases import LoggingTestCase
from .domain_objects import days_ago
from .fixtures import DIGEST, DIGEST1, DIGEST2, DIGEST3, FRESH_DATE, PAST_COOLDOWN_DATE, STALE_DATE
from .run_settings import staleness_disabled
from .sources.docker_hub_answers import docker_hub_version, docker_tag
from .sources.github_answers import repository_url


class RegistryRequestsMixin(unittest.TestCase):
    """Mix in to patch Session.get and Session.head with one shared mock, exposed as `self.requests`."""

    def setUp(self) -> None:
        """Patch Session.get and Session.head with a single shared mock for the duration of the test."""
        super().setUp()
        self.requests = Mock()
        for target in ("requests.Session.get", "requests.Session.head"):
            patcher = patch(target, self.requests)
            self.addCleanup(patcher.stop)
            patcher.start()


# An image on each kind of registry, named by a repository its registry does not serve, and whether the registry
# challenges for a token.
_UNSERVED_REPOSITORIES: Final[frozendict[str, tuple[str, bool]]] = frozendict(
    {
        "Docker Hub": ("spark-rm-base", True),
        "another registry": ("ghcr.io/acme/spark-rm-base", True),
        "an anonymous registry": ("mcr.microsoft.com/acme/spark-rm-base", False),
    }
)


class ImageUpdaterTestMixin(RegistryRequestsMixin, LoggingTestCase):
    """Shared tests for the updaters that rewrite `image:tag[@digest]` references via `update_file`/`image_source`.

    A concrete suite supplies how its format writes a reference and how its files are found, through `reference` and
    `run_updater`.
    """

    def test_no_changes(self) -> None:
        """Test that an image already at the latest pinned tag is left unchanged."""
        self.requests.side_effect = mock_docker_registry()
        self.assert_file_left_as_it_is(self.updated_file(self.reference(f"python:3.14@{DIGEST}")))

    def updated_file(self, contents: str) -> Mock:
        """Run the updater on a file holding the contents, and return that file."""
        mock_file = mock_path(contents)
        self.run_updater(mock_file)
        return mock_file

    def run_updater(self, mock_file: Mock) -> None:
        """Discover `mock_file` and run the updater."""
        raise NotImplementedError

    def reference(self, image: str) -> str:
        """Return `image` embedded in the file format the updater rewrites (e.g. `FROM {image}` and a newline)."""
        raise NotImplementedError

    def test_tag_inside_the_cooldown_is_logged_as_held_back(self) -> None:
        """Test that a tag pushed inside the cooldown is logged as held back, naming the marker that sets a cooldown."""
        cases = {"the run's cooldown": ("", COOLDOWN.default, 1), "a marker's cooldown": ("set[cooldown=30]", 30, 2)}
        for case, (directive, days, line) in cases.items():
            with self.subTest(case):
                self.requests.side_effect = mock_docker_registry(
                    docker_tag("3.15", DIGEST2, tag_last_pushed=FRESH_DATE)
                )
                marker = self.marker_line(directive) if directive else ""
                mock_file = self.updated_file(marker + self.reference(f"python:3.14@{DIGEST1}"))
                mock_file.write_text.assert_not_called()
                location = Location(mock_file, line)
                self.assert_held_back_by_cooldown_logged("python", "3.15", location, days=days, directive=directive)
                self.assert_no_warnings_logged()

    def marker_line(self, directive: str) -> str:
        """Return the directive as a marker on a line of its own, the placement every format accepts."""
        return f"# update-time: {directive}\n"

    @kills.replace(oci, "may_report_archival=_may_report_archival", "may_report_archival=bool", case="ignore[archived]")
    @kills.replace(redundancy, "Cause.NO_STALENESS_DATES,", "Cause.NO_COOLDOWN_DATES,", case="set[stale-after=90]")
    def test_marker_outside_docker_hub_is_reported_as_redundant(self) -> None:
        """Test that `set[stale-after]` or `ignore[archived]` is redundant for an image without a GitHub repository."""
        cases = {"set[stale-after=90]": Cause.NO_STALENESS_DATES, "ignore[archived]": Cause.NO_GITHUB_REPOSITORY}
        for directive, reason in cases.items():
            with self.subTest(directive=directive):
                self.requests.side_effect = mock_docker_registry(docker_tag("3.15", DIGEST2))
                marker = self.marker_line(directive)
                mock_file = self.updated_file(marker + self.reference(f"ghcr.io/owner/python:3.14@{DIGEST1}"))
                updated = marker + self.reference(f"ghcr.io/owner/python:3.15@{DIGEST2}")
                mock_file.write_text.assert_called_once_with(updated)
                self.assert_redundant_directive_logged(
                    reason, "ghcr.io/owner/python", Location(mock_file, 2), directive
                )

    def test_floating_pin_marker_on_a_version_tag_is_reported_as_redundant(self) -> None:
        """Test that `allow[floating-pin]` on a tag naming a version is reported, since that tag does not float."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.15", DIGEST2))
        marker = self.marker_line("allow[floating-pin]")
        mock_file = self.updated_file(marker + self.reference(f"python:3.14@{DIGEST1}"))
        mock_file.write_text.assert_called_once_with(marker + self.reference(f"python:3.15@{DIGEST2}"))
        self.assert_redundant_directive_logged(
            Cause.PIN_NOT_FLOATING, "python", Location(mock_file, 2), "allow[floating-pin]"
        )

    def test_stale_image_names_the_newest_tag(self) -> None:
        """Test that a stale image is warned about by its newest tag."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.15", DIGEST2, tag_last_pushed=STALE_DATE))
        mock_file = self.updated_file(self.marker_line("ignore[update]") + self.reference(f"python:3.14@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_stale_dependency_logged("python", "3.15", Location(mock_file, 2))

    @staleness_disabled()
    def test_archived_image_warned_with_the_staleness_check_switched_off(self) -> None:
        """Test that an image whose Docker Hub repository is archived is warned about and updated, staleness off."""
        self.requests.side_effect = mock_docker_registry(
            docker_tag("1.31", DIGEST2), repository=RepositoryState.ARCHIVED
        )
        image = "nginxinc/nginx-unprivileged"
        mock_file = self.updated_file(self.reference(f"{image}:1.30@{DIGEST1}"))
        mock_file.write_text.assert_called_once_with(self.reference(f"{image}:1.31@{DIGEST2}"))
        self.assert_archived_repository_logged(image, Location(mock_file, 1))

    @kills.delete(oci._may_report_archival, " or not _source_repository(pinned).absent")
    @staleness_disabled()
    def test_archived_repository_of_an_image_outside_docker_hub_warned(self) -> None:
        """Test that an image outside Docker Hub is warned about when GitHub archived its repository, staleness off."""
        documents: dict[str, dict[str, JSON]] = {
            manifest_url("owner/python", "3.14"): {"config": config_descriptor(DIGEST3)},
            blob_url("owner/python", DIGEST3): image_config("https://github.com/owner/python"),
            repository_url("owner/python"): {"archived": True},
        }
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST), documents=documents)
        mock_file = self.updated_file(self.reference(f"ghcr.io/owner/python:3.14@{DIGEST}"))
        self.assert_archived_repository_logged("ghcr.io/owner/python", Location(mock_file, 1))

    @kills.replace(oci, "may_report_archival=_may_report_archival", "may_report_archival=lambda _name: False")
    def test_ignore_archived_on_an_active_repository_is_reported_as_redundant(self) -> None:
        """Test that an `ignore[archived]` on an image whose repository is active is reported as redundant."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.15", DIGEST2))
        marker = self.marker_line("ignore[archived]")
        mock_file = self.updated_file(marker + self.reference(f"python:3.14@{DIGEST1}"))
        mock_file.write_text.assert_called_once_with(marker + self.reference(f"python:3.15@{DIGEST2}"))
        self.assert_redundant_ignore_archived_logged("python", Location(mock_file, 2))

    def test_snapshot_on_a_living_image_is_not_stale(self) -> None:
        """Test that a snapshot pinned long ago is not reported as stale while its image keeps publishing.

        The snapshot is 512 days old and debian released 10 days ago, so the reference is dated by the release.
        """
        recent = days_ago(10)
        snapshot = "bookworm-20240110"
        self.requests.side_effect = mock_docker_registry(
            docker_tag("13.2", DIGEST2, tag_last_pushed=recent),
            docker_tag(snapshot, DIGEST1, tag_last_pushed=STALE_DATE),
        )
        self.updated_file(self.reference(f"debian:{snapshot}@{DIGEST1}")).write_text.assert_not_called()
        self.assert_no_warnings_logged()

    def test_bumped(self) -> None:
        """Test that the image tag and digest are bumped when a newer version is available."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.15", DIGEST2))
        mock_file = self.updated_file(self.reference(f"python:3.14@{DIGEST1}"))
        mock_file.write_text.assert_called_once_with(self.reference(f"python:3.15@{DIGEST2}"))
        self.assert_new_version_logged("python", docker_hub_version("3.15"), Location(mock_file, 1))
        self.assert_no_warnings_logged()

    def test_digest_drift_warned_not_repinned(self) -> None:
        """Test that a pinned image whose tag was re-pushed inside the cooldown is warned about, not rewritten."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST2, tag_last_pushed=FRESH_DATE))
        mock_file = self.updated_file(self.reference(f"python:3.14@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(mock_file, "python", "3.14"))
        self.assert_no_new_version_logged()

    @staticmethod
    def drifted(mock_file: Mock, image: str, tag: str, line: int = 1) -> DriftedPin:
        """Return the drifted pin of the image and tag at the line, re-pointed from `DIGEST1` to `DIGEST2`."""
        return DriftedPin(image, tag, Location(mock_file, line), DIGEST1, kind=DriftKind.DIGEST, new_sha=DIGEST2)

    @kills.delete(oci._resolved_tag, ", publication=tag.pushed")
    def test_drift_inside_the_cooldown_is_held_back_silently(self) -> None:
        """Test that a tag naming neither a version nor a channel, re-pushed inside the cooldown, is left unreported."""
        self.requests.side_effect = mock_docker_registry(docker_tag("dev-2024", DIGEST2, tag_last_pushed=FRESH_DATE))
        mock_file = self.updated_file(self.reference_adopting_drift(self.reference(f"debian:dev-2024@{DIGEST1}")))
        mock_file.write_text.assert_not_called()
        self.assertTrue(self.requests.called)
        self.assert_no_warnings_logged()
        self.assert_no_info_logged()

    def reference_adopting_drift(self, reference: str) -> str:
        """Return the reference with a marker opting it into adopting hash drift on the line above it."""
        return self.marker_line("allow[hash-drift]") + reference

    def test_digest_drift_whose_push_date_cannot_be_fetched_is_held_back_with_the_reason(self) -> None:
        """Test that a re-pushed tag whose push date cannot be fetched is left as it is, the failure logged."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST2), unavailable=Endpoint.PUSH_DATE)
        mock_file = self.updated_file(self.reference_adopting_drift(self.reference(f"python:3.14@{DIGEST1}")))
        mock_file.write_text.assert_not_called()
        self.assert_could_not_fetch_logged(status=HTTPStatus.SERVICE_UNAVAILABLE)
        self.assert_undated_drift_logged(self.drifted(mock_file, "python", "3.14", 2), "HTTP 503 Service Unavailable")

    def test_digest_drift_under_a_zero_day_cooldown_is_adopted_without_its_push_date(self) -> None:
        """Test that a re-pushed tag opted into drift with a zero-day cooldown is re-pinned although it is undated."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST2), unavailable=Endpoint.PUSH_DATE)
        marker = self.marker_line("allow[hash-drift] set[cooldown=0]")
        mock_file = self.updated_file(marker + self.reference(f"python:3.14@{DIGEST1}"))
        mock_file.write_text.assert_called_once_with(marker + self.reference(f"python:3.14@{DIGEST2}"))
        self.assert_adopted_drift_logged(self.drifted(mock_file, "python", "3.14", 2))

    def test_digest_drift_adopted_with_marker(self) -> None:
        """Test that an `allow[hash-drift]` marker re-pins a re-pushed tag to the digest it now serves."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST2))
        mock_file = self.updated_file(self.reference_adopting_drift(self.reference(f"python:3.14@{DIGEST1}")))
        mock_file.write_text.assert_called_once_with(
            self.reference_adopting_drift(self.reference(f"python:3.14@{DIGEST2}"))
        )
        self.assert_adopted_drift_logged(self.drifted(mock_file, "python", "3.14", 2))
        self.assert_no_warnings_logged()

    def test_digest_drift_on_another_registry_adopted_with_marker(self) -> None:
        """Test that an `allow[hash-drift]` marker re-pins a re-pushed tag on a registry that does not date a push."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST2))
        image = "ghcr.io/owner/python"
        mock_file = self.updated_file(self.reference_adopting_drift(self.reference(f"{image}:3.14@{DIGEST1}")))
        mock_file.write_text.assert_called_once_with(
            self.reference_adopting_drift(self.reference(f"{image}:3.14@{DIGEST2}"))
        )
        self.assert_adopted_drift_logged(self.drifted(mock_file, image, "3.14", 2))
        self.assert_no_warnings_logged()

    def test_pinned_floating_tag_on_another_registry_drift_warned(self) -> None:
        """Test that a floating tag off Docker Hub serving another digest than it records is warned about."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7", digest=DIGEST2)
        image = "ghcr.io/owner/python"
        mock_file = self.updated_file(self.reference(f"{image}:latest@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(mock_file, image, "latest"))

    def test_pinned_floating_tag_on_another_registry_serving_no_concrete_version_drift_warned(self) -> None:
        """Test that a drifted floating tag off Docker Hub is warned about when only floating tags serve its image."""
        self.requests.side_effect = registry_serving_one_digest("dev", "prod", digest=DIGEST2)
        image = "ghcr.io/acme/api"
        mock_file = self.updated_file(self.reference(f"{image}:dev@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(mock_file, image, "dev"))

    def test_reference_naming_no_version_is_pinned_to_the_version_latest_serves(self) -> None:
        """Test that a reference without a tag, or with a floating one, is pinned to the version `latest` serves."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7")
        for case, image in {
            "no tag": "python",
            "a floating tag": "python:latest",
            "a digest but no tag": f"python@{DIGEST}",
            "a floating tag at its digest": f"python:latest@{DIGEST}",
        }.items():
            with self.subTest(case):
                mock_file = self.updated_file(self.reference(image))
                mock_file.write_text.assert_called_once_with(self.reference(f"python:3.14.7@{DIGEST}"))
                self.assert_pinned_logged("python", "3.14.7", DIGEST, Location(mock_file, 1))
                self.assert_no_warnings_logged()

    def test_drifted_reference_naming_a_digest_but_no_tag(self) -> None:
        """Test that a drifted reference that does not name a tag is warned about by the image's name alone."""
        self.requests.side_effect = registry_serving_one_digest("latest", "prod", digest=DIGEST2)
        mock_file = self.updated_file(self.reference(f"acme/api@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(mock_file, "acme/api", ""))

    def test_pin_unpinned_image(self) -> None:
        """Test that an image referenced by tag only is pinned with the latest tag and digest."""
        self.assert_update_written("3.15", self.reference("python:3.14"), self.reference(f"python:3.15@{DIGEST}"))

    def assert_update_written(
        self, new_tag: str, contents: str, expected: str, *, image: str = "python", line: int = 1
    ) -> Mock:
        """Assert that the registry's new tag is written as expected, and logged as a new version at the line."""
        self.requests.side_effect = mock_docker_registry(docker_tag(new_tag, DIGEST))
        mock_file = self.updated_file(contents)
        mock_file.write_text.assert_called_once_with(expected)
        self.assert_new_version_logged(image, docker_hub_version(new_tag), Location(mock_file, line))
        self.assert_no_warnings_logged()
        return mock_file

    def test_pin_version_tag_inside_the_cooldown(self) -> None:
        """Test that an image tag pushed inside the cooldown is pinned to the digest it serves."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST, tag_last_pushed=FRESH_DATE))
        mock_file = self.updated_file(self.reference("python:3.14"))
        mock_file.write_text.assert_called_once_with(self.reference(f"python:3.14@{DIGEST}"))
        self.assert_pinned_logged("python", "3.14", DIGEST, Location(mock_file, 1))

    def test_pin_a_snapshot_with_no_newer_sibling(self) -> None:
        """Test that a dated snapshot the registry lists no newer one of keeps its tag and is pinned to its digest."""
        self.requests.side_effect = mock_docker_registry(docker_tag("bookworm-20260803", DIGEST))
        mock_file = self.updated_file(self.reference("debian:bookworm-20260803"))
        mock_file.write_text.assert_called_once_with(self.reference(f"debian:bookworm-20260803@{DIGEST}"))
        self.assert_pinned_logged("debian", "bookworm-20260803", DIGEST, Location(mock_file, 1))
        self.assert_no_warnings_logged()

    def test_floating_tag_serving_no_concrete_version(self) -> None:
        """Test that a floating tag without a concrete version is left alone and reported unless its digest drifted."""
        self.requests.side_effect = registry_serving_one_digest("dev", "prod")
        reason = FloatingPin.NO_VERSION_TAG
        for case, image in {"no digest": "acme/api:dev", "the digest it serves": f"acme/api:dev@{DIGEST}"}.items():
            with self.subTest(case):
                mock_file = self.updated_file(self.reference(image))
                mock_file.write_text.assert_not_called()
                self.assert_unpinned_floating_tag_logged("acme/api", "dev", Location(mock_file, 1), reason)
                self.assert_no_warnings_logged()

    def test_pinned_floating_tag_the_registry_does_not_list(self) -> None:
        """Test that a floating tag the registry does not list keeps its digest, without a drift warning."""
        self.requests.side_effect = mock_docker_registry(docker_tag("prod", DIGEST2))
        mock_file = self.updated_file(self.reference(f"acme/api:dev@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_unpinned_floating_tag_logged("acme/api", "dev", Location(mock_file, 1), FloatingPin.NOT_LISTED)
        self.assert_no_warnings_logged()

    @kills.delete(_listing_page, "HTTPStatus.NOT_FOUND,", case="[Docker Hub] (tag='latest')")
    @kills.force_false(oci._walked_floating_tag, "names.absent", case="[another registry] (tag='latest')")
    @kills.force_false(
        _Rewriter._report_why_the_source_left_it,
        "latest.unserved is Unserved.REPOSITORY",
        case="[an anonymous registry] (tag='3.5.1')",
    )
    @kills.append(
        oci._resolved_tag, "if names.absent", " and current.version is not None", case="[Docker Hub] (tag='dev-2024')"
    )
    @kills.append(
        oci._resolved_tag,
        "if names.absent",
        " and current.version is None",
        case="[an anonymous registry] (tag='3.5.1')",
    )
    @kills.force_false(
        oci._refuses_the_repository,
        "response.status_code == HTTPStatus.NOT_FOUND",
        case="[an anonymous registry] (tag='3.5.1')",
    )
    def test_tag_whose_repository_the_registry_does_not_serve(self) -> None:
        """Test that a floating, versioned, or other tag of a repository not served is reported at DEBUG alone."""
        for case, tag in (
            ("Docker Hub", "latest"),
            ("another registry", "latest"),
            ("an anonymous registry", "3.5.1"),
            ("Docker Hub", "dev-2024"),
        ):
            image, challenge = _UNSERVED_REPOSITORIES[case]
            with self.subTest(case, tag=tag):
                self.requests.side_effect = mock_docker_registry(
                    repository=RepositoryState.UNSERVED, challenge=challenge
                )
                mock_file = self.updated_file(self.reference(f"{image}:{tag}"))
                mock_file.write_text.assert_not_called()
                self.assert_left_as_is_logged(image, tag, Location(mock_file, 1), Unserved.REPOSITORY)
                self.assert_no_warnings_logged()

    def test_pinned_floating_tag_that_drifted(self) -> None:
        """Test that a floating tag serving another digest than it is pinned to is warned about, not re-pinned."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7", digest=DIGEST2)
        mock_file = self.updated_file(self.reference(f"python:latest@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(mock_file, "python", "latest"))
        self.assert_no_new_version_logged()

    def test_pinned_floating_tag_serving_no_concrete_version_that_drifted(self) -> None:
        """Test that a pinned floating tag is warned about when it drifted to an image only floating tags serve."""
        self.requests.side_effect = registry_serving_one_digest("dev", "prod", digest=DIGEST2)
        mock_file = self.updated_file(self.reference(f"acme/api:dev@{DIGEST1}"))
        mock_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(mock_file, "acme/api", "dev"))
        self.assert_no_reference_left_as_is_logged()

    def test_pinned_floating_tag_re_pointed_without_a_push_date_is_held_back_with_the_reason(self) -> None:
        """Test that a floating tag whose listing entry lacks a push date is left as it is, the reason logged."""
        cases = {
            ("python", "latest"): [docker_tag("latest", DIGEST2, tag_last_pushed=None), docker_tag("3.14.7", DIGEST2)],
            ("acme/api", "dev"): [docker_tag("dev", DIGEST2, tag_last_pushed=None), docker_tag("prod", DIGEST2)],
        }
        for (image, tag), tags in cases.items():
            with self.subTest(image=image):
                self.requests.side_effect = mock_docker_registry(*tags)
                mock_file = self.updated_file(self.reference_adopting_drift(self.reference(f"{image}:{tag}@{DIGEST1}")))
                mock_file.write_text.assert_not_called()
                self.assert_no_warnings_logged()
                reason = "Docker Hub did not report a push date"
                self.assert_undated_drift_logged(self.drifted(mock_file, image, tag, 2), reason)

    def test_pinned_floating_tag_serving_no_concrete_version_drift_adopted_with_marker(self) -> None:
        """Test that a drifted floating tag adopts its new digest under `allow[hash-drift]`, and keeps its tag."""
        self.requests.side_effect = registry_serving_one_digest("dev", "prod", digest=DIGEST2)
        mock_file = self.updated_file(self.reference_adopting_drift(self.reference(f"acme/api:dev@{DIGEST1}")))
        mock_file.write_text.assert_called_once_with(
            self.reference_adopting_drift(self.reference(f"acme/api:dev@{DIGEST2}"))
        )
        self.assert_adopted_drift_logged(self.drifted(mock_file, "acme/api", "dev", 2))
        self.assert_no_warnings_logged()

    def test_pinned_floating_tag_serving_no_concrete_version_kept_floating_that_drifted(self) -> None:
        """Test that a drifted floating tag is warned about when a marker keeps it floating."""
        self.requests.side_effect = registry_serving_one_digest("dev", "prod", digest=DIGEST2)
        mock_file = self.updated_file(
            self.marker_line("allow[floating-pin]") + self.reference(f"acme/api:dev@{DIGEST1}")
        )
        mock_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(mock_file, "acme/api", "dev", 2))
        self.assert_no_reference_left_as_is_logged()

    def test_pinned_floating_tag_drift_adopted_with_marker(self) -> None:
        """Test that `allow[hash-drift]` re-pins a re-pointed floating tag to the version and digest it now serves."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7", digest=DIGEST2)
        mock_file = self.updated_file(self.reference_adopting_drift(self.reference(f"python:latest@{DIGEST1}")))
        mock_file.write_text.assert_called_once_with(
            self.reference_adopting_drift(self.reference(f"python:3.14.7@{DIGEST2}"))
        )
        self.assert_adopted_drift_logged(self.drifted(mock_file, "python", "latest", 2), among_others=True)
        self.assert_pinned_logged("python", "3.14.7", DIGEST2, Location(mock_file, 2), among_others=True)
        self.assert_no_warnings_logged()

    def test_marker_keeps_the_tag_floating(self) -> None:
        """Test that a marker allowing the floating pin leaves the tag as it is, naming what it resolves to."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7")
        mock_file = self.updated_file(self.marker_line("allow[floating-pin]") + self.reference("python:latest"))
        mock_file.write_text.assert_not_called()
        resolved = DependencyVersion(version="3.14.7", sha=DIGEST)
        self.assert_kept_floating_logged("python", "latest", resolved, Location(mock_file, 2))
        self.assert_no_warnings_logged()

    def test_reference_through_a_variable_is_left_alone_and_reported(self) -> None:
        """Test that a reference whose image name or tag holds a variable is reported and not looked up."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7")
        cases = {
            "a tag that is a variable": ("app", "${TAG}"),
            "a tag ending in $VAR": ("redis", "7.2-$VARIANT"),
            "an image name ending in ${VAR}": ("ghcr.io/org/app-${ENV}", "1.0"),
            "an image name ending in $VAR": ("registry/$APP", "1.0"),
        }
        for case, (image, tag) in cases.items():
            with self.subTest(case):
                mock_file = self.updated_file(self.reference(f"{image}:{tag}"))
                self.assert_left_alone_unqueried(mock_file, image, tag, 1, NotLookedUp.THROUGH_A_VARIABLE)

    def assert_left_alone_unqueried(
        self, mock_file: Mock, image: str, tag: str, line: int, reason: NotLookedUp
    ) -> None:
        """Assert that the run reported the reference at the line, and did not write, ask a registry, or report more."""
        mock_file.write_text.assert_not_called()
        self.requests.assert_not_called()
        self.assert_left_as_is_logged(image, tag, Location(mock_file, line), reason)
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    @kills.replace(
        _warn_about_redundant_update_directives,
        "(marker.scope_directive(Scope.UPDATE), *marker.narrowing_directives)",
        "(*marker.narrowing_directives,)",
        case="ignore[update]",
    )
    @kills.delete(latest_version, " and never_updated is None", case="ignore[update]")
    @kills.delete(redundancy, "consequence=Consequence.ARCHIVAL_NEVER_CHECKED,", case="ignore[archived]")
    @kills.delete(Source.reports_archival, "and self.why_not_looked_up(pinned) is None", case="ignore[archived]")
    @kills.delete(
        redundancy, "consequence=Consequence.VULNERABILITIES_NEVER_CHECKED,", case="set[vulnerability-level=none]"
    )
    @kills.delete(redundancy, "consequence=Consequence.NEVER_UPDATED,", case="set[cooldown=30]")
    def test_markers_on_a_reference_through_a_variable_are_redundant_because_of_it(self) -> None:
        """Test that an `ignore[archived]`, a vulnerability level, a cooldown, or an `ignore[update]` is redundant.

        None of them holds anything back: the reference is reported as left alone, as it is without a marker.
        """
        self.requests.side_effect = mock_docker_registry(docker_tag("3.15", DIGEST))
        cases = {
            "ignore[archived]": Consequence.ARCHIVAL_NEVER_CHECKED,
            "set[vulnerability-level=none]": Consequence.VULNERABILITIES_NEVER_CHECKED,
            "set[cooldown=30]": Consequence.NEVER_UPDATED,
            "ignore[update]": Consequence.NEVER_UPDATED,
        }
        image = "ghcr.io/owner/app"
        for directive, consequence in cases.items():
            with self.subTest(directive=directive):
                mock_file = self.updated_file(self.marker_line(directive) + self.reference(f"{image}:${{TAG}}"))
                mock_file.write_text.assert_not_called()
                self.requests.assert_not_called()
                reason = CauseAndConsequence(NotLookedUp.THROUGH_A_VARIABLE, consequence)
                self.assert_redundant_directive_logged(reason, image, Location(mock_file, 2), directive)
                self.assert_no_ignored_logged()
                self.assert_left_as_is_logged(image, "${TAG}", Location(mock_file, 2), NotLookedUp.THROUGH_A_VARIABLE)

    def test_reference_through_syntax_not_read_as_a_variable_is_left_alone(self) -> None:
        """Test that a tag ending in syntax Update-time does not read as a variable, `$(VARIANT)`, is not queried."""
        self.requests.side_effect = registry_serving_one_digest("latest", "3.14.7")
        mock_file = self.updated_file(self.reference("python:3.12-$(VARIANT)"))
        mock_file.write_text.assert_not_called()
        self.requests.assert_not_called()
        self.assert_path_logged(mock_file)

    def test_pin_unpinned_image_already_at_latest(self) -> None:
        """Test that an unpinned image already at the latest version is still pinned with its digest."""
        self.requests.side_effect = mock_docker_registry(docker_tag("3.14", DIGEST))
        mock_file = self.updated_file(self.reference("python:3.14"))
        mock_file.write_text.assert_called_once_with(self.reference(f"python:3.14@{DIGEST}"))
        self.assert_pinned_logged("python", "3.14", DIGEST, Location(mock_file, 1))
        self.assert_no_warnings_logged()


def manifest_url(repository: str, reference: str) -> str:
    """Return the URL ghcr.io serves the manifest at that the tag or digest names."""
    return f"https://ghcr.io/v2/{repository}/manifests/{reference}"


def config_descriptor(digest: str, media_type: str = "application/vnd.oci.image.config.v1+json") -> dict[str, JSON]:
    """Return what a manifest says about the config of its artefact, an image's config by default."""
    return {"mediaType": media_type, "digest": digest}


def blob_url(repository: str, digest: str) -> str:
    """Return the URL ghcr.io serves the blob of the digest at, such as an image's config."""
    return f"https://ghcr.io/v2/{repository}/blobs/{digest}"


def image_config(source: str) -> dict[str, JSON]:
    """Return the config of an image whose label names the source."""
    return {"config": {"Labels": {"org.opencontainers.image.source": source}}}


class Endpoint(Enum):
    """An endpoint of the registry a test can make unavailable, so the code under test meets that failure."""

    TAG_NAMES = auto()  # The OCI listing of tag names.
    TAG_DIGESTS = auto()  # Docker Hub's listing of every tag with its digest.
    PUSH_DATE = auto()  # Docker Hub's per-tag metadata, which carries the push date.


def registry_serving_one_digest(
    *names: str, digest: str = DIGEST, pushed: datetime | None = PAST_COOLDOWN_DATE
) -> RequestStub:
    """Return a registry whose tags of the names all serve the digest, pushed at the date given."""
    return mock_docker_registry(*(docker_tag(name, digest, tag_last_pushed=pushed) for name in names))


class RepositoryState(Enum):
    """A state of the image's repository that a test can have the registry report: active, archived, or not served."""

    ACTIVE = auto()  # Served, and active on Docker Hub.
    ARCHIVED = auto()  # Served, and archived on Docker Hub.
    UNSERVED = auto()  # Not served at all.


def mock_docker_registry(  # noqa: PLR0913 — what the registry serves
    *tags: dict[str, JSON],
    documents: Mapping[str, dict[str, JSON]] = frozendict(),
    names: list[str] | None = None,
    unavailable: Endpoint | None = None,
    repository: RepositoryState = RepositoryState.ACTIVE,
    challenge: bool = True,
    page_size: int | None = None,
) -> RequestStub:
    """Return a Session.get/.head side effect that mimics an OCI registry plus Docker Hub's proprietary API.

    The documents are what the URLs serve besides: the manifest of a tag or a digest, a config, a GitHub repository.
    """
    by_name = {cast("str", tag["name"]): tag for tag in tags}
    tag_names = list(by_name) if names is None else names

    def get(url: str, *_args: object, **_kwargs: object) -> Mock:
        if url.endswith("/v2/"):  # OCI auth challenge probe.
            return probe_response(url, challenge=challenge)
        if "/token" in url and "/v2/" not in url:  # Token endpoint discovered from the challenge.
            return mock_response({"token": "token"})  # nosec
        if "/tags/list" in url:
            names_ok = unavailable is not Endpoint.TAG_NAMES
            return _tags_list_response(url, tag_names, list_ok=names_ok, page_size=page_size)
        if "/manifests/" in url:
            return _manifest_response(url, by_name, documents)
        if url in documents:
            return mock_response(documents[url])
        return _docker_hub_response(url, tags, by_name, unavailable, repository)

    def unserved(url: str, *_args: object, **_kwargs: object) -> Mock:
        if url.endswith("/v2/") or url.startswith("https://auth.docker.io/"):  # Docker Hub still hands out a token.
            return get(url)
        if "/token" in url:
            return _forbidden(url)
        return _not_found(url) if "/tags?" in url or not challenge else _refusal(url)

    return unserved if repository is RepositoryState.UNSERVED else get


def probe_response(url: str, *, challenge: bool) -> Mock:
    """Answer the OCI `/v2/` auth probe: a `401` challenge pointing at the token endpoint, or `200` when anonymous."""
    if not challenge:  # Anonymous registry: no challenge, so the client proceeds without a token.
        return mock_response({}, ok=True, status_code=200)
    return unauthorized(url, headers={"WWW-Authenticate": _bearer(url)})


def unauthorized(url: str, headers: dict[str, str] | None) -> Mock:
    """Answer a request with a 401, as a registry does for a repository it does not serve or a probe it challenges."""
    return error_response(401, {}, url=url, headers=headers or {})


def _bearer(url: str) -> str:
    """Return the challenge of the registry the URL is on, pointing at the registry's token endpoint."""
    return f'Bearer realm="{token_endpoint(url)}",service="{_host(url)}"'


def token_endpoint(url: str) -> str:
    """Return the token endpoint of the registry the URL is on, which its challenge names as the realm."""
    host = _host(url)
    return "https://auth.docker.io/token" if host == oci._DOCKER_HUB_OCI_HOST else f"https://{host}/token"


def _host(url: str) -> str:
    """Return the host the URL is on."""
    return url.removeprefix("https://").split("/", maxsplit=1)[0]


def _tags_list_response(url: str, tag_names: list[str], *, list_ok: bool, page_size: int | None) -> Mock:
    """Answer `tags/list`: a 503 when `list_ok` is false, else the names — one `page_size` page (with a next link)."""
    if not list_ok:
        return service_unavailable(url)
    if page_size is None:
        return mock_response({"tags": tag_names}, ok=True, status_code=200, url=url)
    last = parse_qs(urlparse(url).query).get("last", [None])[0]  # The name the previous page ended on, if any.
    start = tag_names.index(last) + 1 if last and last in tag_names else 0
    page = tag_names[start : start + page_size]
    links = {"next": {"url": f"?last={page[-1]}", "rel": "next"}} if start + page_size < len(tag_names) else {}
    return mock_response({"tags": page}, ok=True, status_code=200, url=url, links=links)


def service_unavailable(url: str) -> Mock:
    """Answer a request with a 503, as a registry does that cannot serve the request for now."""
    return error_response(503, {}, url=url)


def _manifest_response(url: str, by_name: dict[str, dict[str, JSON]], documents: Mapping[str, dict[str, JSON]]) -> Mock:
    """Answer a manifest request: the document, the tag's digest in the header, or a 404 if both are unknown."""
    tag = by_name.get(url.rsplit("/manifests/", maxsplit=1)[-1], {} if url in documents else None)
    if tag is None:
        return _not_found(url)
    digest = cast("str", tag.get("digest", ""))
    return mock_response(documents.get(url, {}), headers={"Docker-Content-Digest": digest} if digest else {})


def _docker_hub_response(
    url: str,
    tags: tuple[dict[str, JSON], ...],
    by_name: dict[str, dict[str, JSON]],
    unavailable: Endpoint | None,
    repository: RepositoryState,
) -> Mock:
    """Answer a request to Docker Hub's proprietary API: the tag listing, a repository, or a tag's push date."""
    if "/tags?" in url:  # The tag listing: every tag with its digest.
        return _tag_digests_response(url, tags, ok=unavailable is not Endpoint.TAG_DIGESTS)
    if "/namespaces/" in url and "/tags" not in url:  # A request about the repository, rather than about its tags.
        return mock_response({"status_description": "archived" if repository is RepositoryState.ARCHIVED else "active"})
    # A tag's metadata, which carries its push date. Only a tag that resolved a digest gets this far.
    ok = unavailable is not Endpoint.PUSH_DATE
    return mock_response(by_name.get(url.rsplit("/tags/", maxsplit=1)[-1], {})) if ok else service_unavailable(url)


def _tag_digests_response(url: str, tags: tuple[dict[str, JSON], ...], *, ok: bool) -> Mock:
    """Answer Docker Hub's tag listing: the requested page of tags with their digests, or a 503 when unavailable.

    The page and its size are read from the URL, as Docker Hub reads them, and a page that leaves tags unlisted
    carries the `next` URL of the page after it.
    """
    if not ok:
        return service_unavailable(url)
    query = parse_qs(urlparse(url).query)
    page, page_size = int(query.get("page", ["1"])[0]), int(query["page_size"][0])
    start = (page - 1) * page_size
    listed = list(tags)[start : start + page_size]
    more = (
        f"{url.split('?', maxsplit=1)[0]}?page={page + 1}&page_size={page_size}"
        if start + page_size < len(tags)
        else None
    )
    return mock_response({"count": len(tags), "next": more, "results": listed})


def _forbidden(url: str) -> Mock:
    """Answer a request with a 403, as a registry's token endpoint does for a repository the registry does not serve."""
    return error_response(403, {}, url=url)


def _not_found(url: str) -> Mock:
    """Answer a request with a 404, as the registry does for an endpoint or a tag it does not serve."""
    return error_response(404, {}, url=url)


def _refusal(url: str) -> Mock:
    """Answer a request for a repository the registry does not serve, with the challenge the registry sends.

    Docker Hub says the token it handed out does not reach the repository, and ghcr.io adds nothing to its challenge.
    """
    challenge = _bearer(url)
    if _host(url) == oci._DOCKER_HUB_OCI_HOST:
        challenge += ',error="insufficient_scope"'
    return unauthorized(url, headers={"WWW-Authenticate": challenge})
