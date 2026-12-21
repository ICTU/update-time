"""Unit tests for the GitHub Actions updater with the getters of the GitHub source patched."""

from typing import Final
from unittest.mock import ANY, Mock, patch

from mutation_time.mutation import kills

from update_time.domain.bound import NO_BOUND, UpdateLevel, Verb, VersionBound, level_bound
from update_time.domain.changelog import Changes
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency import DependencyVersion, PinnedDependency
from update_time.domain.project import Project
from update_time.domain.reference import DriftedPin, DriftKind
from update_time.domain.release import Release
from update_time.io.log import Logger
from update_time.primitives.location import Location
from update_time.references.git_ref import _checked_version
from update_time.updaters.update_github_action import _update_github_actions
lazy from update_time.formats.json import JSON

from tests.file_mocks import mock_path
from tests.http_mocks import patch_get_response
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.domain_objects import bound
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, PAST_COOLDOWN_DATE, STALE_DATE
from tests.update_time.sources.github_answers import (
    GitHubProjectMixin,
    commits_url,
    github_commits_json,
    github_requests,
    github_tag_json,
    github_version,
    patch_github,
)
from tests.update_time.sources.osv_answers import OSV_BATCH_URL, osv, osv_action_package
from tests.update_time.updaters.fixtures import VULNERABILITY

from .github_action_test_cases import (
    ALLOW_HASH_DRIFT,
    action_advisory,
    drifted_pin,
    patch_the_scan,
    scanned_workflow,
)

# An advisory naming the versions of tj-actions/changed-files from 45.0.0 up to 46.0.1.
_CHANGED_FILES_ADVISORY: Final[dict[str, JSON]] = action_advisory(
    "tj-actions/changed-files", {"introduced": "45.0.0"}, {"fixed": "46.0.1"}
)


