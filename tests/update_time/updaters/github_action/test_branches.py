"""Unit tests for the GitHub Actions updater pinning branches, and tags other than version tags."""

from datetime import timedelta
from http import HTTPStatus
from logging import WARNING
lazy from contextlib import ContextDecorator
lazy from unittest.mock import Mock

import requests
from mutation_time.mutation import kills

from update_time.domain.dependency import DependencyVersion
from update_time.domain.reference import DriftKind, RefKind
from update_time.io.log import (
    Logger,
    _branch_drift_inquiry,
    _LogMessage,  # simplint: ignore[private-import-path] # annotates with it
)
from update_time.primitives.location import Location
from update_time.references.git_ref import PinUpdater
from update_time.sources.github import refs
from update_time.sources.github.commits import get_commit
from update_time.sources.github.refs import _looked_up_tag, _newest_on_the_line, is_tag, newest_commit_past_cooldown

from tests.http_mocks import unparsable_response
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.domain_objects import reference
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, COMMIT_SHA3, FRESH_DATE, PAST_COOLDOWN_DATE, STALE_DATE
from tests.update_time.io.log_messages import commit_not_fetched, message_of
from tests.update_time.sources.github_answers import (
    GITHUB_RATE_LIMITED_REASON,
    github_commit_listing_queries,
    github_commits_json,
    github_fresh_line,
    github_rate_limited,
    github_refs_whose_commits_were_listed,
    github_release_json,
    github_requests,
    github_tag_json,
    github_unknown_ref,
    patch_github,
    patch_github_untagged,
    repository_url,
)

from .github_action_test_cases import (
    ALLOW_FLOATING_PIN,
    ALLOW_HASH_DRIFT,
    FULL_PAGE_OF_TAGS,
    drifted_pin,
    patch_github_with_moved_branch,
    patch_the_scan,
    scanned_workflow,
)


def _patch_github_with_a_fresh_release() -> ContextDecorator:
    """Patch GitHub to serve release 1.1 inside the cooldown, beside release 1.0 past it, both at the same commit."""
    return patch_github(
        releases=[
            github_release_json("v1.1", published_at=FRESH_DATE),
            github_release_json("v1.0", published_at=PAST_COOLDOWN_DATE),
        ],
        tags=[],
        commit=github_commits_json(COMMIT_SHA2),
    )


