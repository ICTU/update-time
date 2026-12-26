"""Unit tests for the module reporting the project behind a GitHub repository."""

lazy from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.archival import Archival, ArchivedSubject
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.release import Release
from update_time.io.log import _REPOSITORY
from update_time.sources.github.project import _GitHubRepositoryJSON, _newest_release, archival
from update_time.sources.github.tags import TaggedVersion

from tests.http_mocks import error_response, mock_response, patch_get, patch_get_response, requested_urls
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import FRESH_DATE, PAST_COOLDOWN_DATE
from tests.update_time.io.log_messages import url_not_served
from tests.update_time.sources.github_answers import (
    github_commits_json,
    github_release_json,
    github_tag_json,
    patch_github,
    releases_url,
    repository_url,
)


class NewestReleaseTest(LoggingTestCase):
    """Unit tests for the newest release of a GitHub repo."""

    @patch_github(
        releases=[
            github_release_json("2.0", published_at=PAST_COOLDOWN_DATE),
            github_release_json("1.2b1", prerelease=True, published_at=FRESH_DATE),
            github_release_json("1.0"),  # A draft-like release with no publication date is ignored.
        ],
        tags=[],
    )
    def test_newest_across_releases(self):
        """Test that the most recently published release wins, whatever version it names.

        The 1.2b1 pre-release was published after 2.0, so the highest version is not the one measured.
        """
        self.assertEqual(_newest_release(GitHubRepository("owner", "active")), Release("1.2b1", FRESH_DATE))

    @patch_github(releases=[], tags=[])
    def test_no_releases(self):
        """Test that a repo with no releases has no newest release."""
        self.assertIsNone(_newest_release(GitHubRepository("owner", "no releases")))

    @patch_github()
    def test_fetch_failure(self):
        """Test that a repo whose releases can't be fetched is undated, and that its tags go unasked."""
        self.assertIsNone(_newest_release(GitHubRepository("owner", "unreachable")))
        self.assert_could_not_fetch_logged(releases_url("owner/unreachable"))

    def test_a_listing_that_fails_leaves_the_repository_undated(self):
        """Test that no release is returned when the releases or the tags can't be fetched, whatever the other lists."""
        cases = {
            "the tags fail": patch_github(releases=[github_release_json("1.0", published_at=PAST_COOLDOWN_DATE)]),
            "the releases fail": patch_github(
                tags=[github_tag_json("v2.0")], commit=github_commits_json(date=FRESH_DATE)
            ),
        }
        for case, github_api in cases.items():
            with self.subTest(case=case), github_api:
                self.assertIsNone(_newest_release(GitHubRepository("owner", "partly unreachable")))
                self.assert_could_not_fetch_logged()

    @patch_github(releases=[], tags=[github_tag_json("v1.0")], commit=github_commits_json(date=FRESH_DATE))
    def test_tag_without_release(self):
        """Test that a repo that tags without releasing takes its newest release from the tagged commit."""
        self.assertEqual(_newest_release(GitHubRepository("owner", "tags only")), Release("1.0", FRESH_DATE))

    @patch_github(
        releases=[github_release_json("1.0", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v2.0")],
        commit=github_commits_json(date=FRESH_DATE),
    )
    def test_tag_running_ahead_of_releases(self):
        """Test that a repo whose releases fell behind its tags takes its newest release from the newest tag."""
        self.assertEqual(_newest_release(GitHubRepository("owner", "mixed")), Release("2.0", FRESH_DATE))

    @kills.delete(
        TaggedVersion.version_string,
        " if self.has_valid_version else self.tag_name",
        raises="packaging.version.InvalidVersion: Invalid version: 'nightly'",
    )
    @patch_github(releases=[github_release_json("nightly", published_at=FRESH_DATE)], tags=[])
    def test_release_tagged_with_no_version(self):
        """Test that a repo whose newest release is tagged with no version is reported by that tag."""
        self.assertEqual(_newest_release(GitHubRepository("owner", "unversioned")), Release("nightly", FRESH_DATE))

    @patch_github(
        releases=[github_release_json("2.0", published_at=PAST_COOLDOWN_DATE)], tags=[github_tag_json("v1.0")]
    )
    def test_tag_behind_releases_needs_no_commit(self):
        """Test that a repo whose releases cover its newest version needs no commits fetch for the newest release."""
        self.assertEqual(_newest_release(GitHubRepository("owner", "released")), Release("2.0", PAST_COOLDOWN_DATE))
        self.assert_no_warnings_logged()


class ArchivalTest(LoggingTestCase):
    """Unit tests for the archival state GitHub declares for a repository."""

    @patch_get()
    def test_archived_flag(self, mock_get: Mock):
        """Test that a repository reads as archived exactly when GitHub's repository endpoint flags it archived.

        A repository whose endpoint answers with an error leaves the archival unknown.
        """
        archived = Archival(archived=True, subject=ArchivedSubject.REPOSITORY)
        active = Archival(subject=ArchivedSubject.REPOSITORY)
        cases: dict[str, tuple[Mock, Archival | None, bool]] = {  # The response, the archival read, whether it warns
            "archived": (mock_response({"archived": True}), archived, False),
            "active": (mock_response({"archived": False}), active, False),
            "unreachable": (mock_response(None, ok=False), None, True),
        }
        for repository, (response, expected, warns) in cases.items():
            with self.subTest(repository=repository):
                mock_get.return_value = response
                self.assertEqual(archival(GitHubRepository("owner", repository)), expected)
                if warns:
                    self.assert_could_not_fetch_logged()
                else:
                    self.assert_no_warnings_logged()
        self.assertEqual(requested_urls(mock_get), [repository_url(f"owner/{name}") for name in cases])

    @kills.uncache(archival)
    def test_a_repository_github_does_not_serve_is_logged_once_at_debug(self):
        """Test that a repository GitHub answers 404 for, such as a private one, leaves the archival unknown."""
        url = repository_url("owner/private")
        with patch_get(return_value=error_response(404, url=url)):
            self.assertEqual([archival(GitHubRepository("owner", "private")) for _ in range(2)], [None] * 2)
        self.assert_no_warnings_logged()
        log_method, fields = url_not_served(url, "HTTP 404 Not Found", _REPOSITORY)
        self.assert_logged(log_method, **fields)

    @kills.replace(archival, "body=_GitHubRepositoryJSON", "body=dict")
    @patch_get_response({"archived": "yes"}, url=repository_url("owner/repo"))
    def test_an_archived_flag_that_is_not_a_boolean_is_warned_about_and_leaves_the_archival_unknown(self):
        """Test that an endpoint answering with an archived flag that is not a boolean is warned about."""
        self.assertIsNone(archival(GitHubRepository("owner", "repo")))
        reason = 'the response holds a value of the wrong type at ["archived"]'
        self.assert_invalid_response_logged(repository_url("owner/repo"), reason)

    @kills.append(_GitHubRepositoryJSON, "(TypedDict", ", total=False", raises="KeyError: 'archived'")
    @patch_get_response({}, url=repository_url("owner/repo"))
    def test_a_missing_archived_flag_is_warned_about_and_leaves_the_archival_unknown(self):
        """Test that an endpoint answering without the archived flag is warned about, its archival unknown."""
        self.assertIsNone(archival(GitHubRepository("owner", "repo")))
        self.assert_invalid_response_logged(repository_url("owner/repo"), 'the response lacks a value at ["archived"]')