@patch("update_time.references.git_ref.get_latest_version", autospec=True)
# GitHub does not list any tags, so a reference keeps the version its tag names.
@patch_get_response([])
@patch_the_scan
class UpdateGitHubActionsTest(GitHubProjectMixin, LoggingTestCase):
    """Unit tests for the GitHub Actions updater, with the GitHub source's getters patched."""

    def test_multiple_files(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that actions are updated in every file the walk finds, not just in the first."""
        mock_get_latest_version.return_value = github_version("1.1")
        workflow_yml = mock_path(f"uses: action/action@{COMMIT_SHA1} # v1.0\n")
        composite_action_yaml = mock_path(f"uses: action/action@{COMMIT_SHA1} # v1.0\n")
        walk = [workflow_yml, composite_action_yaml]
        with patch("update_time.updaters.update_github_action.glob_for", return_value=walk):
            _update_github_actions()
        mock_glob.assert_not_called()
        workflow_yml.write_text.assert_called_with(f"uses: action/action@{COMMIT_SHA2} # v1.1\n")
        composite_action_yaml.write_text.assert_called_with(f"uses: action/action@{COMMIT_SHA2} # v1.1\n")
        self.assert_path_logged(composite_action_yaml)
        self.assert_last_new_version_logged(
            "action/action", "1.1", Location(composite_action_yaml, 1), Logger._SUPPRESSING_CHANGELOG
        )
        self.assert_no_warnings_logged()

    def test_file_without_actions(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that YAML files without actions are left untouched."""
        dependabot_yml = scanned_workflow(mock_glob, "version: 2\n")
        mock_get_latest_version.assert_not_called()
        self.assert_file_left_as_it_is(dependabot_yml)

    def test_vulnerable_action_warned(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an action is warned about when an advisory names the version the run updates it to."""
        mock_get_latest_version.return_value = github_version("45.0.0")
        with osv(_CHANGED_FILES_ADVISORY):
            workflow_yml = scanned_workflow(mock_glob, f"uses: tj-actions/changed-files@{COMMIT_SHA1} # v44.0.0\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: tj-actions/changed-files@{COMMIT_SHA2} # v45.0.0\n")
        self.assert_changed_files_warned_about(workflow_yml, "45.0.0")

    def assert_changed_files_warned_about(self, workflow_yml: Mock, version: str) -> None:
        """Assert that the workflow's tj-actions/changed-files was warned about at the version."""
        location = Location(workflow_yml, 1)
        self.assert_vulnerable_dependency_logged("tj-actions/changed-files", version, VULNERABILITY, location)

    @kills.replace(
        _checked_version,
        "version_at_tag(reference.dependency, reference.current_version)",
        "reference.current_version",
        case="a version tag",
    )
    @kills.replace(
        _checked_version, "LookedUp(tagged.version_string)", "LookedUp(reference.current_version)", case="a commit SHA"
    )
    @patch_github(releases=[], tags=[github_tag_json("v45", COMMIT_SHA1), github_tag_json("v45.0.1", COMMIT_SHA1)])
    def test_held_back_action_is_checked_at_the_highest_version_tag_at_its_commit(
        self, mock_glob: Mock, mock_get_latest_version: Mock
    ):
        """Test that an action whose update a marker holds back is checked at the highest version tag at its commit."""
        mock_get_latest_version.return_value = github_version("46.0.1")
        for case, ref in {"a version tag": "v45", "a commit SHA": f"{COMMIT_SHA1} # v45"}.items():
            with self.subTest(case), osv(_CHANGED_FILES_ADVISORY):
                workflow_yml = scanned_workflow(
                    mock_glob, f"uses: tj-actions/changed-files@{ref}  # update-time: ignore[update]\n"
                )
                workflow_yml.write_text.assert_not_called()
                self.assert_changed_files_warned_about(workflow_yml, "45.0.1")

    def test_action_in_a_subdirectory_is_looked_up_as_its_repository(
        self, mock_glob: Mock, mock_get_latest_version: Mock
    ):
        """Test that an action in a subdirectory is looked up by its repository, and warned about as written."""
        mock_get_latest_version.return_value = DependencyVersion(version="3.28.0", sha=COMMIT_SHA1)
        with osv(action_advisory("github/codeql-action", {"introduced": "0"})) as mock_post:
            workflow_yml = scanned_workflow(mock_glob, f"uses: github/codeql-action/init@{COMMIT_SHA1} # v3.28.0\n")
        location = Location(workflow_yml, 1)
        self.assert_vulnerable_dependency_logged("github/codeql-action/init", "3.28.0", VULNERABILITY, location)
        query = {"package": osv_action_package("github/codeql-action")}
        mock_post.assert_any_call(OSV_BATCH_URL, timeout=ANY, json={"queries": [query]})

    def test_pinned_action_up_to_date(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an already pinned action that is up to date is left unchanged."""
        mock_get_latest_version.return_value = DependencyVersion(version="1.0", sha=COMMIT_SHA1)
        self.assert_file_left_as_it_is(scanned_workflow(mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0\n"))

    def test_moved_tag_warned_not_repinned(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a pinned action whose tag now points at another commit is warned about, not silently re-pinned."""
        mock_get_latest_version.return_value = DependencyVersion(version="1.0", sha=COMMIT_SHA2)
        workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0\n")
        workflow_yml.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(workflow_yml))
        self.assert_no_new_version_logged()

    @staticmethod
    def drifted(workflow_yml: Mock) -> DriftedPin:
        """Return the drifted pin the moved `action/action` version tag these tests use produces."""
        return drifted_pin(workflow_yml, "action/action", "1.0", kind=DriftKind.TAG)

    @patch_github(releases=[], tags=[], commit=github_commits_json(COMMIT_SHA2, date=PAST_COOLDOWN_DATE))
    def test_allow_hash_drift_marker_adopts_moved_tag(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an `allow[hash-drift]` marker re-pins a moved tag to its new commit, dated by that commit's SHA."""
        mock_get_latest_version.return_value = github_version("1.0")
        marker = f"  # update-time: {ALLOW_HASH_DRIFT}"
        workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0{marker}\n")
        workflow_yml.write_text.assert_called_once_with(f"uses: action/action@{COMMIT_SHA2} # v1.0{marker}\n")
        self.assertEqual(github_requests("commits"), [commits_url("action/action", COMMIT_SHA2)])
        self.assert_adopted_drift_logged(self.drifted(workflow_yml), ALLOW_HASH_DRIFT)
        self.assert_no_warnings_logged()

    def test_stale_action_warned(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an action whose newest release is old is warned about, even when it is up to date."""
        self.get_project.return_value = Project(newest=Release("1.2", STALE_DATE))
        mock_get_latest_version.return_value = DependencyVersion(version="1.0", sha=COMMIT_SHA1)
        workflow_yml = scanned_workflow(mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0\n")
        workflow_yml.write_text.assert_not_called()
        self.assert_stale_dependency_logged("action/action", "1.2", Location(workflow_yml, 1))

    def test_pin_unpinned_action(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an action referenced by version tag only is pinned to a newer version, logged with its changes."""
        changes = Changes("Fixed a bug", markdown=False, url="")
        mock_get_latest_version.return_value = github_version("4.1.1", changes=changes)
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@v4\n")
        workflow_yml.write_text.assert_called_with(f"uses: actions/checkout@{COMMIT_SHA2} # v4.1.1\n")
        self.assert_resolved(mock_get_latest_version)
        self.assert_path_logged(workflow_yml)
        self.assert_new_version_logged("actions/checkout", "4.1.1", Location(workflow_yml, 1), changes=changes)
        self.assert_no_warnings_logged()

    @staticmethod
    def assert_resolved(
        mock_get_latest_version: Mock, version: str = "v4", version_bound: VersionBound = NO_BOUND
    ) -> None:
        """Assert the source was asked once about `actions/checkout` at the version, under the bound the marker sets."""
        mock_get_latest_version.assert_called_once_with(
            PinnedDependency("actions/checkout", version), version_bound, COOLDOWN.default
        )

    def test_pin_unpinned_action_already_at_latest(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an unpinned action already at the latest release is still pinned to that release's commit SHA."""
        mock_get_latest_version.return_value = github_version("4.1.1")
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@v4.1.1\n")
        workflow_yml.write_text.assert_called_with(f"uses: actions/checkout@{COMMIT_SHA2} # v4.1.1\n")
        self.assert_resolved(mock_get_latest_version, "v4.1.1")
        self.assert_path_logged(workflow_yml)
        self.assert_pinned_logged("actions/checkout", "4.1.1", COMMIT_SHA2, Location(workflow_yml, 1))
        self.assert_no_warnings_logged()

    def test_allow_update_bound_passes_bound_and_pins(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an `allow[update<…>]` marker passes the bound to the source and pins the bounded release."""
        mock_get_latest_version.return_value = github_version("4.2.0")
        workflow_yml = scanned_workflow(mock_glob, "uses: actions/checkout@v4  # update-time: allow[update<5]\n")
        workflow_yml.write_text.assert_called_with(
            f"uses: actions/checkout@{COMMIT_SHA2} # v4.2.0  # update-time: allow[update<5]\n"
        )
        self.assert_resolved(mock_get_latest_version, "v4", bound(Verb.ALLOW, "update<5"))
        self.assert_new_version_logged("actions/checkout", "4.2.0", Location(workflow_yml, 1))
        self.assert_no_warnings_logged()  # a `<5` bound on a v4 pin is live, so no redundancy warning

    def test_a_level_passes_its_bound_and_pins(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a `set[max-update-level=minor]` marker passes the bound of its level to the source."""
        mock_get_latest_version.return_value = github_version("4.2.0")
        marker = "# update-time: set[max-update-level=minor]"
        workflow_yml = scanned_workflow(mock_glob, f"uses: actions/checkout@v4  {marker}\n")
        workflow_yml.write_text.assert_called_with(f"uses: actions/checkout@{COMMIT_SHA2} # v4.2.0  {marker}\n")
        self.assert_resolved(mock_get_latest_version, "v4", level_bound(UpdateLevel.MINOR))
        self.assert_new_version_logged("actions/checkout", "4.2.0", Location(workflow_yml, 1))
        self.assert_no_warnings_logged()  # a level on a v4 pin is live, so it is not warned about

    def test_preceding_ignore_marker_leaves_action_untouched(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a standalone `# update-time: ignore[update]` comment holds back the action on the line below it."""
        mock_get_latest_version.return_value = github_version("1.1")
        workflow_yml = scanned_workflow(
            mock_glob, f"# update-time: ignore[update]\nuses: action/action@{COMMIT_SHA1} # v1.0\n"
        )
        workflow_yml.write_text.assert_not_called()
        self.assert_ignored_logged("action/action", Location(workflow_yml, 2))
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    def test_ignore_update_marker_skips_repin_but_still_checks_staleness(self, mock_glob: Mock, mock_latest: Mock):
        """Test that `ignore[update]` leaves the action's pin unchanged but still warns when it is stale."""
        self.get_project.return_value = Project(newest=Release("1.2", STALE_DATE))
        mock_latest.return_value = DependencyVersion(version="1.1", sha=COMMIT_SHA2)
        workflow_yml = scanned_workflow(
            mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0  # update-time: ignore[update]\n"
        )
        workflow_yml.write_text.assert_not_called()  # the pin is held back
        location = Location(workflow_yml, 1)
        self.assert_stale_dependency_logged("action/action", "1.2", location)  # but staleness is still checked
        self.assert_ignored_logged("action/action", location)

    def test_stale_after_zero_repins_but_skips_staleness(self, mock_glob: Mock, mock_latest: Mock):
        """Test that `set[stale-after=0]` repins the action but skips the staleness check even for an old release."""
        self.get_project.return_value = Project(newest=Release("1.2", STALE_DATE))
        mock_latest.return_value = github_version("1.1")
        workflow_yml = scanned_workflow(
            mock_glob, f"uses: action/action@{COMMIT_SHA1} # v1.0  # update-time: set[stale-after=0]\n"
        )
        workflow_yml.write_text.assert_called_once_with(
            f"uses: action/action@{COMMIT_SHA2} # v1.1  # update-time: set[stale-after=0]\n"
        )
        self.assert_new_version_logged("action/action", "1.1", Location(workflow_yml, 1))
        self.assert_no_warnings_logged()  # staleness skipped despite the old release

    def test_unpinned_action_without_sha_is_left_alone(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an unpinned action is not changed when no commit SHA is available to pin it to."""
        mock_get_latest_version.return_value = DependencyVersion(version="4")
        self.assert_file_left_as_it_is(scanned_workflow(mock_glob, "uses: actions/checkout@v4\n"))

    @patch("update_time.references.git_ref.project")
    def test_a_local_action_is_passed_over(self, mock_project: Mock, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an action in the repository itself names no GitHub repository, so none is asked about."""
        scanned_workflow(mock_glob, "uses: ./.github/actions/build\n").write_text.assert_not_called()
        mock_project.assert_not_called()
        mock_get_latest_version.assert_not_called()
        self.assert_no_warnings_logged()
