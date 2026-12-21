"""Unit tests for the GitHub Actions updater reading commit SHAs and the comments beside them."""

from logging import ERROR
lazy from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.dependency import DependencyVersion, Unserved
from update_time.domain.reference import RefKind
from update_time.io.log import Logger
from update_time.manifests import github_workflow
from update_time.primitives.location import Location
from update_time.references.git_ref import PinUpdater, _checked_version

from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, PAST_COOLDOWN_DATE
from tests.update_time.sources.github_answers import (
    commits_url,
    github_commits_json,
    github_not_found,
    github_refs_whose_commits_were_listed,
    github_release_json,
    github_requests,
    github_tag_json,
    patch_github,
    patch_github_untagged,
    tags_url,
)
from tests.update_time.sources.osv_answers import osv
from tests.update_time.updaters.fixtures import VULNERABILITY

from .github_action_test_cases import (
    ALLOW_FLOATING_PIN,
    CHECKOUT_ADVISORY,
    FULL_PAGE_OF_TAGS,
    patch_the_scan,
    scanned_workflow,
)


@patch_the_scan
class CommitShaTest(LoggingTestCase):
    """Unit tests for a reference pinned to a commit SHA, with or without a comment naming its ref."""

    @patch_github(releases=[], tags=[github_tag_json("v4.3.1", COMMIT_SHA1)], commit=github_commits_json(COMMIT_SHA1))
    def test_pinned_branch_at_a_commit_now_tagged_is_pinned_as_that_version(self, mock_glob: Mock):
        """Test that a branch pinned to the commit it still points at is pinned as the version tag now there."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA1} # v4.3.1\n")
        self.assert_pinned_logged("actions/checkout", "4.3.1", COMMIT_SHA1, Location(workflow_yml, 1))
        self.assert_no_warnings_logged()

    @patch_github(
        releases=[github_release_json("v6.0.0", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v6.0.0", COMMIT_SHA1)],
    )
    def test_bare_commit_sha_a_version_tag_names_is_pinned_as_that_version(self, mock_glob: Mock):
        """Test that a bare commit SHA, a marker after it or not, gets a comment naming the version tag there."""
        for marker in ("", "  # update-time: set[cooldown=30]"):
            with self.subTest(marker=marker):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}{marker}\n")
                pinned = f"uses: actions/checkout@{COMMIT_SHA1} # v6.0.0{marker}\n"
                workflow_yml.write_text.assert_called_once_with(pinned)
                self.assert_pinned_logged("actions/checkout", "6.0.0", COMMIT_SHA1, Location(workflow_yml, 1))
                self.assertEqual(github_requests("commits"), [])

    @kills.delete_statement(
        PinUpdater._reference_named_by_its_version_tag,
        'self.logger.reference_left_as_is(replace(reference, current_version=""), reason)',
        case="some tags",
    )
    @kills.force_true(
        PinUpdater._reference_named_by_its_version_tag, "lists_every_tag(tags)", case="a full page of tags"
    )
    def test_bare_commit_sha_no_version_tag_names_is_left_as_it_is(self, mock_glob: Mock):
        """Test that a bare commit SHA is left as it is, saying at debug which of its repository's tags were read."""
        releases = [github_release_json("v6.0.0", published_at=PAST_COOLDOWN_DATE)]
        cases = {
            "some tags": ([github_tag_json("v6.0.0", COMMIT_SHA2)], Unserved.VERSION_TAG),
            "a full page of tags": (FULL_PAGE_OF_TAGS, Unserved.VERSION_TAG_ON_THE_FIRST_PAGE),
        }
        for case, (tags, reason) in cases.items():
            with self.subTest(case), patch_github(releases=releases, tags=tags):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}\n")
                workflow_yml.write_text.assert_not_called()
                self.assert_left_as_is_logged("actions/checkout", "", Location(workflow_yml, 1), reason)

    @patch_github(releases=[github_release_json("v6.0.0", published_at=PAST_COOLDOWN_DATE)], tags=None)
    def test_bare_commit_sha_whose_tags_cannot_be_listed_is_left_as_it_is(self, mock_glob: Mock):
        """Test that only the failed fetch is reported where the tags of a bare commit SHA cannot be listed."""
        marker = "  # update-time: allow[update<7] set[cooldown=30] ignore[vulnerable=GHSA-2gwj-7jmv-h26r]"
        scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}{marker}\n").write_text.assert_not_called()
        self.assert_could_not_fetch_logged(tags_url("actions/checkout"))
        self.assert_none_logged(Logger.reference_left_as_is, "reference left as it is")

    @kills.replace(
        _checked_version,
        '_commented_version(reference, LookedUp(None, "GitHub does not list the repository\'s tags"))',
        'LookedUp(None, "GitHub does not list the repository\'s tags")',
    )
    @patch_github(releases=None, tags=None)
    def test_commit_sha_whose_tags_cannot_be_listed_is_checked_at_the_version_its_comment_names(self, mock_glob: Mock):
        """Test that a commit SHA whose tags cannot be listed is checked at the version its comment names."""
        with osv(CHECKOUT_ADVISORY):
            workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # v5.0.0\n")
        location = Location(workflow_yml, 1)
        self.assert_vulnerable_dependency_logged(
            "actions/checkout", "5.0.0", VULNERABILITY, location, among_others=True
        )

    @kills.delete_statement(
        PinUpdater._reference_named_by_its_version_tag,
        "self._report_what_the_marker_decides(reference, names_a_commit=True)",
    )
    @patch_github(releases=[], tags=None, archived=True)
    def test_bare_commit_sha_whose_tags_cannot_be_listed_is_checked_for_archival(self, mock_glob: Mock):
        """Test that a bare commit SHA whose tags cannot be listed is warned about when its repository is archived."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1}\n")
        self.assert_archived_repository_logged("actions/checkout", Location(workflow_yml, 1), among_others=True)

    def test_unmoved_branch_kept_floating_is_left_alone_and_reported_as_kept(self, mock_glob: Mock):
        """Test that a pinned branch kept floating, still at its commit, is reported with what it resolves to."""
        marker = f"  # update-time: {ALLOW_FLOATING_PIN}"
        cases = {"owner/untagged": ([], "main"), "owner/tagged": ([github_tag_json("v4.3.1", COMMIT_SHA1)], "4.3.1")}
        for dependency, (tags, resolved) in cases.items():
            with (
                self.subTest(dependency),
                patch_github(releases=[], tags=tags, commit=github_commits_json(COMMIT_SHA1)),
            ):
                workflow_yml = scanned_workflow(mock_glob, f"uses: {dependency}@{COMMIT_SHA1} # main{marker}\n")
                workflow_yml.write_text.assert_not_called()
                release = DependencyVersion(resolved, sha=COMMIT_SHA1)
                self.assert_kept_floating_logged(
                    dependency, "main", release, Location(workflow_yml, 1), ALLOW_FLOATING_PIN, ref=RefKind.BRANCH
                )
                self.assert_no_warnings_logged()

    def test_pin_branch_by_its_whole_name(self, mock_glob: Mock):
        """Test that a branch is looked up and pinned by its whole name, a leading `v` or a slash included."""
        for branch in ("v3-node20", "release/v1"):
            with self.subTest(branch), patch_github_untagged(github_commits_json(COMMIT_SHA2)):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{branch}\n")
                workflow_yml.write_text.assert_called_once_with(f"uses: actions/checkout@{COMMIT_SHA2} # {branch}\n")
                self.assertEqual(github_requests("commits"), [commits_url("actions/checkout", branch)])

    def test_pinned_branch_is_read_by_its_whole_name(self, mock_glob: Mock):
        """Test that a pinned branch is looked up by its whole name, a leading `v` or a slash included."""
        for branch in ("v3-node20", "release/v1"):
            with self.subTest(branch), patch_github_untagged(github_commits_json(COMMIT_SHA1)):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # {branch}\n")
                workflow_yml.write_text.assert_not_called()
                self.assertEqual(github_refs_whose_commits_were_listed(), [branch])

    @kills.replace(github_workflow, r"(?!{_REF_CHARACTER})", r"(?={_ALONE})", case="words")
    @kills.replace(github_workflow, r"(?!{_REF_CHARACTER})", r"(?=\s|$)", case="punctuation")
    def test_version_comment_followed_by_text_is_read_as_the_version(self, mock_glob: Mock):
        """Test that a comment naming a version and then more text is read as that version, the text kept."""
        releases = [github_release_json("v4.2.0", published_at=PAST_COOLDOWN_DATE)]
        for case, text in {"words": " pinned by hand", "punctuation": ", see notes"}.items():
            with self.subTest(case), patch_github(releases=releases, tags=[github_tag_json("v4.2.0", COMMIT_SHA2)]):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # v4{text}\n")
                workflow_yml.write_text.assert_called_once_with(
                    f"uses: actions/checkout@{COMMIT_SHA2} # v4.2.0{text}\n"
                )

    def test_commit_sha_whose_comment_names_no_ref_is_left_alone_and_checked_at_its_version_tag(self, mock_glob: Mock):
        """Test that a commit SHA commented by hand is left alone, and checked at the version tag that points at it."""
        releases = [github_release_json("v6.0.0", published_at=PAST_COOLDOWN_DATE)]
        tags, commit = [github_tag_json("v6.0.0", COMMIT_SHA1)], github_commits_json(COMMIT_SHA2)
        for comment in ("ratchet:actions/checkout@v4", "pin@v4.1.1", "tag=v4.1.1", "pinned by hand", "TODO", "FIXME"):
            with (
                self.subTest(comment),
                patch_github(releases=releases, tags=tags, commit=commit),
                osv(CHECKOUT_ADVISORY),
            ):
                workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # {comment}\n")
                workflow_yml.write_text.assert_not_called()
                self.assertEqual(github_requests("commits"), [])
                self.assertEqual(len(github_requests("releases")), 1)
                location = Location(workflow_yml, 1)
                self.assert_vulnerable_dependency_logged("actions/checkout", "6.0.0", VULNERABILITY, location)

    @patch_github(releases=None, tags=None, commit=github_not_found())
    def test_pinned_branch_of_a_repository_that_is_gone_is_left_alone_and_reported_as_an_error(self, mock_glob: Mock):
        """Test that a pinned branch whose repository no longer exists is left as it is, reported as an error."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # main\n")
        workflow_yml.write_text.assert_not_called()
        location, reason = Location(workflow_yml, 1), "HTTP 404 Not Found, Not Found"
        self.assert_unpinned_ref_logged("actions/checkout", "main", location, reason, ref=RefKind.REF)

    @patch_github(releases=[], tags=[], listed_commits=github_not_found())
    def test_commit_sha_whose_one_word_comment_names_no_ref_is_left_alone_and_reported_at_debug(self, mock_glob: Mock):
        """Test that a commit SHA is left as it is, reported at DEBUG, when its one-word comment does not name a ref."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@{COMMIT_SHA1} # pinned\n")
        workflow_yml.write_text.assert_not_called()
        self.assertEqual(github_refs_whose_commits_were_listed(), ["pinned"])
        self.assertEqual(len(github_requests("commits")), 1)
        self.assertEqual(self.records(ERROR), [])
        self.assert_comment_naming_no_ref_logged("actions/checkout", "pinned", Location(workflow_yml, 1))
