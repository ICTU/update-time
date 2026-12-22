"""Unit tests for the markers on a GitHub Action reference."""

from functools import partial
from itertools import product
from unittest.mock import Mock, call

from mutation_time.mutation import kills

from update_time.domain.bound import BoundRedundancy
from update_time.domain.dependency import DependencyVersion
from update_time.domain.redundancy import (
    Cause,
    CauseAndConsequence,
    Consequence,
    Reason,
    RedundantBound,
    bound_decides_nothing,
)
from update_time.domain.reference import DriftKind, RefKind
from update_time.io.log import Logger
from update_time.primitives.location import Location
from update_time.references.git_ref import (
    PinUpdater,
    _checked_version,
    _commit_sha,
    _CommitSha,
    _why_never_pinned_to_a_version,
)
from update_time.sources.github.tags import highest_version_at
from update_time.sources.github.versions import version_at_tag

from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, COMMIT_SHA3, FRESH_DATE, PAST_COOLDOWN_DATE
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
    ALLOW_HASH_DRIFT,
    CHECKOUT_ADVISORY,
    drifted_pin,
    patch_github_with_moved_branch,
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

    @kills.delete(PinUpdater._report_redundant_directives, " or marker.ignores(Scope.UPDATE)")
    @patch_github_untagged(github_commits_json(COMMIT_SHA1))
    def test_a_vulnerable_scope_beside_an_ignore_update_on_a_bare_commit_sha_is_reported(self, mock_glob: Mock):
        """Test that a `vulnerable` scope beside an `ignore[update]` on a bare commit SHA is redundant."""
        directive = "set[vulnerability-level=none]"
        workflow_yml = scanned_workflow(
            mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}  # update-time: ignore[update] {directive}\n"
        )
        workflow_yml.write_text.assert_not_called()
        reason = Cause.NO_VERSION_TAG_TO_CHECK_FOR_A_VULNERABILITY
        self.assert_redundant_directive_logged(reason, "actions/checkout", Location(workflow_yml, 1), directive)

    @kills.delete(_why_never_pinned_to_a_version, "not commit_sha.names_a_commit and ", case="a full commit SHA")
    @kills.replace(
        _CommitSha.names_a_commit,
        "return self is not _CommitSha.NONE",
        "return self is _CommitSha.FULL",
        case="a short commit SHA",
    )
    @kills.delete(
        PinUpdater._unversioned_pin,
        " or comment_names_no_ref",
        case="a full commit SHA whose comment does not name a ref",
    )
    def test_a_floating_pin_opt_in_on_a_commit_sha_is_reported(self, mock_glob: Mock):
        """Test that `allow[floating-pin]` on a commit SHA no version tag names is redundant.

        A later run may pin a bare commit SHA to a version, so a bound beside it goes unreported.
        """
        bounded = f"{ALLOW_FLOATING_PIN} allow[update<4]"
        commit_shas = {
            "a full commit SHA": (COMMIT_SHA1, (), bounded),
            "a short commit SHA": ("3e8a870", (full_commit_sha("3e8a870"),), bounded),
            "a full commit SHA whose comment does not name a ref": (f"{COMMIT_SHA1} # pinned", (), ALLOW_FLOATING_PIN),
        }
        commit, listed_commits = github_commits_json(full_commit_sha("3e8a870")), github_not_found()
        for case, (ref, written, directives) in commit_shas.items():
            with self.subTest(case), patch_github_untagged(commit, listed_commits=listed_commits):
                marker = f"  # update-time: {directives}"
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{ref}{marker}\n")
                expected = [call(f"uses: actions/checkout@{full_sha}{marker}\n") for full_sha in written]
                self.assertEqual(workflow_yml.write_text.call_args_list, expected)
                location = Location(workflow_yml, 1)
                self.assert_redundant_directive_logged(
                    Cause.PIN_NOT_FLOATING, "actions/checkout", location, ALLOW_FLOATING_PIN
                )

    @kills.force_none(PinUpdater._report_redundant_directives, "Cause.NO_DRIFT_FOR_A_COMMIT", case="allow[hash-drift]")
    @kills.force_false(
        PinUpdater._report_redundant_directives,
        "pins_a_commit and (cooldown := marker.cooldown_directive)",
        case="set[cooldown=30]",
    )
    @patch_github_untagged(github_commits_json(COMMIT_SHA1), listed_commits=github_not_found())
    def test_a_directive_on_a_commit_sha_whose_comment_names_no_ref_is_reported(self, mock_glob: Mock):
        """Test that a directive is redundant on a commit SHA whose comment does not name a ref."""
        directives: dict[str, Reason] = {
            "allow[hash-drift]": Cause.NO_DRIFT_FOR_A_COMMIT,
            "set[cooldown=30]": CauseAndConsequence(Cause.PINS_A_COMMIT, Consequence.COOLDOWN_HOLDS_NOTHING_BACK),
        }
        for directive, reason in directives.items():
            with self.subTest(directive):
                marker = f"  # update-time: {directive}"
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # pinned{marker}\n")
                workflow_yml.write_text.assert_not_called()
                self.assert_redundant_directive_logged(reason, "actions/checkout", Location(workflow_yml, 1), directive)

    @kills.delete(PinUpdater._unversioned_pin, "commented_by_hand or ")
    @patch_github_untagged(github_commits_json(COMMIT_SHA1))
    def test_a_bound_on_a_commit_sha_commented_by_hand_is_reported(self, mock_glob: Mock):
        """Test that a bound is redundant on a commit SHA whose comment of several words is not a ref."""
        marker = "  # update-time: allow[update<4]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # pinned by hand{marker}\n")
        workflow_yml.write_text.assert_not_called()
        location = Location(workflow_yml, 1)
        reason = bound_decides_nothing(Cause.PINS_A_COMMIT)
        self.assert_redundant_directive_logged(reason, "actions/checkout", location, "allow[update<4]")

    def test_a_directive_a_later_run_may_apply_is_not_reported(self, mock_glob: Mock):
        """Test that a directive on a branch or a commit SHA that a later run may pin to a version is not reported."""
        refs = {
            "a branch": ("main", f"{COMMIT_SHA1} # main"),
            "a full commit SHA": (COMMIT_SHA1, COMMIT_SHA1),
            "a short commit SHA": ("3e8a870", full_commit_sha("3e8a870")),
        }
        directives = ("allow[hash-drift]", "set[cooldown=30]", "allow[update<4]", "set[vulnerability-level=none]")
        for (case, (ref, written)), directive in product(refs.items(), directives):
            commit = github_commits_json(full_commit_sha("3e8a870") if case == "a short commit SHA" else COMMIT_SHA1)
            with self.subTest(case, directive=directive), patch_github_untagged(commit):
                marker = f"  # update-time: {directive}"
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{ref}{marker}\n")
                expected = [] if ref == written else [call(f"uses: actions/checkout@{written}{marker}\n")]
                self.assertEqual(workflow_yml.write_text.call_args_list, expected)
                self.assert_no_warnings_logged()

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
        reason = RedundantBound(BoundRedundancy.BLOCKS_ALL, "5.0.0")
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
        reason = RedundantBound(BoundRedundancy.BLOCKS_ALL, "4.3.0")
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
        """Test that a held-back short commit SHA that parses as a version is not checked at the version it spells."""
        with osv(CHECKOUT_ADVISORY) as mock_post:
            scanned_workflow(mock_glob, "uses: actions/checkout@1234567  # update-time: ignore[update]\n")
        mock_post.assert_not_called()
        self.assert_no_warnings_logged()

    @kills.replace(
        _checked_version,
        'LookedUp(None, "GitHub does not list the repository\'s tags")',
        "LookedUp(None, absent=True)",
        case="a held-back branch whose tags cannot be listed",
    )
    @kills.replace(
        _checked_version,
        "return commit.failure()",
        "return LookedUp(None, absent=True)",
        case="a held-back branch whose commit cannot be fetched",
    )
    def test_a_ref_github_does_not_answer_about_is_neither_checked_nor_its_vulnerable_scope_redundant(
        self, mock_glob: Mock
    ):
        """Test that a ref whose commit or tags GitHub does not serve is not checked, its `vulnerable` scope kept."""
        tags, commit = [github_tag_json("v5.0.0", COMMIT_SHA1)], github_commits_json(COMMIT_SHA1)
        unlisted = partial(patch_github, releases=None, tags=None, commit=commit)
        cases = {
            "a held-back branch whose commit cannot be fetched": (
                "main",
                "ignore[update] ",
                partial(patch_github, releases=[], tags=tags, commit=github_not_found()),
            ),
            "a held-back branch whose tags cannot be listed": ("main", "ignore[update] ", unlisted),
        }
        for case, (ref, directives, patch_the_answers) in cases.items():
            marker = f"  # update-time: {directives}set[vulnerability-level=none]"
            with self.subTest(case), patch_the_answers(), osv(CHECKOUT_ADVISORY) as mock_post:
                scanned_workflow(mock_glob, f"uses: actions/checkout@{ref}{marker}\n")
                self.assertTrue(self.records_of(Logger.request_failed))
                mock_post.assert_not_called()
                self.assert_no_redundant_directive_logged()

    @patch_github(releases=[], tags=[github_tag_json("v5.0.0", COMMIT_SHA1)], commit=github_commits_json(COMMIT_SHA1))
    def test_a_vulnerability_level_none_marker_on_a_branch_pinned_to_a_version_tag_is_judged_at_that_version(
        self, mock_glob: Mock
    ):
        """Test that `set[vulnerability-level=none]` on a branch the run pins to a version tag silences the warning."""
        marker = "  # update-time: set[vulnerability-level=none]"
        with osv(CHECKOUT_ADVISORY):
            workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA1} # v5.0.0{marker}\n")
        location = Location(workflow_yml, 1)
        self.assert_ignored_vulnerability_logged(
            "actions/checkout", location, VULNERABILITY.advisory, "set[vulnerability-level=none]"
        )
        self.assert_no_warnings_logged()

    @kills.replace(_commit_sha, "LookedUp(reference.current_version)", "LookedUp(None, absent=True)")
    @patch_github(releases=[], tags=[github_tag_json("v5.0.0", COMMIT_SHA1)], commit=github_commits_json(COMMIT_SHA1))
    def test_a_vulnerability_level_none_marker_on_a_held_back_commit_sha_at_a_version_tag_silences_the_warning(
        self, mock_glob: Mock
    ):
        """Test that `set[vulnerability-level=none]` on a held-back commit SHA at a version tag silences the warning."""
        marker = "  # update-time: ignore[update] set[vulnerability-level=none]"
        with osv(CHECKOUT_ADVISORY):
            workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}{marker}\n")
        workflow_yml.write_text.assert_not_called()
        location = Location(workflow_yml, 1)
        self.assert_ignored_vulnerability_logged(
            "actions/checkout", location, VULNERABILITY.advisory, "set[vulnerability-level=none]"
        )
        self.assert_no_warnings_logged()

    @kills.replace(PinUpdater._report_redundant_directives, "_checked_version(landed)", "_checked_version(reference)")
    @patch_github_with_moved_branch([github_tag_json("v4.4.0", COMMIT_SHA3)])
    def test_a_vulnerable_scope_on_a_branch_adopting_drift_to_a_version_tag_is_judged_at_the_new_commit(
        self, mock_glob: Mock
    ):
        """Test that `set[vulnerability-level=none]` on a branch re-pinned to a tagged commit silences the warning."""
        marker = f"  # update-time: {ALLOW_HASH_DRIFT} {ALLOW_FLOATING_PIN} set[vulnerability-level=none]"
        with osv(CHECKOUT_ADVISORY):
            workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA3} # main{marker}\n")
        self.assert_no_redundant_directive_logged()
        self.assert_ignored_vulnerability_logged(
            "actions/checkout", Location(workflow_yml, 1), VULNERABILITY.advisory, "set[vulnerability-level=none]"
        )

    @kills.force_none(_why_never_pinned_to_a_version, "Cause.FOLLOWS_A_BRANCH", case="allow[update<4]")
    @kills.delete(
        PinUpdater._report_redundant_directives,
        "never_versioned_cause is not None or ",
        case="set[vulnerability-level=none]",
    )
    @patch_github_untagged(github_commits_json(COMMIT_SHA1))
    def test_a_directive_on_a_branch_kept_floating_is_reported(self, mock_glob: Mock):
        """Test that a bound or a `vulnerable` scope on a branch kept floating is redundant."""
        directives: dict[str, Reason] = {
            "allow[update<4]": bound_decides_nothing(Cause.FOLLOWS_A_BRANCH),
            "set[vulnerability-level=none]": Cause.NO_VERSION_TAG_TO_CHECK_FOR_A_VULNERABILITY,
        }
        for directive, reason in directives.items():
            with self.subTest(directive):
                marker = f"  # update-time: {ALLOW_FLOATING_PIN} {directive}"
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@main{marker}\n")
                workflow_yml.write_text.assert_not_called()
                self.assert_redundant_directive_logged(reason, "actions/checkout", Location(workflow_yml, 1), directive)

    @kills.delete(highest_version_at, " or ()", raises="TypeError: 'NoneType' object is not iterable")
    @patch_github(releases=None, tags=None, commit=github_commits_json(COMMIT_SHA2))
    def test_pin_branch_as_the_branch_when_its_tags_cannot_be_listed(self, mock_glob: Mock):
        """Test that a branch is pinned to its commit as the branch when the repository's tags cannot be listed."""
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@main\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # main\n")
        self.assert_pinned_logged("actions/checkout", "main", COMMIT_SHA2, Location(workflow_yml, 1))

    @kills.delete(version_at_tag, " or ()", raises="TypeError: 'NoneType' object is not iterable")
    @patch_github(releases=None, tags=None, commit=github_commits_json(COMMIT_SHA2))
    def test_version_tag_is_left_alone_and_unchecked_when_its_repository_cannot_be_listed(self, mock_glob: Mock):
        """Test that a version tag is left as it is, and not checked, when the repository's tags cannot be listed."""
        with osv(CHECKOUT_ADVISORY) as mock_post:
            scanned_workflow(mock_glob, "uses: actions/checkout@v4\n").write_text.assert_not_called()
        mock_post.assert_not_called()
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
