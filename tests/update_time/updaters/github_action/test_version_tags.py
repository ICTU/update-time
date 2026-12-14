"""Unit tests for the GitHub Actions updater pinning version tags."""

from http import HTTPStatus
lazy from unittest.mock import Mock

from update_time.domain.reference import DriftKind
from update_time.primitives.location import Location

from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, COMMIT_SHA3, FRESH_DATE, PAST_COOLDOWN_DATE
from tests.update_time.sources.github_answers import (
    GITHUB_RATE_LIMITED_REASON,
    commits_url,
    github_commits_json,
    github_rate_limited,
    github_release_json,
    github_requests,
    github_tag_json,
    patch_github,
    patch_github_untagged,
)

from .github_action_test_cases import (
    ALLOW_FLOATING_PIN,
    ALLOW_HASH_DRIFT,
    drifted_pin,
    patch_github_with_moved_branch,
    patch_the_scan,
    scanned_workflow,
)


@patch_the_scan
class VersionTagTest(LoggingTestCase):
    """Unit tests for pinning a version tag, and for reporting or adopting a moved tag, within the cooldown or not."""

    def test_allow_hash_drift_marker_adopts_moved_ref(self, mock_glob: Mock):
        """Test that an `allow[hash-drift]` marker re-pins a moved branch or tag to its new commit, fetched once."""
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        commit = github_commits_json(COMMIT_SHA2, date=PAST_COOLDOWN_DATE)
        cases = {
            "main": ([], DriftKind.BRANCH),
            "stable-2024": ([github_tag_json("stable-2024", COMMIT_SHA2)], DriftKind.TAG),
        }
        for ref, (tags, kind) in cases.items():
            with self.subTest(ref), patch_github(releases=[], tags=tags, commit=commit):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # {ref}{marker}\n")
                workflow_yml.write_text.assert_called_once_with(
                    f"uses: actions/checkout@{COMMIT_SHA2} # {ref}{marker}\n"
                )
                self.assertEqual(len(github_requests("commits")), 1)
                self.assert_adopted_drift_logged(drifted_pin(workflow_yml, version=ref, kind=kind), ALLOW_HASH_DRIFT)
                self.assert_no_warnings_logged()

    @patch_github(releases=[], tags=None, commit=github_commits_json(COMMIT_SHA2, date=PAST_COOLDOWN_DATE))
    def test_allow_hash_drift_marker_adopts_moved_ref_as_ref_drift_when_tags_cannot_be_listed(self, mock_glob: Mock):
        """Test that a moved ref opted into hash drift, its tags unlisted, is reported as adopted ref drift."""
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # stable-2024{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # stable-2024{marker}\n")
        drifted = drifted_pin(workflow_yml, version="stable-2024", kind=DriftKind.REF)
        self.assert_adopted_drift_logged(drifted, ALLOW_HASH_DRIFT)

    def test_a_version_tag_is_pinned_to_its_commit_as_itself(self, mock_glob: Mock):
        """Test that `@v1.0` is pinned to its commit as `v1.0`, inside the cooldown, unlisted, or undated."""
        cases = {
            "inside the cooldown": (
                [github_release_json("v1.0", published_at=FRESH_DATE)],
                [github_tag_json("v1.0", COMMIT_SHA2)],
                None,
            ),
            "a released version whose tag the listing misses, beside a newer release": (
                [
                    github_release_json("v2.0", published_at=FRESH_DATE),
                    github_release_json("v1.0", published_at=PAST_COOLDOWN_DATE),
                ],
                [],
                github_commits_json(COMMIT_SHA2),
            ),
            "a tag without a release whose commit cannot be dated": (
                [],
                [github_tag_json("v1.0", COMMIT_SHA2)],
                github_rate_limited(),
            ),
        }
        for case, (releases, tags, commit) in cases.items():
            with self.subTest(case), patch_github(releases=releases, tags=tags, commit=commit):
                workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@v1.0\n")
                workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # v1.0\n")
                self.assert_pinned_logged("actions/checkout", "1.0", COMMIT_SHA2, Location(workflow_yml, 1))

    @patch_github(
        releases=[],
        tags=[github_tag_json("v1.1", COMMIT_SHA2), github_tag_json("v1.0", COMMIT_SHA1)],
        commit=github_commits_json(COMMIT_SHA2, date=FRESH_DATE),
    )
    def test_version_tag_the_reference_keeps_is_pinned_without_dating_its_commit(self, mock_glob: Mock):
        """Test that a tag without a release, kept since the newer one is fresh, is pinned without dating its commit."""
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@v1.0\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA1} # v1.0\n")
        self.assertEqual(github_requests("commits"), [commits_url("actions/checkout", COMMIT_SHA2)])

    def test_a_moving_version_tag_is_pinned_as_the_most_precise_version_tag_at_its_commit(self, mock_glob: Mock):
        """Test that `@v4` is pinned to the commit `v4` points at, named by the most precise version tag there."""
        commit = github_commits_json(COMMIT_SHA2, date=FRESH_DATE)
        cases = {
            "v4.3.0": (
                [
                    github_release_json("v4.3.0", published_at=FRESH_DATE),
                    github_release_json("v4.0.0", published_at=PAST_COOLDOWN_DATE),
                ],
                [github_tag_json("v4.3.0", COMMIT_SHA2)],
            ),
            "v4": ([github_release_json("v4.0.0", published_at=PAST_COOLDOWN_DATE)], []),
        }
        for tag, (releases, other_tags) in cases.items():
            tags = [github_tag_json("v4.0.0", COMMIT_SHA1), github_tag_json("v4", COMMIT_SHA2), *other_tags]
            with self.subTest(tag), patch_github(releases=releases, tags=tags, commit=commit):
                workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@v4\n")
                workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # {tag}\n")
                self.assert_pinned_logged(
                    "actions/checkout", tag.removeprefix("v"), COMMIT_SHA2, Location(workflow_yml, 1)
                )

    def test_pin_comment_names_the_tag_as_the_repository_spells_it(self, mock_glob: Mock):
        """Test that the pin's comment names the tag as the repository spells it, whatever the reference's spelling."""
        cases = {"owner/bare-tags": ("v1.0", "1.1"), "owner/v-tags": ("1.0", "v4.1.1")}
        for dependency, (current, tag) in cases.items():
            releases, tags = (
                [github_release_json(tag, published_at=PAST_COOLDOWN_DATE)],
                [github_tag_json(tag, COMMIT_SHA2)],
            )
            with self.subTest(dependency), patch_github(releases=releases, tags=tags):
                workflow_yml = scanned_workflow(mock_glob, f"uses: {dependency}@{current}\n")
                workflow_yml.write_text.assert_called_once_with(f"uses: {dependency}@{COMMIT_SHA2} # {tag}\n")

    @patch_github(
        releases=[github_release_json("v1.0", published_at=FRESH_DATE)], tags=[github_tag_json("v1.0", COMMIT_SHA2)]
    )
    def test_moved_tag_inside_the_cooldown_is_warned_about(self, mock_glob: Mock):
        """Test that a tag moved inside the cooldown is warned about when the reference does not opt into hash drift."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # v1.0\n")
        workflow_yml.write_text.assert_not_called()
        self.assert_drift_logged(drifted_pin(workflow_yml, version="1.0", kind=DriftKind.TAG))

    def test_moved_tag_inside_the_cooldown_is_held_back_silently(self, mock_glob: Mock):
        """Test that a tag opted into hash drift is left as it is, unreported, while the commit it moved to is fresh."""
        cases = {"owner/released": [github_release_json("v1.0", published_at=PAST_COOLDOWN_DATE)], "owner/tagged": []}
        tags, commit = [github_tag_json("v1.0", COMMIT_SHA2)], github_commits_json(COMMIT_SHA2, date=FRESH_DATE)
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        for dependency, releases in cases.items():
            with self.subTest(dependency), patch_github(releases=releases, tags=tags, commit=commit):
                workflow_yml = scanned_workflow(mock_glob, f"uses: {dependency}@{COMMIT_SHA1} # v1.0{marker}\n")
                workflow_yml.write_text.assert_not_called()
                self.assertEqual(github_requests("commits"), [commits_url(dependency, COMMIT_SHA2)])
                self.assert_no_warnings_logged()
                self.assert_no_info_logged()

    @patch_github(
        releases=[github_release_json("v1.0", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v1.0", COMMIT_SHA2)],
        commit=github_rate_limited(),
    )
    def test_moved_tag_whose_commit_cannot_be_dated_is_held_back_with_the_reason(self, mock_glob: Mock):
        """Test that a tag opted into hash drift is left as it is when its new commit cannot be dated, naming why."""
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # v1.0{marker}\n")
        workflow_yml.write_text.assert_not_called()
        drifted = drifted_pin(workflow_yml, version="1.0", kind=DriftKind.TAG)
        self.assert_undated_drift_logged(drifted, GITHUB_RATE_LIMITED_REASON)
        self.assert_could_not_fetch_logged(status=HTTPStatus.FORBIDDEN)

    @patch_github(
        releases=[github_release_json("v1.0", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v1.0", COMMIT_SHA2)],
        commit=github_rate_limited(),
    )
    def test_moved_tag_under_a_zero_day_cooldown_is_adopted_without_dating_its_commit(self, mock_glob: Mock):
        """Test that a tag opted into hash drift with a zero-day cooldown is re-pinned, its new commit left undated."""
        marker = "  # update-time: allow[hash-drift] set[cooldown=0]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # v1.0{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # v1.0{marker}\n")
        self.assertEqual(github_requests("commits"), [])
        self.assert_adopted_drift_logged(drifted_pin(workflow_yml, version="1.0", kind=DriftKind.TAG), ALLOW_HASH_DRIFT)

    @patch_github_with_moved_branch([github_tag_json("v4.4.0", COMMIT_SHA3)])
    def test_moved_branch_at_a_version_tag_is_pinned_as_that_version(self, mock_glob: Mock):
        """Test that a branch opted into drift adopts its newest commit older than the cooldown as the version there."""
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA3} # v4.4.0{marker}\n")
        drifted, location = drifted_pin(workflow_yml, new_sha=COMMIT_SHA3), Location(workflow_yml, 1)
        self.assert_adopted_drift_logged(drifted, ALLOW_HASH_DRIFT, among_others=True)
        self.assert_pinned_logged("actions/checkout", "4.4.0", COMMIT_SHA3, location, among_others=True)
        self.assert_no_warnings_logged()

    @patch_github_with_moved_branch([github_tag_json("v4.4.0", COMMIT_SHA3)])
    def test_moved_branch_kept_floating_is_re_pinned_as_the_branch(self, mock_glob: Mock):
        """Test that a branch kept floating is re-pinned to its newest commit older than the cooldown as the branch."""
        marker = "  # update-time: allow[hash-drift] allow[floating-pin]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA3} # main{marker}\n")
        self.assert_adopted_drift_logged(drifted_pin(workflow_yml, new_sha=COMMIT_SHA3), ALLOW_HASH_DRIFT)
        self.assert_no_warnings_logged()

    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_moved_branch_kept_floating_warned_not_repinned(self, mock_glob: Mock):
        """Test that a branch kept floating, though not opted into hash drift, is warned about when it moved."""
        marker = f"  # update-time: {ALLOW_FLOATING_PIN}"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
        workflow_yml.write_text.assert_not_called()
        self.assert_drift_logged(drifted_pin(workflow_yml))
