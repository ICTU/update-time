"""Unit tests for the markers on a GitHub Action reference."""

from itertools import product
from unittest.mock import Mock, call

from mutation_time.mutation import kills
from update_time.domain.bound import BoundRedundancy
from update_time.domain.dependency import DependencyVersion
from update_time.domain.redundancy import Cause, CauseAndConsequence, Consequence, Reason, bound_decides_nothing
from update_time.domain.reference import DriftKind, RefKind
from update_time.io.log import _bound_reason
from update_time.primitives.location import Location
from update_time.references.git_ref import PinUpdater
from update_time.sources.github.tags import highest_version_at
from update_time.sources.github.versions import version_at_tag

from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, FRESH_DATE, PAST_COOLDOWN_DATE
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.github_answers import (
    full_commit_sha,
    github_commits_json,
    github_not_found,
    github_release_json,
    github_requests,
    github_tag_json,
    patch_github,
    patch_github_untagged,
    releases_url,
    tags_url,
)
from tests.update_time.sources.osv_answers import osv
from tests.update_time.updaters.fixtures import VULNERABILITY

from .github_action_test_cases import (
    ALLOW_FLOATING_PIN,
    action_advisory,
    drifted_pin,
    patch_github_with_release,
    patch_the_scan,
    scanned_workflow,
)