@patch_the_scan
class BranchTest(LoggingTestCase):
    """Unit tests for pinning a branch, or a tag other than a version tag, and for reporting or adopting its drift."""

    def test_pin_branch_reference(self, mock_glob: Mock):
        """Test that a branch is pinned to its commit, named by the most precise version tag there, else the branch."""
        cases = {
            "the version tags pointing elsewhere": (
                [github_release_json("v1.0", published_at=FRESH_DATE)],
                [github_tag_json("v1.0", COMMIT_SHA1)],
                github_commits_json(COMMIT_SHA2),
                "main",
            ),
            "version tags at the branch's commit": (
                [github_release_json("v4.3.0", published_at=PAST_COOLDOWN_DATE)],
                [
                    github_tag_json("v4.4.0", COMMIT_SHA1),
                    github_tag_json("v4.3", COMMIT_SHA2),
                    github_tag_json("v4.3.0", COMMIT_SHA2),
                    github_tag_json("v4", COMMIT_SHA2),
                ],
                github_commits_json(COMMIT_SHA2),
                "v4.3.0",
            ),
            "the commit and its version tag inside the cooldown": (
                [github_release_json("v4.3.0", published_at=FRESH_DATE)],
                [github_tag_json("v4.3.0", COMMIT_SHA2)],
                github_commits_json(COMMIT_SHA2, date=FRESH_DATE),
                "v4.3.0",
            ),
        }
        for case, (releases, tags, commit, name) in cases.items():
            with self.subTest(case), patch_github(releases=releases, tags=tags, commit=commit):
                workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@main\n")
                workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # {name}\n")
                version = name.removeprefix("v")
                self.assert_pinned_logged("actions/checkout", version, COMMIT_SHA2, Location(workflow_yml, 1))
                self.assert_no_warnings_logged()

    def test_pin_branch_reference_as_the_branch_when_a_pre_release_tags_its_commit(self, mock_glob: Mock):
        """Test that a branch reference is pinned as the branch when only a pre-release tags the branch's commit."""
        cases = {
            "owner/pre-release-version": ([], [github_tag_json("v5.0.0-rc.1", COMMIT_SHA2)]),
            "owner/pre-release-flagged": (
                [github_release_json("v5.0.0", prerelease=True, published_at=PAST_COOLDOWN_DATE)],
                [github_tag_json("v5.0.0", COMMIT_SHA2)],
            ),
        }
        commit = github_commits_json(COMMIT_SHA2)
        for dependency, (releases, tags) in cases.items():
            with self.subTest(dependency), patch_github(releases=releases, tags=tags, commit=commit):
                workflow_yml = scanned_workflow(mock_glob, f"uses: {dependency}@main\n")
                workflow_yml.write_text.assert_called_once_with(f"uses: {dependency}@{COMMIT_SHA2} # main\n")

    @_patch_github_with_a_fresh_release()
    def test_version_inside_the_cooldown_is_logged_as_held_back(self, mock_glob: Mock):
        """Test that the newest version inside the cooldown is logged as held back, while the reference is pinned."""
        workflow_yml = scanned_workflow(mock_glob, "uses: action/action@v1.0\n")
        location = Location(workflow_yml, 1)
        workflow_yml.write_text.assert_called_once_with(f"uses: action/action@{COMMIT_SHA2} # v1.0\n")
        self.assert_pinned_logged("action/action", "1.0", COMMIT_SHA2, location)
        self.assert_held_back_by_cooldown_logged("action/action", "1.1", location)

    @kills.delete(PinUpdater._report_unfetched_commit, "reference.current_sha and ")
    @kills.delete(get_commit, "_NO_COMMIT_BY_THAT_NAME,")
    @patch_github_untagged(github_unknown_ref("pinned"))
    def test_branch_whose_commit_cannot_be_fetched_is_left_alone_and_reported_as_an_error(self, mock_glob: Mock):
        """Test that a branch GitHub does not know is left as it is, the reason logged as an error and not warned."""
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@pinned\n")
        workflow_yml.write_text.assert_not_called()
        reason = "HTTP 422 Unprocessable Content, No commit found for SHA: pinned"
        self.assert_unpinned_ref_logged("actions/checkout", "pinned", Location(workflow_yml, 1), reason)
        self.assert_no_warnings_logged()

    @patch_github_untagged(github_commits_json(COMMIT_SHA2, date=FRESH_DATE + timedelta(days=1)))
    def test_branch_under_a_zero_day_cooldown_moves_to_its_head_whatever_its_date(self, mock_glob: Mock):
        """Test that a branch under a zero-day cooldown lists its head alone, and moves to it however it is dated."""
        marker = "  # update-time: allow[hash-drift] set[cooldown=0]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # main{marker}\n")
        self.assertEqual(github_commit_listing_queries(), [{"sha": ["main"], "per_page": ["1"]}])

    @kills.replace(newest_commit_past_cooldown, "page.failure()", "LookedUp(None)", case="page that is not JSON")
    @kills.delete(newest_commit_past_cooldown, ", _BEYOND_THE_COMMITS_EXAMINED", case="line beyond the pages examined")
    def test_pinned_branch_whose_commits_cannot_be_listed_is_left_alone_and_reported_as_an_error(self, mock_glob: Mock):
        """Test that a pinned branch whose commits cannot be listed is left as it is, the reason logged as an error."""
        commit = github_commits_json(COMMIT_SHA2, date=FRESH_DATE)
        past = github_commits_json(COMMIT_SHA3, date=PAST_COOLDOWN_DATE, parents=[COMMIT_SHA1])
        beyond = "the branch's newest commit older than the cooldown is not among the 500 newest commits examined"
        not_json = message_of(Logger.invalid_response)
        # Each case names the listing, the reason the branch stays put, the number of pages the run requests, and
        # the warnings the listing gives.
        cases: dict[str, tuple[list | Mock, str, int, list[_LogMessage]]] = {
            "page that is not JSON": (unparsable_response(ok=True), "the response is not valid JSON", 1, [not_json]),
            "line beyond the pages examined": ([*github_fresh_line(500, COMMIT_SHA3), past], beyond, 5, []),
        }
        for case, (listed_commits, reason, pages, warnings) in cases.items():
            with self.subTest(case), patch_github_untagged(commit, listed_commits=listed_commits):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main\n")
                workflow_yml.write_text.assert_not_called()
                self.assert_unpinned_ref_logged("actions/checkout", "main", Location(workflow_yml, 1), reason)
                self.assertEqual([record.args[0] for record in self.records(WARNING)], warnings)
                self.assertEqual(len(github_commit_listing_queries()), pages)

    def test_ref_whose_commit_cannot_be_fetched_is_reported_by_its_kind(self, mock_glob: Mock):
        """Test that a ref whose commit GitHub refuses is reported as a tag, a short commit SHA, or else as a ref."""
        tag = github_tag_json("stable-2024", COMMIT_SHA2)
        # Each case names the ref, and the releases and tags GitHub serves, where None refuses them as well:
        cases: dict[RefKind, tuple[str, list | None, list | None]] = {
            RefKind.REF: ("stable-2024", None, None),
            RefKind.TAG: ("stable-2024", [], [tag]),
            RefKind.SHORT_COMMIT_SHA: ("3e8a870", [], []),
        }
        for kind, (ref, releases, tags) in cases.items():
            with self.subTest(kind), patch_github(releases=releases, tags=tags, commit=github_rate_limited()):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{ref}\n")
                workflow_yml.write_text.assert_not_called()
                location, reason = Location(workflow_yml, 1), GITHUB_RATE_LIMITED_REASON
                self.assert_unpinned_ref_logged("actions/checkout", ref, location, reason, ref=kind)

    @kills.force_true(_looked_up_tag, "False", case="a full page of tags")
    @kills.force_false(is_tag, "lists_every_tag(tags)", case="no tags")
    def test_pinned_branch_still_at_its_commit_is_left_alone(self, mock_glob: Mock):
        """Test that a branch still at its pinned commit is left alone, looked up as a tag only past a full page."""
        lookup = f"{repository_url('actions/checkout')}/git/ref/tags/main"
        for case, (tags, lookups) in {
            "no tags": ([], []),
            "a full page of tags": (FULL_PAGE_OF_TAGS, [lookup]),
        }.items():
            with self.subTest(case), patch_github(releases=[], tags=tags, commit=github_commits_json(COMMIT_SHA1)):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main\n")
                workflow_yml.write_text.assert_not_called()
                self.assertEqual(github_refs_whose_commits_were_listed(), ["main"])
                self.assertEqual(len(github_requests("commits")), 1)
                self.assertEqual(github_requests("git"), lookups)
                self.assert_no_info_logged()
                self.assert_no_warnings_logged()

    def test_moved_branch_warned_about_its_newest_commit_past_the_cooldown(self, mock_glob: Mock):
        """Test that a moved branch is warned about the newest commit older than the cooldown on its own line."""
        commit = github_commits_json(COMMIT_SHA2, date=FRESH_DATE)
        past = github_commits_json(COMMIT_SHA3, date=PAST_COOLDOWN_DATE, parents=[COMMIT_SHA1])
        listings = {
            "head older than the cooldown": [past],
            "a page of fresh commits above it": [*github_fresh_line(100, COMMIT_SHA3), past],
        }
        for listing, listed_commits in listings.items():
            with (
                self.subTest(listing),
                patch_github_untagged(commit, listed_commits=listed_commits),
            ):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main\n")
                workflow_yml.write_text.assert_not_called()
                self.assert_drift_logged(drifted_pin(workflow_yml, new_sha=COMMIT_SHA3))

    @kills.delete(
        _newest_on_the_line,
        " if parents else None",
        raises="IndexError: list index out of range",
        case="every commit fresh",
    )
    @kills.replace(_newest_on_the_line, "parents[0]", "parents[-1]", case="merged branch older than the cooldown")
    def test_branch_moved_only_inside_the_cooldown_is_left_alone(self, mock_glob: Mock):
        """Test that a pinned branch whose own line moved only inside the cooldown is left alone, whatever it merged."""
        commit = github_commits_json(COMMIT_SHA2, date=FRESH_DATE)
        pin = github_commits_json(COMMIT_SHA1, date=STALE_DATE)
        merge = github_commits_json(COMMIT_SHA2, date=FRESH_DATE, parents=[COMMIT_SHA1, COMMIT_SHA3])
        merged = github_commits_json(COMMIT_SHA3, date=PAST_COOLDOWN_DATE, parents=[COMMIT_SHA1])
        listings = {
            "merged branch older than the cooldown": [merge, merged, pin],
            "every commit fresh": [commit],  # The head is the first commit of a fresh history
        }
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        for listing, listed_commits in listings.items():
            with (
                self.subTest(listing),
                patch_github_untagged(commit, listed_commits=listed_commits),
            ):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
                workflow_yml.write_text.assert_not_called()
                self.assertEqual(github_refs_whose_commits_were_listed(), ["main"])
                self.assert_no_warnings_logged()
                self.assert_no_info_logged()

    def test_branch_whose_newest_commit_past_the_cooldown_is_older_than_its_pin_is_left_alone(self, mock_glob: Mock):
        """Test that a pinned branch never moves back to a commit older than its pin, and is not warned about."""
        for case, marker in {
            "not opted into drift": "",
            "opted into drift": f"  # update-time: {ALLOW_HASH_DRIFT}",
        }.items():
            with (
                self.subTest(case),
                patch_github_with_moved_branch(comparison_status="behind"),
            ):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
                workflow_yml.write_text.assert_not_called()
                self.assert_no_warnings_logged()
                self.assert_no_info_logged()
                compare = f"{repository_url('actions/checkout')}/compare/{COMMIT_SHA1}...{COMMIT_SHA3}"
                self.assertEqual(github_requests("compare"), [f"{compare}?per_page=1"])

    @kills.delete_statement(
        PinUpdater._branch_moved_on, "self.logger.unchecked_branch_drift(reference, moved.sha, compared.reason)"
    )
    @patch_github_with_moved_branch(comparison_status=github_rate_limited())
    def test_branch_whose_move_cannot_be_compared_is_left_alone_and_reported_as_an_error(self, mock_glob: Mock):
        """Test that a pinned branch is left as it is when GitHub can't compare its pin with the commit it moved to."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main\n")
        workflow_yml.write_text.assert_not_called()
        inquiry = _branch_drift_inquiry(reference("actions/checkout", Location(workflow_yml, 1), "main"), COMMIT_SHA3)
        log_method, fields = commit_not_fetched(inquiry, GITHUB_RATE_LIMITED_REASON)
        self.assert_error_logged(log_method, **fields)
        self.assert_could_not_fetch_logged(status=HTTPStatus.FORBIDDEN)

    @kills.delete(refs, ', "diverged"')
    @patch_github_with_moved_branch(comparison_status="diverged")
    def test_branch_force_pushed_past_its_pin_is_warned_about(self, mock_glob: Mock):
        """Test that a branch whose newest commit older than the cooldown diverged from the pin is warned about."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main\n")
        workflow_yml.write_text.assert_not_called()
        self.assert_drift_logged(drifted_pin(workflow_yml, new_sha=COMMIT_SHA3))

    def test_moved_branch_opted_into_drift_adopts_its_newest_commit_past_the_cooldown(self, mock_glob: Mock):
        """Test that a branch opted into drift adopts its newest commit older than the cooldown, diverged or not."""
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        for status in ("ahead", "diverged"):
            with self.subTest(status=status), patch_github_with_moved_branch(comparison_status=status):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
                written = f"uses: actions/checkout@{COMMIT_SHA3} # main{marker}\n"
                workflow_yml.write_text.assert_called_once_with(written)
                self.assert_adopted_drift_logged(drifted_pin(workflow_yml, new_sha=COMMIT_SHA3), ALLOW_HASH_DRIFT)
                self.assert_no_warnings_logged()

    def test_moved_tag_naming_no_version_warned_as_tag_drift_or_else_as_ref_drift(self, mock_glob: Mock):
        """Test that a moved tag is warned about as tag drift, or as ref drift when GitHub refuses to say it is a tag.

        The warning names the commit the tag points at, never an earlier commit older than the cooldown.
        """
        moved = github_tag_json("stable-2024", COMMIT_SHA2)
        # Tags, tag lookup, drift, and the number of warnings, since a refused tag lookup is a warning of its own:
        cases: dict[str, tuple[list | None, Mock | Exception | None, DriftKind, int]] = {
            "listed tag": ([moved], None, DriftKind.TAG, 1),
            "tag past the first page": ([*FULL_PAGE_OF_TAGS, moved], None, DriftKind.TAG, 1),
            "tag lookup refused": ([*FULL_PAGE_OF_TAGS, moved], github_rate_limited(), DriftKind.REF, 2),
            "tag lookup failed": (
                [*FULL_PAGE_OF_TAGS, moved],
                requests.exceptions.ConnectionError("connection refused"),
                DriftKind.REF,
                2,
            ),
            "unlisted tags": (None, None, DriftKind.REF, 2),
        }
        commit = github_commits_json(COMMIT_SHA2)
        listed_commits = [github_commits_json(COMMIT_SHA3, date=PAST_COOLDOWN_DATE)]
        for case, (tags, tag_ref, kind, warnings) in cases.items():
            with (
                self.subTest(case),
                patch_github(releases=[], tags=tags, commit=commit, listed_commits=listed_commits, tag_ref=tag_ref),
            ):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # stable-2024\n")
                workflow_yml.write_text.assert_not_called()
                drifted = drifted_pin(workflow_yml, version="stable-2024", kind=kind)
                self.assert_drift_logged(drifted, among_others=kind is DriftKind.REF)  # Beside the refused request
                self.assertEqual(len(self.records(WARNING)), warnings)
                self.assertEqual(github_refs_whose_commits_were_listed(), [])

    @patch_github(
        releases=[], tags=[github_tag_json("stable-2024", COMMIT_SHA2)], commit=github_commits_json(COMMIT_SHA2)
    )
    def test_pin_tag_naming_no_version_as_the_tag(self, mock_glob: Mock):
        """Test that a reference to a tag such as `stable-2024` is pinned to its commit, the comment naming the tag."""
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@stable-2024\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # stable-2024\n")
        self.assert_pinned_logged("actions/checkout", "stable-2024", COMMIT_SHA2, Location(workflow_yml, 1))
        self.assert_no_warnings_logged()

    def test_tag_kept_floating_is_reported_as_a_tag_or_else_as_a_ref(self, mock_glob: Mock):
        """Test that a tag kept floating is reported as a tag, or as a ref when the tags cannot be listed."""
        marker = f"  # update-time: {ALLOW_FLOATING_PIN}"
        cases = {
            "listed tag": ([github_tag_json("stable-2024", COMMIT_SHA2)], RefKind.TAG),
            "unlisted tags": (None, RefKind.REF),
        }
        release, directive = DependencyVersion("stable-2024", sha=COMMIT_SHA2), ALLOW_FLOATING_PIN
        for case, (tags, kind) in cases.items():
            with self.subTest(case), patch_github(releases=[], tags=tags, commit=github_commits_json(COMMIT_SHA2)):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@stable-2024{marker}\n")
                workflow_yml.write_text.assert_not_called()
                location = Location(workflow_yml, 1)
                self.assert_kept_floating_logged(
                    "actions/checkout", "stable-2024", release, location, directive, ref=kind
                )

    @patch_github(
        releases=[github_release_json("20240101", PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("20240101", COMMIT_SHA2)],
        commit=github_rate_limited(),
    )
    def test_pinned_version_spelled_in_hex_digits_is_not_asked_about_as_a_commit(self, mock_glob: Mock):
        """Test that a version such as `20240101`, pinned to its commit, is left alone without a commit request."""
        scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA2} # 20240101\n").write_text.assert_not_called()
        self.assertEqual(github_requests("commits"), [])
        self.assert_no_warnings_logged()
