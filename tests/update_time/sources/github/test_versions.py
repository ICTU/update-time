"""Unit tests for the module choosing the version of a GitHub Action or pre-commit hook."""

from logging import WARNING

import requests

from mutation_time.mutation import kills
from update_time.domain.bound import NO_BOUND, UpdateLevel, Verb, VersionBound, level_bound
from update_time.domain.cooldown import COOLDOWN, CooldownWalk
from update_time.domain.dependency import DependencyVersion, PinnedDependency, Unserved
from update_time.io.log import _UNDATED_COMMIT, Logger
from update_time.sources.github import versions
from update_time.sources.github.commits import committer_date
lazy from update_time.domain.version import VersionString

from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.domain_objects import bound, days_ago
from tests.update_time.fixtures import COMMIT_SHA, COMMIT_SHA1, COMMIT_SHA2, FRESH_DATE, PAST_COOLDOWN_DATE
from tests.update_time.io.log_messages import unknown_version_date
from tests.update_time.sources.github_answers import (
    GITHUB_RATE_LIMITED_REASON,
    github_commits_json,
    github_rate_limited,
    github_release_json,
    github_requests,
    github_tag_json,
    patch_github,
    repository_url,
)


class GetLatestVersionTest(LoggingTestCase):
    """Unit tests for getting the latest version for a GitHub repository."""

    @patch_github(releases=[github_release_json("1.0", body="changelog")], tags=[], commit=github_commits_json())
    def test_unchanged(self):
        """Test that a release matching the current version resolves to that version and its commit SHA."""
        self.assert_version(get_latest_version("owner/repository", "1.0"), "1.0", "changelog", COMMIT_SHA)

    def assert_version(self, latest: DependencyVersion, version: VersionString, changes: str, sha: str) -> None:
        """Assert that the resolved version has the given version, changelog, and commit SHA."""
        self.assertEqual(version, latest.version)
        self.assertEqual(changes, latest.changes)
        self.assertEqual(sha, latest.sha)  # The commit SHA is what the updater pins to.

    @patch_github(releases=[github_release_json("1.1", body="changelog")], tags=[], commit=github_commits_json())
    def test_newer(self):
        """Test that a newer release is resolved, with its changelog, its commit SHA, and the markup GitHub uses."""
        latest = get_latest_version("owner/repository", "1.0")
        self.assert_version(latest, "1.1", "changelog", COMMIT_SHA)
        self.assertTrue(latest.changes.markdown)

    @patch_github(
        releases=[github_release_json("1.1"), github_release_json("2.0")], tags=[], commit=github_commits_json()
    )
    def test_bound_narrows_candidates(self):
        """Test that a version bound drops out-of-bound releases so a bounded release wins over a higher one."""
        latest = get_latest_version("owner/bounded", "1.0", bound(Verb.ALLOW, "update<2"))
        self.assert_version(latest, "1.1", "", COMMIT_SHA)

    @patch_github(
        releases=[],
        tags=[
            github_tag_json("v4", COMMIT_SHA1),
            github_tag_json("v4.3.1", COMMIT_SHA1),
            github_tag_json("v4.0.2", COMMIT_SHA2),
            github_tag_json("v4.3.2"),
        ],
        commit=github_commits_json(date=PAST_COOLDOWN_DATE),
    )
    @kills.replace(
        versions.get_latest_version,
        "version_bound.keeps(version.version, anchor)",
        "version_bound.keeps(version.version, current_version)",
        "a level on `v4` anchors at `4`, so it moves the reference to an older release than `v4` points at",
    )
    def test_a_level_anchors_at_the_most_precise_version_on_the_commit_of_the_tag(self):
        """Test that the level `patch` on `v4` keeps the patch updates of the version `v4` points at."""
        self.assertEqual(get_latest_version("owner/major-tag", "v4", level_bound(UpdateLevel.PATCH)).version, "4.3.2")

    @patch_github(releases=[github_release_json("0.9")], tags=[])
    def test_older_release_kept(self):
        """Test that the current version is kept, without an error, when every release is older than it."""
        self.assert_version(get_latest_version("owner/older", "1.0"), "1.0", "", "")

    @patch_github()
    def test_no_error_when_github_cannot_be_reached(self):
        """Test that an unreachable repo logs only the fetch warnings, not a redundant 'no valid version' error."""
        self.assertEqual(get_latest_version("owner/unreachable", "1.0").version, "1.0")
        self.assertEqual(len(self.records(WARNING)), 2)  # One could-not-fetch warning per endpoint

    def test_a_repository_offering_no_valid_version_keeps_the_current_one(self):
        """Test which repositories leave the reference on its current version, saying they do not tag a release."""
        cases = {
            "no releases and no tags": ([], []),
            "only a draft release": ([github_release_json("1.1", draft=True)], []),
            "only a prerelease": ([github_release_json("1.1", prerelease=True)], []),
            "a release tagged invalid-1.1": ([github_release_json("invalid-1.1")], []),
            "only a prerelease tag": ([], [github_tag_json("v2.0.0-alpha.8")]),
        }
        for case, (releases, tags) in cases.items():
            with self.subTest(case=case), patch_github(releases=releases, tags=tags):
                latest = get_latest_version(f"owner/{case}", "1.0")
                self.assertEqual((latest.version, latest.unserved), ("1.0", Unserved.RELEASES))

    @patch_github(releases=[github_release_json("1.1")], tags=[])
    def test_no_commit_sha(self):
        """Test that the current version is kept when the commit SHA can't be fetched for the eligible release."""
        self.assert_version(get_latest_version("owner/no sha", "1.0"), "1.0", "", "")
        url = "https://github.com/owner/no sha/releases/tag/1.1"
        self.assert_error_logged(
            Logger.no_commit_sha, dependency="owner/no sha", version="1.1", reason="HTTP 404", url=url
        )

    @patch_github(
        releases=[
            github_release_json("2.0", published_at=FRESH_DATE),
            github_release_json("1.1", published_at=PAST_COOLDOWN_DATE),
        ],
        tags=[],
        commit=github_commits_json(),
    )
    def test_skip_releases_within_cooldown(self):
        """Test that a release published within the cooldown is skipped in favor of an older, eligible release."""
        latest = get_latest_version("owner/with cooldown", "1.0")
        self.assert_version(latest, "1.1", "", COMMIT_SHA)
        self.assertEqual(PAST_COOLDOWN_DATE, latest.publication.value)

    @patch_github(
        releases=[github_release_json("1.1", published_at=days_ago(10))], tags=[], commit=github_commits_json()
    )
    def test_cooldown_decides_eligibility(self):
        """Test that a version is held back or adopted according to the cooldown the getter is passed."""
        for cooldown_days, expected in ((30, "1.0"), (5, "1.1")):
            with self.subTest(cooldown_days=cooldown_days):
                latest = get_latest_version("owner/cooldown", "1.0", cooldown_days=cooldown_days)
                self.assertEqual(latest.version, expected)

    @patch_github(releases=[], tags=[github_tag_json("v1.1")], commit=github_commits_json(date=PAST_COOLDOWN_DATE))
    def test_tag_without_release(self):
        """Test that a version that is tagged but not released is resolved, with its SHA from the tags list."""
        latest = get_latest_version("owner/tags only", "1.0")
        self.assert_version(latest, "1.1", "", COMMIT_SHA)
        self.assertEqual(latest.publication.value, PAST_COOLDOWN_DATE)  # The tagged commit's committer date

    @patch_github(
        releases=[github_release_json("v1.1", body="changelog", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v1.1", sha=COMMIT_SHA)],
    )
    def test_tag_with_release(self):
        """Test that a tag with a release keeps the release's metadata, and its SHA from the tags list."""
        latest = get_latest_version("owner/tag with release", "1.0")
        self.assert_version(latest, "1.1", "changelog", COMMIT_SHA)
        self.assertEqual(latest.publication.value, PAST_COOLDOWN_DATE)

    @patch_github(
        releases=[github_release_json("v1.0", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v2.0", sha=COMMIT_SHA2), github_tag_json("v1.0", sha=COMMIT_SHA1)],
        commit=github_commits_json(date=PAST_COOLDOWN_DATE),
    )
    def test_tags_running_ahead_of_releases(self):
        """Test that a repo whose releases (v1.0) fell behind its tags (v2.0) is updated to the newest tag."""
        self.assert_version(get_latest_version("owner/mixed", "1.0"), "2.0", "", COMMIT_SHA2)

    @patch_github(
        releases=[github_release_json("v0.9", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v1.1", sha=COMMIT_SHA2), github_tag_json("v0.9", sha=COMMIT_SHA1)],
        commit=github_commits_json(date=FRESH_DATE),
    )
    def test_skip_tags_within_cooldown(self):
        """Test that a tag whose commit falls within the cooldown is skipped, beside a release of another commit."""
        self.assert_version(get_latest_version("owner/fresh tag", "1.0"), "1.0", "", "")

    @patch_github(
        releases=[github_release_json("v8.3.0", published_at=FRESH_DATE), github_release_json("v8", draft=True)],
        tags=[github_tag_json("v8.3.0"), github_tag_json("v8"), github_tag_json("v8.3")],
        commit=github_commits_json(date=PAST_COOLDOWN_DATE),
    )
    def test_skip_tag_on_the_commit_of_a_release_within_cooldown(self):
        """Test that a tag without a release is skipped while a release of the same commit falls within the cooldown.

        A draft release of that commit, listed after the published one, does not date the tag.
        """
        self.assert_version(get_latest_version("owner/tag beside fresh release", "8.2.2"), "8.2.2", "", "")

    @patch_github(
        releases=[github_release_json("v2", published_at=PAST_COOLDOWN_DATE, created_at=FRESH_DATE.isoformat())],
        tags=[github_tag_json("v2.14.0"), github_tag_json("v2")],
        commit=github_commits_json(date=FRESH_DATE),
    )
    def test_skip_versions_on_the_commit_a_release_tag_was_moved_onto(self):
        """Test that a release published before its commit, and a tag beside it, wait for that commit's cooldown."""
        self.assert_version(get_latest_version("owner/moved release", "1.0"), "1.0", "", "")

    def test_tag_takes_the_earliest_publication_date_of_the_releases_of_its_commit(self):
        """Test that a tag without a release takes the earliest date of its commit's releases, in any tag order."""
        releases = [
            github_release_json("v8.3", published_at=PAST_COOLDOWN_DATE),
            github_release_json("v8", published_at=FRESH_DATE),
        ]
        cases = {
            "the fresh release listed last": ["v8.3", "v8", "v8.3.0"],
            "the fresh release listed first": ["v8", "v8.3", "v8.3.0"],
        }
        for case, tag_names in cases.items():
            tags = [github_tag_json(tag_name) for tag_name in tag_names]
            with self.subTest(case=case), patch_github(releases=releases, tags=tags):
                latest = get_latest_version(f"owner/{case}", "8.2.2")
                self.assert_version(latest, "8.3.0", "", COMMIT_SHA)
                self.assertEqual(latest.publication.value, PAST_COOLDOWN_DATE)

    @kills.uncache(
        versions.get_latest_version, "a tag whose commit cannot be dated is reported again for every reference to it"
    )
    @patch_github(releases=[], tags=[github_tag_json("v1.1")])
    def test_skip_tag_whose_commit_cannot_be_fetched(self):
        """Test that a tag whose commit can't be fetched is skipped, its skip logged once, however often asked."""
        get_latest_version("owner/no date", "1.0")
        self.assert_tag_skipped("owner/no date", "HTTP 404")

    def assert_tag_skipped(self, dependency: str, reason: str) -> None:
        """Assert that the dependency's v1.1 tag was skipped for the reason, leaving it on version 1.0."""
        self.assert_version(get_latest_version(dependency, "1.0"), "1.0", "", "")
        log_method, fields = unknown_version_date(
            _UNDATED_COMMIT, dependency=dependency, candidate="v1.1", current="1.0", reason=reason
        )
        self.assert_error_logged(log_method, **fields)

    @patch_github(releases=[], tags=[github_tag_json("v1.1")], commit=github_commits_json())
    def test_skip_tag_whose_commit_has_no_date(self):
        """Test that a tag is skipped, and the skip logged with the reason, when its commit has no committer date."""
        self.assert_tag_skipped("owner/no date", "the commit has no committer date")

    @kills.delete(
        committer_date,
        "not committer or ",
        "a commit whose committer GitHub reports as null ends the run with a traceback",
        raises="AttributeError: 'NoneType' object has no attribute 'get'",
    )
    @patch_github(
        releases=[],
        tags=[github_tag_json("v1.1")],
        commit=github_commits_json() | {"commit": {"committer": None}},
    )
    def test_skip_tag_whose_commit_has_no_committer(self):
        """Test that a tag is skipped, and the skip logged with the reason, when GitHub reports a null committer."""
        self.assert_tag_skipped("owner/no date", "the commit has no committer date")

    @kills.replace(
        versions.get_latest_version,
        "lambda version: version.version == current,",
        "lambda version: False,",
        "a rate-limited commit leaves the reference unpinned, holding back its own version as well",
    )
    @kills.force_true(
        CooldownWalk.past,
        "publication.value is not None",
        "a rate-limited commit is remembered as held back without a date, which the held-back line cannot render",
    )
    @patch_github(
        releases=[],
        tags=[
            github_tag_json("v1.2", sha=COMMIT_SHA2),
            github_tag_json("v1.1", sha=COMMIT_SHA1),
            github_tag_json("v1.0", sha=COMMIT_SHA),
        ],
        commit=github_rate_limited(),
    )
    def test_rate_limited_commit_holds_back_the_tags_in_between(self):
        """Test that a tag whose commit is rate limited holds back the tags in between, but not the current one.

        The rate-limited tag itself is not reported as held back by the cooldown.
        """
        dependency = "owner/rate-limited"
        latest = get_latest_version(dependency, "1.0")
        self.assert_version(latest, "1.0", "", COMMIT_SHA)
        self.assertIsNone(latest.fresh_release)
        self.assertEqual(github_requests("commits"), [f"{repository_url(dependency)}/commits/{COMMIT_SHA2}"])
        reason = GITHUB_RATE_LIMITED_REASON
        log_method, fields = unknown_version_date(
            _UNDATED_COMMIT, dependency=dependency, candidate="v1.2", current="1.0", reason=reason
        )
        self.assert_error_logged(log_method, **fields)

    @patch_github(releases=[], tags=[github_tag_json("v1.1")], commit=requests.exceptions.Timeout())
    def test_skip_tag_when_the_commit_request_fails(self):
        """Test that a commits request that fails at the transport level is logged as the reason for the skip."""
        self.assert_tag_skipped("owner/timeout", "the request failed")

    @patch_github(
        releases=[github_release_json("v4.3", body="changelog", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v4.3"), github_tag_json("v4.3.0")],
        commit=github_commits_json(date=PAST_COOLDOWN_DATE),
    )
    def test_most_precise_tag_wins_with_the_release_notes_of_the_same_version(self):
        """Test that of two tags naming the same version, the more precise wins, with the other's release notes."""
        self.assert_version(get_latest_version("owner/precise tag", "4.3"), "4.3.0", "changelog", COMMIT_SHA)


def get_latest_version(
    action: str, current_version: str, version_bound: VersionBound = NO_BOUND, cooldown_days: int = COOLDOWN.default
) -> DependencyVersion:
    """Return what the source resolves for the action and version, as a test writes them."""
    return versions.get_latest_version(PinnedDependency(action, current_version), version_bound, cooldown_days)