@patch_the_scan
class MarkerTest(LoggingTestCase):
    """Unit tests for the markers that hold back a branch, a commit SHA, or a version tag, and for redundant markers."""

    @kills.delete(PinUpdater._comment_names_no_ref, " or reference.marker.ignores(Scope.UPDATE)")
    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_ignore_update_holds_a_branch_back(self, mock_glob: Mock):
        """Test that `ignore[update]` leaves a pinned branch as it is, its commits unasked and its releases read."""
        marker = "  # update-time: ignore[update]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
        workflow_yml.write_text.assert_not_called()
        self.assertEqual(github_requests("commits"), [])
        self.assertTrue(github_requests("releases"))

    def test_a_directive_beside_an_ignore_update_is_reported(self, mock_glob: Mock):
        """Test that a reference whose update is held back is left as it is, the directive beside it reported."""
        drift = ("allow[hash-drift]", Consequence.DRIFT_NEVER_ADOPTED)
        cases = {
            "floating pin on a branch": ("actions/checkout@main", ("allow[floating-pin]", Consequence.NEVER_PINNED)),
            "hash drift on a pinned branch": (f"actions/checkout@{COMMIT_SHA1} # main", drift),
            "hash drift on a version tag": (f"actions/checkout@{COMMIT_SHA1} # v1.0", drift),
        }
        for case, (uses, (directive, consequence)) in cases.items():
            with self.subTest(case), patch_github_untagged(github_commits_json(COMMIT_SHA2)):
                workflow_yml = scanned_workflow(mock_glob, f"uses: {uses}  # update-time: ignore[update] {directive}\n")
                workflow_yml.write_text.assert_not_called()
                self.assert_redundant_directive_logged(
                    CauseAndConsequence(Cause.UPDATE_HELD_BACK, consequence),
                    "actions/checkout",
                    Location(workflow_yml, 1),
                    directive,
                )

    @kills.force_none(PinUpdater._report_redundant_directives, "Cause.NO_DRIFT_FOR_A_COMMIT")
    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_a_hash_drift_directive_on_a_bare_commit_sha_no_version_tag_names_is_reported(self, mock_glob: Mock):
        """Test that an untagged bare commit SHA is left as it is, its `allow[hash-drift]` reported as redundant."""
        workflow_yml = scanned_workflow(
            mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}  # update-time: allow[hash-drift]\n"
        )
        workflow_yml.write_text.assert_not_called()
        self.assert_redundant_directive_logged(
            Cause.NO_DRIFT_FOR_A_COMMIT, "actions/checkout", Location(workflow_yml, 1), "allow[hash-drift]"
        )

    def test_a_directive_on_a_commit_sha_no_version_tag_names_is_reported(self, mock_glob: Mock):
        """Test that a floating pin, a cooldown, or a bound on a commit SHA no version tag names is redundant."""
        commit_shas = {
            "a full commit SHA": (COMMIT_SHA1, ()),
            "a short commit SHA": ("3e8a870", (full_commit_sha("3e8a870"),)),
            "a full commit SHA whose comment does not name a ref": (f"{COMMIT_SHA1} # pinned", ()),
        }
        directives: dict[str, Reason] = {
            ALLOW_FLOATING_PIN: Cause.PIN_NOT_FLOATING,
            "set[cooldown=30]": CauseAndConsequence(Cause.PINS_A_COMMIT, Consequence.COOLDOWN_HOLDS_NOTHING_BACK),
            "allow[update<4]": bound_decides_nothing(Cause.PINS_A_COMMIT),
            "set[max-update-level=minor]": bound_decides_nothing(Cause.PINS_A_COMMIT),
        }
        commit, listed_commits = github_commits_json(full_commit_sha("3e8a870")), github_not_found()
        for (case, (ref, written)), (directive, reason) in product(commit_shas.items(), directives.items()):
            with (
                self.subTest(case, directive=directive),
                patch_github_untagged(commit, listed_commits=listed_commits),
            ):
                marker = f"  # update-time: {directive}"
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{ref}{marker}\n")
                expected = [call(f"uses: actions/checkout@{full_sha}{marker}\n") for full_sha in written]
                self.assertEqual(workflow_yml.write_text.call_args_list, expected)
                self.assert_redundant_directive_logged(reason, "actions/checkout", Location(workflow_yml, 1), directive)

    @patch_github(releases=[], tags=[])
    def test_ignore_update_holds_a_bare_commit_sha_back(self, mock_glob: Mock):
        """Test that `ignore[update]` on a bare commit SHA is logged as holding the update back, not as redundant."""
        workflow_yml = scanned_workflow(
            mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}  # update-time: ignore[update]\n"
        )
        workflow_yml.write_text.assert_not_called()
        self.assert_ignored_logged("actions/checkout", Location(workflow_yml, 1), among_others=True)
        self.assert_no_warnings_logged()

    def test_a_live_bound_on_a_branch_pinned_to_a_version_tag_is_not_reported(self, mock_glob: Mock):
        """Test that a bound on a branch this run pins to a version tag is not reported when it bounds that version."""
        cases = {
            "first pin": ("main", "allow[update<6]", COMMIT_SHA1),
            "re-pin": (f"{COMMIT_SHA1} # main", "allow[update<6]", COMMIT_SHA1),
            "adopted drift": (f"{COMMIT_SHA1} # main", "allow[update<6] allow[hash-drift]", COMMIT_SHA2),
        }
        for case, (uses, directives, sha) in cases.items():
            tags, commit = [github_tag_json("v5.0.0", sha)], github_commits_json(sha, date=PAST_COOLDOWN_DATE)
            with self.subTest(case), patch_github(releases=[], tags=tags, commit=commit):
                marker = f"  # update-time: {directives}"
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{uses}{marker}\n")
                workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{sha} # v5.0.0{marker}\n")
                self.assert_no_warnings_logged()

    @patch_github(releases=[], tags=[github_tag_json("v5.0.0", COMMIT_SHA1)], commit=github_commits_json(COMMIT_SHA1))
    def test_a_dead_bound_on_a_branch_pinned_to_a_version_tag_is_reported_at_that_version(self, mock_glob: Mock):
        """Test that a bound on a branch this run pins to a version tag is reported if it blocks every update there."""
        marker = "  # update-time: allow[update<4]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA1} # v5.0.0{marker}\n")
        reason = _bound_reason(BoundRedundancy.BLOCKS_ALL, "5.0.0")
        self.assert_redundant_directive_logged(reason, "actions/checkout", Location(workflow_yml, 1), "allow[update<4]")

    @patch_github(
        releases=[
            github_release_json("v4.3.0", published_at=PAST_COOLDOWN_DATE),
            github_release_json("v4.0.5", published_at=PAST_COOLDOWN_DATE),
        ],
        tags=[
            github_tag_json("v4", COMMIT_SHA2),
            github_tag_json("v4.3.0", COMMIT_SHA2),
            github_tag_json("v4.0.5", COMMIT_SHA1),
        ],
    )
    def test_a_moving_version_tag_is_pinned_to_its_commit_although_a_bound_excludes_it(self, mock_glob: Mock):
        """Test that `@v4` is pinned as the version its commit carries, its bound reported if it blocks every update."""
        marker = "  # update-time: allow[update<4.1]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@v4{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # v4.3.0{marker}\n")
        location = Location(workflow_yml, 1)
        self.assert_pinned_logged("actions/checkout", "4.3.0", COMMIT_SHA2, location, among_others=True)
        reason = _bound_reason(BoundRedundancy.BLOCKS_ALL, "4.3.0")
        self.assert_redundant_directive_logged(reason, "actions/checkout", location, "allow[update<4.1]")

    @patch_github(
        releases=[github_release_json("v4.3.0", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v4.3.0", COMMIT_SHA2)],
    )
    def test_a_moved_version_tag_is_warned_about_although_a_bound_excludes_it(self, mock_glob: Mock):
        """Test that a pinned version tag that moved is warned about as tag drift, whatever its bound excludes."""
        marker = "  # update-time: allow[update<4.1]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # v4.3.0{marker}\n")
        workflow_yml.write_text.assert_not_called()
        self.assert_drift_logged(
            drifted_pin(workflow_yml, version="4.3.0", kind=DriftKind.TAG), among_others=True
        )  # Beside the bound blocking every update

    @patch_github(
        releases=[
            github_release_json("20240301", published_at=PAST_COOLDOWN_DATE),
            github_release_json("20240101", published_at=PAST_COOLDOWN_DATE),
        ],
        tags=[github_tag_json("20240301", COMMIT_SHA2)],
        commit=github_commits_json(COMMIT_SHA1),
    )
    def test_hex_version_tag_beyond_the_listed_tags_is_updated_as_a_version(self, mock_glob: Mock):
        """Test that a version tag of hex digits alone, missing from the listed tags, is updated as a version."""
        workflow_yml = scanned_workflow(mock_glob, "uses: owner/repo@20240101\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: owner/repo@{COMMIT_SHA2} # 20240301\n")

    @patch_github_untagged(github_commits_json(full_commit_sha("1234567")))
    def test_a_held_back_short_commit_sha_of_digits_is_not_checked_as_a_version(self, mock_glob: Mock):
        """Test that a short commit SHA that parses as a version, held back by a marker, is not checked."""
        with osv(action_advisory("actions/checkout", {"introduced": "0"})) as mock_post:
            scanned_workflow(mock_glob, "uses: actions/checkout@1234567  # update-time: ignore[update]\n")
        mock_post.assert_not_called()
        self.assert_no_warnings_logged()

    def test_a_vulnerability_level_none_marker_on_a_reference_naming_no_version_is_reported(self, mock_glob: Mock):
        """Test that `set[vulnerability-level=none]` on a branch or an untagged bare commit SHA is redundant."""
        cases = {"branch": "actions/checkout@main", "bare commit SHA": f"actions/checkout@{COMMIT_SHA1}"}
        commit = github_commits_json(COMMIT_SHA1)
        for case, uses in cases.items():
            with self.subTest(case), patch_github_untagged(commit):
                workflow_yml = scanned_workflow(
                    mock_glob, f"uses: {uses}  # update-time: set[vulnerability-level=none]\n"
                )
                self.assert_redundant_directive_logged(
                    Cause.NO_NAMED_VERSION_TO_CHECK_FOR_A_VULNERABILITY,
                    "actions/checkout",
                    Location(workflow_yml, 1),
                    "set[vulnerability-level=none]",
                )

    @patch_github(releases=[], tags=[github_tag_json("v5.0.0", COMMIT_SHA1)], commit=github_commits_json(COMMIT_SHA1))
    def test_a_vulnerability_level_none_marker_on_a_branch_pinned_to_a_version_tag_is_judged_at_that_version(
        self, mock_glob: Mock
    ):
        """Test that `set[vulnerability-level=none]` on a branch the run pins to a version tag silences the warning."""
        marker = "  # update-time: set[vulnerability-level=none]"
        with osv(action_advisory("actions/checkout", {"introduced": "0"})):
            workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA1} # v5.0.0{marker}\n")
        location = Location(workflow_yml, 1)
        self.assert_ignored_vulnerability_logged(
            "actions/checkout", location, VULNERABILITY.advisory, "set[vulnerability-level=none]"
        )
        self.assert_no_warnings_logged()

    def test_a_bound_on_a_branch_is_reported(self, mock_glob: Mock):
        """Test that a bound on a branch is reported as redundant.

        Beside an `ignore[update]`, the bound alone is reported.
        """
        ceiling = "allow[update<4]"
        cases = {
            "branch": ("actions/checkout@main", ceiling, ceiling),
            "level": ("actions/checkout@main", "set[max-update-level=minor]", "set[max-update-level=minor]"),
            "pinned branch": (f"actions/checkout@{COMMIT_SHA1} # main", ceiling, ceiling),
            "held-back branch": ("actions/checkout@main", f"ignore[update] {ceiling}", ceiling),
        }
        commit = github_commits_json(COMMIT_SHA1)
        for case, (uses, marker, directive) in cases.items():
            with self.subTest(case), patch_github_untagged(commit):
                workflow_yml = scanned_workflow(mock_glob, f"uses: {uses}  # update-time: {marker}\n")
                self.assert_redundant_directive_logged(
                    bound_decides_nothing(Cause.FOLLOWS_A_BRANCH),
                    "actions/checkout",
                    Location(workflow_yml, 1),
                    directive,
                )

    @kills.delete(highest_version_at, " or ()", raises="TypeError: 'NoneType' object is not iterable")
    @patch_github(releases=None, tags=None, commit=github_commits_json(COMMIT_SHA2))
    def test_pin_branch_as_the_branch_when_its_tags_cannot_be_listed(self, mock_glob: Mock):
        """Test that a branch is pinned to its commit as the branch when the repository's tags cannot be listed."""
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@main\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # main\n")
        self.assert_pinned_logged("actions/checkout", "main", COMMIT_SHA2, Location(workflow_yml, 1))

    @kills.delete(version_at_tag, " or ()", raises="TypeError: 'NoneType' object is not iterable")
    @patch_github(releases=None, tags=None, commit=github_commits_json(COMMIT_SHA2))
    def test_version_tag_is_left_alone_when_its_repository_cannot_be_listed(self, mock_glob: Mock):
        """Test that a reference to a version tag is left as it is when the repository's tags cannot be listed."""
        scanned_workflow(mock_glob, "uses: actions/checkout@v4\n").write_text.assert_not_called()
        self.assertEqual(len(github_requests("tags")), 1)
        self.assert_could_not_fetch_logged(releases_url("actions/checkout"), tags_url("actions/checkout"))
        self.assert_no_info_logged()

    @patch_github(releases=[], tags=[github_tag_json("v4.3.0", COMMIT_SHA2)], commit=github_commits_json(COMMIT_SHA2))
    def test_marker_keeps_the_branch_floating(self, mock_glob: Mock):
        """Test that a marker allowing the floating pin leaves a branch as it is, naming what it resolves to."""
        marker = f"  # update-time: {ALLOW_FLOATING_PIN}"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@main{marker}\n")
        workflow_yml.write_text.assert_not_called()
        location = Location(workflow_yml, 1)
        resolved = DependencyVersion("4.3.0", sha=COMMIT_SHA2)
        self.assert_kept_floating_logged(
            "actions/checkout", "main", resolved, location, ALLOW_FLOATING_PIN, ref=RefKind.BRANCH
        )
        self.assert_no_warnings_logged()

    @patch_github_with_release("v1.0", FRESH_DATE, archived=True)
    def test_a_branch_reference_is_looked_up_with_the_staleness_check_switched_off(self, mock_glob: Mock):
        """Test that `--stale-after 0` still asks GitHub about a branch reference, since GitHub reports archival."""
        with staleness_disabled():
            workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@main\n")
        self.assert_archived_repository_logged("actions/checkout", Location(workflow_yml, 1))
