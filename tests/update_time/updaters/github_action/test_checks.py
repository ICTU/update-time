"""Unit tests for the checks the GitHub Actions updater runs, and for references to the scanned repository."""

from typing import cast
lazy from unittest.mock import Mock

import requests

from mutation_time.mutation import kills
from update_time.domain import redundancy
from update_time.domain.dependency import Unserved
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.marker import Scope
from update_time.domain.redundancy import Cause, CauseAndConsequence, Consequence, Reason
from update_time.domain.source import NotLookedUp, Source
from update_time.io.log import Logger
from update_time.manifests import github_workflow
from update_time.primitives.location import Location
from update_time.references.git_ref import PinUpdater
from update_time.references.resolve import (
    _warn_about_redundant_update_directives,
    _why_drift_is_never_adopted,
    _why_the_pin_never_floats,
)
from update_time.references.vulnerability import warn_about_vulnerable_dependencies
from update_time.sources.github.tags import TaggedVersion
from update_time.updaters import update_github_action
from update_time.updaters.update_github_action import _update_github_actions

from tests.file_mocks import mock_path
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, PAST_COOLDOWN_DATE, STALE_DATE
from tests.update_time.io.log_fields import published_version
from tests.update_time.sources.github_answers import (
    github_commits_json,
    github_tag_json,
    patch_github,
    patch_github_untagged,
)
from tests.update_time.sources.osv_answers import osv
from tests.update_time.updaters.fixtures import VULNERABILITY

from .github_action_test_cases import action_advisory, patch_github_with_release, patch_the_scan, scanned_workflow


@patch_the_scan
class CheckTest(LoggingTestCase):
    """Unit tests for the staleness, archival, and vulnerability checks, and for the scanned repository's actions."""

    @patch_github_with_release("v1.0", STALE_DATE)
    def test_stale_after_zero_on_a_branch_reference_silences_the_warning(self, mock_glob: Mock):
        """Test that `set[stale-after=0]` on a branch reference silences the warning its old repository would get."""
        scanned_workflow(mock_glob, "uses: actions/checkout@main  # update-time: set[stale-after=0]\n")
        self.assert_no_warnings_logged()

    @patch_github_with_release("v1.0", PAST_COOLDOWN_DATE)
    def test_a_branch_reference_is_warned_about_at_its_own_threshold(self, mock_glob: Mock):
        """Test that `set[stale-after=90]` on a branch reference warns at 90 days, where the default 365 would not."""
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@main  # update-time: set[stale-after=90]\n")
        self.assert_stale_dependency_logged("actions/checkout", "1.0", Location(workflow_yml, 1))

    @patch_github(
        releases=[],
        tags=[github_tag_json("v1.1", COMMIT_SHA2), github_tag_json("v1.0", COMMIT_SHA1)],
        commit=github_commits_json(COMMIT_SHA2, date=PAST_COOLDOWN_DATE),
    )
    @kills.replace(
        TaggedVersion.publication,
        "DeferredLookup(commit_date, self.repository, self._commit_ref)",
        "DeferredLookup(lambda: commit_date(self.repository, self._commit_ref))",
    )
    def test_a_version_dated_by_its_commit_shows_its_changelog_once(self, mock_glob: Mock):
        """Test that references at two versions, moving to one version dated by its commit, show its changelog once."""
        workflow_ymls = [mock_path("uses: actions/checkout@v1.0\n"), mock_path("uses: actions/checkout@v0.9\n")]
        mock_glob.side_effect = [workflow_ymls, []]
        _update_github_actions()
        self.assert_last_new_version_logged(
            "actions/checkout",
            published_version("1.1", PAST_COOLDOWN_DATE),
            Location(workflow_ymls[1], 1),
            Logger._SUPPRESSING_CHANGELOG,
        )

    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_a_branch_reference_whose_repository_has_released_nothing(self, mock_glob: Mock):
        """Test that a branch reference is not warned about when its repository has published no release to date."""
        scanned_workflow(mock_glob, "uses: actions/checkout@main\n")
        self.assert_no_warnings_logged()

    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_a_version_whose_repository_tags_no_release_is_left_as_it_is(self, mock_glob: Mock):
        """Test that a version reference is left as it is, saying so at debug, where its repository tags nothing."""
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@v1\n")
        workflow_yml.write_text.assert_not_called()
        self.assert_left_as_is_logged("actions/checkout", "", Location(workflow_yml, 1), Unserved.RELEASES)

    @kills.delete(
        update_github_action, ", why_not_looked_up=_scanned_repository_not_looked_up", case="the same spelling"
    )
    @kills.replace(
        update_github_action._scanned_repository_not_looked_up,
        "{remote.casefold() for remote in remote_repositories()}",
        "remote_repositories()",
        case="a remote in another case",
    )
    @kills.replace(
        update_github_action._scanned_repository_not_looked_up,
        "GitHubRepository.of(pinned.name).casefold()",
        "GitHubRepository.of(pinned.name)",
        case="a reference in another case",
    )
    @patch_github_with_release("v1.0", STALE_DATE)
    def test_reference_to_the_scanned_repository_is_left_as_it_is_unasked(self, mock_glob: Mock):
        """Test that a reusable workflow of the repository a remote names, in any case, is left as it is, unasked."""
        cases = {
            "the same spelling": ("react/react", GitHubRepository("react", "react")),
            "a remote in another case": ("react/react", GitHubRepository("React", "React")),
            "a reference in another case": ("React/React", GitHubRepository("react", "react")),
        }
        for case, (repository, remote) in cases.items():
            with self.subTest(case):
                workflow = f"{repository}/.github/workflows/shared.yml"
                workflow_yml = scanned_workflow(mock_glob, f"uses: {workflow}@main\n", remotes=frozenset({remote}))
                workflow_yml.write_text.assert_not_called()
                cast("Mock", requests.Session.get).assert_not_called()
                self.assert_left_as_is_logged(workflow, "", Location(workflow_yml, 1), NotLookedUp.SCANNED_REPOSITORY)
                self.assert_no_warnings_logged()

    @kills.replace(
        _warn_about_redundant_update_directives,
        "(marker.scope_directive(Scope.UPDATE), *marker.narrowing_directives)",
        "(*marker.narrowing_directives,)",
        case="ignore[update]",
    )
    @kills.force_true(
        PinUpdater.steers_the_update, "self.why_not_looked_up(reference.pinned) is None", case="ignore[update]"
    )
    @kills.delete(redundancy, "consequence=Consequence.NEVER_UPDATED,", case="set[cooldown=30]")
    @kills.delete(redundancy, "consequence=Consequence.STALENESS_NEVER_CHECKED,", case="set[stale-after=90]")
    @kills.delete(redundancy, "consequence=Consequence.ARCHIVAL_NEVER_CHECKED,", case="ignore[archived]")
    @kills.delete_statement(
        PinUpdater._report_reference_not_looked_up,
        "latest_version(reference, self.source, self.logger)",
        case="set[stale-after=90]",
    )
    @kills.delete(
        _why_the_pin_never_floats,
        "if not_looked_up is not None:\n"
        "        return CauseAndConsequence(not_looked_up, Consequence.NEVER_PINNED)\n"
        "    ",
        case="allow[floating-pin]",
    )
    @kills.delete(
        _why_drift_is_never_adopted,
        "if (not_looked_up := source.why_not_looked_up(reference.pinned)) is not None:\n"
        "        return CauseAndConsequence(not_looked_up, Consequence.HASH_PIN_NEVER_CHECKED)\n"
        "    ",
        case="allow[hash-drift]",
    )
    @kills.delete(
        Source.reports_vulnerabilities,
        " and self.why_not_looked_up(pinned) is None",
        case="set[vulnerability-level=high]",
    )
    @patch_github_with_release("v1.0", STALE_DATE)
    def test_directive_on_a_reference_to_the_scanned_repository_is_redundant(self, mock_glob: Mock):
        """Test that each directive on a workflow of the repository a remote names is reported as redundant."""
        scanned = NotLookedUp.SCANNED_REPOSITORY
        cases: dict[str, Reason] = {
            "ignore[update]": CauseAndConsequence(scanned, Consequence.NEVER_UPDATED),
            "set[cooldown=30]": CauseAndConsequence(scanned, Consequence.NEVER_UPDATED),
            "set[stale-after=90]": CauseAndConsequence(scanned, Consequence.STALENESS_NEVER_CHECKED),
            "ignore[archived]": CauseAndConsequence(scanned, Consequence.ARCHIVAL_NEVER_CHECKED),
            "allow[floating-pin]": CauseAndConsequence(scanned, Consequence.NEVER_PINNED),
            "allow[hash-drift]": CauseAndConsequence(scanned, Consequence.HASH_PIN_NEVER_CHECKED),
            "set[vulnerability-level=high]": CauseAndConsequence(scanned, Consequence.VULNERABILITIES_NEVER_CHECKED),
        }
        remotes = frozenset({GitHubRepository("react", "react")})
        workflow = "react/react/.github/workflows/shared.yml"
        for directive, reason in cases.items():
            with self.subTest(directive=directive):
                uses = f"uses: {workflow}@main  # update-time: {directive}\n"
                workflow_yml = scanned_workflow(mock_glob, uses, remotes=remotes)
                workflow_yml.write_text.assert_not_called()
                self.assert_redundant_directive_logged(reason, workflow, Location(workflow_yml, 1), directive)
                self.assert_no_ignored_logged()

    @kills.replace(
        update_github_action._scanned_repository_not_looked_up,
        "GitHubRepository.of(pinned.name).casefold() in remotes",
        "remotes",
    )
    @patch_github_with_release("v1.1")
    def test_workflow_of_another_repository_is_pinned_beside_the_remotes(self, mock_glob: Mock):
        """Test that a workflow of another repository than the one a remote names is pinned, as without remotes."""
        remotes = frozenset({GitHubRepository("react", "react")})
        workflow = "facebook/react/.github/workflows/shared.yml"
        workflow_yml = scanned_workflow(mock_glob, f"uses: {workflow}@main\n", remotes=remotes)
        workflow_yml.write_text.assert_called_once_with(f"uses: {workflow}@{COMMIT_SHA2} # main\n")

    @kills.delete(warn_about_vulnerable_dependencies, " if source.why_not_looked_up(reference.pinned) is None")
    @kills.delete(PinUpdater.source, "why_not_looked_up=self.why_not_looked_up,")
    @patch_github_with_release("v1.0", STALE_DATE)
    def test_action_of_the_scanned_repository_is_not_checked_for_vulnerabilities(self, mock_glob: Mock):
        """Test that OSV is not asked about an action of the repository a remote names, although it names a version."""
        remotes = frozenset({GitHubRepository("react", "react")})
        with osv(action_advisory("react/react", {"introduced": "0"})) as mock_post:
            scanned_workflow(mock_glob, "uses: react/react/.github/actions/setup@v1.0\n", remotes=remotes)
        mock_post.assert_not_called()
        self.assert_no_warnings_logged()

    @kills.delete(PinUpdater._report_redundant_directives, "names_a_commit and ")
    @patch_github_with_release("v1.1")
    def test_cooldown_marker_on_a_branch_is_not_reported_as_redundant(self, mock_glob: Mock):
        """Test that a `cooldown` marker on a branch that this run pins is not reported."""
        marker = "  # update-time: set[cooldown=30]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: action/action@{COMMIT_SHA2} # main{marker}\n")
        self.assert_no_warnings_logged()

    @patch_github_with_release("v1.1")
    def test_vulnerability_level_none_marker_silences_the_warning(self, mock_glob: Mock):
        """Test that `set[vulnerability-level=none]` on an action silences its warning, and the action still updates."""
        marker = "  # update-time: set[vulnerability-level=none]"
        with osv(action_advisory("action/action", {"introduced": "0"})):
            workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: action/action@{COMMIT_SHA2} # v1.1{marker}\n")
        location = Location(workflow_yml, 1)
        self.assert_ignored_vulnerability_logged(
            "action/action", location, VULNERABILITY.advisory, "set[vulnerability-level=none]"
        )
        self.assert_no_warnings_logged()

    @patch_github_with_release("v1.1", archived=True)
    def test_archived_repository_warned(self, mock_glob: Mock):
        """Test that an action whose repository GitHub declares archived is warned about, and still updated."""
        workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: action/action@{COMMIT_SHA2} # v1.1\n")
        self.assert_archived_repository_logged("action/action", Location(workflow_yml, 1))

    @kills.delete(
        github_workflow, r"[\w\d\.-]+/", raises="ValueError: not enough values to unpack (expected at least 2, got 1)"
    )
    @patch_github_with_release("1.1")
    def test_a_reference_naming_no_repository_is_passed_over(self, mock_glob: Mock):
        """Test that a `uses:` naming no owner and repository is left alone rather than ending the run."""
        scanned_workflow(mock_glob, "uses: myaction@v1\n").write_text.assert_not_called()
        cast("Mock", requests.Session.get).assert_not_called()  # A reference naming no repository asks GitHub nothing.
        self.assert_no_warnings_logged()

    @patch_github_with_release("1.1")
    def test_a_scope_the_source_cannot_apply_is_reported_on_a_reference_naming_no_version(self, mock_glob: Mock):
        """Test that a scope GitHub can never apply is reported for a branch reference, which resolves no update."""
        marker = "  # update-time: ignore[yanked]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@main{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: action/action@{COMMIT_SHA2} # main{marker}\n")
        self.assert_redundant_directive_logged(
            Cause.NO_YANK_CONCEPT, "action/action", Location(workflow_yml, 1), "ignore[yanked]"
        )

    @patch_github_with_release("v1.1", archived=True)
    def test_ignore_archived_marker_silences_the_warning(self, mock_glob: Mock):
        """Test that `ignore[archived]` on an action silences the warning its archived repository would get."""
        marker = "  # update-time: ignore[archived]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: action/action@{COMMIT_SHA2} # v1.1{marker}\n")
        self.assert_ignored_warning_logged(
            Scope.ARCHIVED, "action/action", Location(workflow_yml, 1), "ignore[archived]"
        )
        self.assert_no_warnings_logged()
