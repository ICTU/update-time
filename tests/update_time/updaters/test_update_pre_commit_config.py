"""Unit tests for the pre-commit config update script."""

from unittest.mock import Mock, call, patch

from mutation_time.mutation import kills
from update_time.domain.archival import Archival, ArchivedSubject
from update_time.domain.bound import NO_BOUND, UpdateLevel, Verb, VersionBound, level_bound
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency import (
    DependencyVersion,
    PinnedDependency,
)
from update_time.domain.project import Project
from update_time.domain.redundancy import Cause
from update_time.domain.reference import DriftedPin, DriftKind
from update_time.domain.release import Release
from update_time.manifests import pre_commit_config
from update_time.primitives import digest
from update_time.primitives.location import Location
from update_time.references.git_ref import PinUpdater
from update_time.sources.github.refs import _named_commit
from update_time.updaters.update_pre_commit_config import _update_pre_commit_configs

from tests.http_mocks import patch_get_response
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.domain_objects import bound
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, PAST_COOLDOWN_DATE, STALE_DATE
from tests.update_time.sources.github_answers import (
    GitHubProjectMixin,
    full_commit_sha,
    github_commits_json,
    github_release_json,
    github_requests,
    github_tag_json,
    github_version,
    patch_github,
    patch_github_untagged,
)

from .scanning import discovered_file


# GitHub does not list any tags, so a reference keeps the version its tag names.
@patch_get_response([])
@patch("update_time.references.git_ref.get_latest_version", autospec=True)
@patch("pathlib.Path.glob")
class UpdatePreCommitConfigsTest(GitHubProjectMixin, LoggingTestCase):
    """Unit tests for the update pre-commit configs function."""

    HOOK = "pre-commit/pre-commit-hooks"

    def test_pin_unpinned_tag(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev given as a version tag only is pinned to the commit SHA of a newer version."""
        mock_get_latest_version.return_value = github_version("4.6.0")
        config_file = _scanned_config(mock_glob, config("rev: v4.5.0\n"))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: v4.6.0\n"))
        self.assert_resolved(mock_get_latest_version)
        self.assert_path_logged(config_file)
        self.assert_new_version_logged(self.HOOK, "4.6.0", Location(config_file, 3))
        self.assert_no_warnings_logged()

    def assert_resolved(
        self, mock_get_latest_version: Mock, rev: str = "v4.5.0", version_bound: VersionBound = NO_BOUND
    ) -> None:
        """Assert the source was asked once about the hook repository at the rev, under the bound the marker sets."""
        mock_get_latest_version.assert_called_once_with(
            PinnedDependency(self.HOOK, rev), version_bound, COOLDOWN.default
        )

    def test_pin_unpinned_tag_already_at_latest(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an unpinned tag already at the latest version is still pinned to that version's commit SHA."""
        mock_get_latest_version.return_value = github_version("4.5.0")
        config_file = _scanned_config(mock_glob, config("rev: v4.5.0\n"))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: v4.5.0\n"))
        self.assert_pinned_logged(self.HOOK, "4.5.0", COMMIT_SHA2, Location(config_file, 3))
        self.assert_no_warnings_logged()

    def test_frozen_comment_names_the_tag_as_the_repository_spells_it(
        self, mock_glob: Mock, mock_get_latest_version: Mock
    ):
        """Test that a rev is frozen with the tag as the repository spells it, whatever the rev's own spelling."""
        mock_get_latest_version.return_value = github_version("24.1.0")
        config_file = _scanned_config(mock_glob, config("rev: 22.10.0\n"))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: v24.1.0\n"))
        self.assert_resolved(mock_get_latest_version, "22.10.0")
        self.assert_new_version_logged(self.HOOK, "24.1.0", Location(config_file, 3))

    def test_pin_quoted_tag(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a quoted rev tag is pinned, dropping the quotes like pre-commit's own freeze does."""
        mock_get_latest_version.return_value = github_version("4.5.0")
        config_file = _scanned_config(mock_glob, config('rev: "v4.5.0"\n'))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: v4.5.0\n"))
        self.assert_resolved(mock_get_latest_version)

    def test_bump_frozen_rev(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev already pinned to a SHA with a frozen comment is bumped to the latest version's SHA."""
        mock_get_latest_version.return_value = github_version("4.6.0")
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0\n"))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: v4.6.0\n"))
        self.assert_resolved(mock_get_latest_version)
        self.assert_new_version_logged(self.HOOK, "4.6.0", Location(config_file, 3))
        self.assert_no_warnings_logged()

    def test_frozen_rev_up_to_date(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a frozen rev that is already up to date is left unchanged."""
        mock_get_latest_version.return_value = DependencyVersion(version="4.5.0", sha=COMMIT_SHA1)
        _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0\n")).write_text.assert_not_called()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    def test_moved_tag_warned_not_refrozen(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a frozen rev whose tag now points at another commit is warned about, not silently re-frozen."""
        mock_get_latest_version.return_value = DependencyVersion(version="4.5.0", sha=COMMIT_SHA2)
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0\n"))
        config_file.write_text.assert_not_called()
        self.assert_drift_logged(self.drifted(config_file))
        self.assert_no_new_version_logged()

    def drifted(self, config_file: Mock, version: str = "4.5.0", kind: DriftKind = DriftKind.TAG) -> DriftedPin:
        """Return the drifted pin the moved tag or branch of the hook repository these tests use produces."""
        return DriftedPin(self.HOOK, version, Location(config_file, 3), COMMIT_SHA1, kind=kind, new_sha=COMMIT_SHA2)

    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_moved_branch_warned_not_refrozen(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev frozen to a branch that now points at another commit is warned about, not re-frozen."""
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: main\n"))
        config_file.write_text.assert_not_called()
        mock_get_latest_version.assert_not_called()
        self.assert_drift_logged(self.drifted(config_file, "main", kind=DriftKind.BRANCH))

    @patch_github(
        releases=[],
        tags=[github_tag_json("v6.0.0", COMMIT_SHA2)],
        commit=github_commits_json(COMMIT_SHA2, date=PAST_COOLDOWN_DATE),
    )
    def test_moved_branch_kept_floating_is_refrozen_as_the_branch(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev kept floating and opted into hash drift is re-frozen as the branch, past a version tag."""
        marker = "  # update-time: allow[floating-pin, hash-drift]"
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: main{marker}\n"))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: main{marker}\n"))
        mock_get_latest_version.assert_not_called()
        self.assert_adopted_drift_logged(self.drifted(config_file, "main", kind=DriftKind.BRANCH), "allow[hash-drift]")
        self.assert_no_warnings_logged()

    @patch_github(commit=github_commits_json(COMMIT_SHA2, date=PAST_COOLDOWN_DATE))
    def test_allow_hash_drift_marker_adopts_moved_tag(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev opted into hash drift is re-frozen to the tag's new commit, leaving its comments intact."""
        mock_get_latest_version.return_value = github_version("4.5.0")
        marker = "  # update-time: allow[hash-drift]"
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0{marker}\n"))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: v4.5.0{marker}\n"))
        self.assert_adopted_drift_logged(self.drifted(config_file), "allow[hash-drift]")
        self.assert_no_warnings_logged()

    def test_a_config_without_a_github_hook_rev_is_left_alone(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a config whose repositories do not carry a rev to look up on GitHub is left untouched."""
        cases = {
            "a local repository": "repos:\n  - repo: local\n    hooks:\n      - id: my-hook\n",
            "a repository outside GitHub": "repos:\n  - repo: https://gitlab.com/owner/repo\n    rev: v1.0.0\n",
            "a rev before any repository": "rev: v4.5.0\n",
            "no repositories": "repos: []\n",
        }
        for case, contents in cases.items():
            with self.subTest(case):
                _scanned_config(mock_glob, contents).write_text.assert_not_called()
                mock_get_latest_version.assert_not_called()
                self.assert_no_new_version_logged()
                self.assert_no_warnings_logged()

    def test_ssh_repo_is_updated(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a hook repository given as an ssh URL is updated."""
        mock_get_latest_version.return_value = github_version("4.6.0")
        repo = f"repos:\n  - repo: ssh://git@github.com/{self.HOOK}\n"
        config_file = _scanned_config(mock_glob, f"{repo}    rev: v4.5.0\n")
        config_file.write_text.assert_called_once_with(f"{repo}    rev: {COMMIT_SHA2}  # frozen: v4.6.0\n")
        self.assert_resolved(mock_get_latest_version)
        self.assert_new_version_logged(self.HOOK, "4.6.0", Location(config_file, 3))
        self.assert_no_warnings_logged()

    @kills.replace(
        pre_commit_config,
        """(?P<quote>['"]?)(?P<repo>[^\\s'"]+)(?P=quote)""",
        """(?P<repo>\\S+)""",
        "a quoted repository URL keeps its quotes, so it does not name a GitHub repository and its hook stays",
        case="'",
    )
    @kills.replace(
        pre_commit_config,
        """(?P<quote>['"]?)(?P<repo>""",
        """(?P<quote>[']?)(?P<repo>""",
        "a repository URL in double quotes keeps its quotes, so its hook stays",
        case='"',
    )
    @kills.replace(
        pre_commit_config,
        """(?P<quote>['"]?)(?P<repo>""",
        """(?P<quote>["]?)(?P<repo>""",
        "a repository URL in single quotes keeps its quotes, so its hook stays",
        case="'",
    )
    def test_quoted_repo_is_updated(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a hook repository whose URL the config quotes is updated, whichever quote it uses."""
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                mock_get_latest_version.reset_mock()
                mock_get_latest_version.return_value = github_version("4.6.0")
                repo = f"repos:\n  - repo: {quote}https://github.com/{self.HOOK}{quote}\n"
                config_file = _scanned_config(mock_glob, f"{repo}    rev: v4.5.0\n")
                config_file.write_text.assert_called_once_with(f"{repo}    rev: {COMMIT_SHA2}  # frozen: v4.6.0\n")
                self.assert_resolved(mock_get_latest_version)

    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_stale_branch_rev_warned(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev naming a branch is warned about when its repository's newest release is old."""
        self.get_project.return_value = Project(newest=Release("4.5.0", STALE_DATE))
        config_file = _scanned_config(mock_glob, config("rev: main\n"))
        mock_get_latest_version.assert_not_called()  # A branch names no version to resolve an update for.
        self.assert_stale_dependency_logged(self.HOOK, "4.5.0", Location(config_file, 3))

    @kills.append(
        digest,
        'SHORT_COMMIT_SHA: Final[str] = rf"',
        "(?=[0-9]*[a-f])",
        "a short commit SHA of digits alone is resolved as a version and never pinned",
        case="1234567 → full SHA",
    )
    @kills.replace(
        PinUpdater._unversioned_pin,
        'return replace(pin, version="")',
        "return pin",
        "a short commit SHA pinned to its full SHA gets a frozen comment naming the short SHA",
        case="1234567 → full SHA",
    )
    @kills.replace(
        _named_commit,
        "tag_name=tagged.tag_name",
        "tag_name=tagged.version_string",
        "a branch frozen at a version tag gets a frozen comment naming the version rather than the tag",
        case="main → v6.0.0",
    )
    def test_branch_or_short_sha_rev_is_frozen_to_its_commit(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a short SHA is frozen as its full SHA, and a branch as the version tag at its commit."""
        cases = {
            "1234567 → full SHA": ("1234567", [], full_commit_sha("1234567"), full_commit_sha("1234567")),
            "main → v6.0.0": (
                "main",
                [github_tag_json("v6.0.0", COMMIT_SHA2)],
                COMMIT_SHA2,
                f"{COMMIT_SHA2}  # frozen: v6.0.0",
            ),
        }
        mock_get_latest_version.return_value = DependencyVersion("0")  # A rev read as a version does not get pinned
        for case, (rev, tags, sha, pinned) in cases.items():
            with self.subTest(case), patch_github(releases=[], tags=tags, commit=github_commits_json(sha)):
                config_file = _scanned_config(mock_glob, config(f"rev: {rev}\n"))
                config_file.write_text.assert_called_once_with(config(f"rev: {pinned}\n"))
                mock_get_latest_version.assert_not_called()

    @patch_github(releases=[], tags=[github_tag_json("20240101", COMMIT_SHA1)], commit=github_commits_json(COMMIT_SHA1))
    def test_hex_rev_naming_a_tag_is_resolved_as_a_version(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev of hex digits alone is resolved as a version when it names a tag, not a commit's SHA."""
        mock_get_latest_version.return_value = DependencyVersion(
            version="20240301", sha=COMMIT_SHA2, tag_name="20240301"
        )
        config_file = _scanned_config(mock_glob, config("rev: 20240101\n"))
        config_file.write_text.assert_called_once_with(config(f"rev: {COMMIT_SHA2}  # frozen: 20240301\n"))
        self.assert_resolved(mock_get_latest_version, "20240101")

    @patch_github_untagged(github_commits_json(COMMIT_SHA2))
    def test_bare_sha_no_version_tag_names_is_left_alone(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev pinned to an untagged bare commit SHA is not rewritten, its commit unasked."""
        _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}\n")).write_text.assert_not_called()
        mock_get_latest_version.assert_not_called()
        self.assertEqual(github_requests("commits"), [])
        self.get_project.assert_called_once_with(self.HOOK)
        self.assert_no_warnings_logged()

    @kills.force_false(
        PinUpdater._reference_named_by_its_version_tag,
        "bool(rest) and not opens_with_a_marker(rest)",
        "a commit SHA commented by hand is named by its version tag and updated",
    )
    @patch_github(releases=[], tags=[github_tag_json("v4.5.0", COMMIT_SHA1)])
    def test_bare_sha_with_a_comment_of_its_own_is_left_alone(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a rev pinned to a commit SHA and commented by hand is not rewritten, though a tag names it."""
        mock_get_latest_version.return_value = github_version("4.6.0")
        _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # pinned by hand\n")).write_text.assert_not_called()
        mock_get_latest_version.assert_not_called()

    @kills.delete(
        PinUpdater._reference_named_by_its_version_tag,
        " or reference.marker.ignores(Scope.UPDATE)",
        "the source resolves a held-back bare commit SHA as its tagged version",
    )
    @patch_github(
        releases=[github_release_json("v4.5.0", published_at=PAST_COOLDOWN_DATE)],
        tags=[github_tag_json("v4.5.0", COMMIT_SHA1)],
    )
    def test_ignore_update_holds_a_bare_commit_sha_back(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that `ignore[update]` keeps a bare commit SHA a version tag names without a frozen comment."""
        mock_get_latest_version.return_value = github_version("4.6.0")
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # update-time: ignore[update]\n"))
        config_file.write_text.assert_not_called()
        mock_get_latest_version.assert_not_called()
        self.assert_ignored_logged(self.HOOK, Location(config_file, 3), among_others=True)
        self.assert_no_warnings_logged()

    def test_no_sha_available_leaves_rev_alone(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an unpinned tag is not changed when no commit SHA is available to pin it to."""
        mock_get_latest_version.return_value = DependencyVersion(version="4.5.0")
        _scanned_config(mock_glob, config("rev: v4.5.0\n")).write_text.assert_not_called()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()

    def test_multiple_repositories(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that each hook repository is resolved and pinned against its own repo, in one file."""
        mock_get_latest_version.side_effect = [
            github_version("4.6.0"),
            DependencyVersion(version="24.1.0", sha=COMMIT_SHA2),
        ]
        content = (
            "repos:\n"
            "  - repo: https://github.com/pre-commit/pre-commit-hooks\n    rev: v4.5.0\n"
            "  - repo: https://github.com/psf/black\n    rev: 22.10.0\n"
        )
        config_file = _scanned_config(mock_glob, content)
        config_file.write_text.assert_called_once_with(
            "repos:\n"
            f"  - repo: https://github.com/pre-commit/pre-commit-hooks\n    rev: {COMMIT_SHA2}  # frozen: v4.6.0\n"
            f"  - repo: https://github.com/psf/black\n    rev: {COMMIT_SHA2}  # frozen: 24.1.0\n"
        )
        self.assertEqual(
            mock_get_latest_version.call_args_list,
            [
                call(PinnedDependency(self.HOOK, "v4.5.0"), NO_BOUND, COOLDOWN.default),
                call(PinnedDependency("psf/black", "22.10.0"), NO_BOUND, COOLDOWN.default),
            ],
        )

    def test_stale_hook_warned(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a hook whose newest version is old is warned about, even when it is up to date."""
        self.get_project.return_value = Project(newest=Release("4.7.0", STALE_DATE))
        mock_get_latest_version.return_value = DependencyVersion(version="4.5.0", sha=COMMIT_SHA1)
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0\n"))
        config_file.write_text.assert_not_called()
        self.assert_stale_dependency_logged(self.HOOK, "4.7.0", Location(config_file, 3))

    def test_archived_hook_warned(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a hook whose repository GitHub declares archived is warned about, even when it is up to date."""
        self.get_project.return_value = Project(archival=Archival(archived=True, subject=ArchivedSubject.REPOSITORY))
        mock_get_latest_version.return_value = DependencyVersion(version="4.5.0", sha=COMMIT_SHA1)
        config_file = _scanned_config(mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0\n"))
        config_file.write_text.assert_not_called()
        self.assert_archived_repository_logged(self.HOOK, Location(config_file, 3))

    def test_inline_ignore_marker(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that an inline `# update-time: ignore[update]` comment leaves the rev untouched."""
        mock_get_latest_version.return_value = DependencyVersion(version="4.6.0", sha=COMMIT_SHA2)
        config_file = _scanned_config(mock_glob, config("rev: v4.5.0  # update-time: ignore[update]\n"))
        config_file.write_text.assert_not_called()
        self.assert_ignored_logged(self.HOOK, Location(config_file, 3))
        self.assert_no_warnings_logged()

    def test_preceding_ignore_marker(self, mock_glob: Mock, mock_get_latest_version: Mock):
        """Test that a standalone `# update-time: ignore[update]` comment holds back the rev on the line below it."""
        mock_get_latest_version.return_value = DependencyVersion(version="4.6.0", sha=COMMIT_SHA2)
        content = (
            "repos:\n  - repo: https://github.com/pre-commit/pre-commit-hooks\n"
            "    # update-time: ignore[update]\n    rev: v4.5.0\n"
        )
        config_file = _scanned_config(mock_glob, content)
        config_file.write_text.assert_not_called()
        self.assert_ignored_logged(self.HOOK, Location(config_file, 4))

    def test_ignore_update_marker_skips_repin_but_still_checks_staleness(self, mock_glob: Mock, mock_latest: Mock):
        """Test that `ignore[update]` leaves the rev unchanged but still warns when the hook is stale."""
        self.get_project.return_value = Project(newest=Release("4.7.0", STALE_DATE))
        mock_latest.return_value = DependencyVersion(version="4.6.0", sha=COMMIT_SHA2)
        config_file = _scanned_config(
            mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0  # update-time: ignore[update]\n")
        )
        config_file.write_text.assert_not_called()
        location = Location(config_file, 3)
        self.assert_stale_dependency_logged(self.HOOK, "4.7.0", location)
        self.assert_ignored_logged(self.HOOK, location)

    def test_stale_after_zero_repins_but_skips_staleness(self, mock_glob: Mock, mock_latest: Mock):
        """Test that `set[stale-after=0]` bumps the rev but skips the staleness check even for an old release."""
        self.get_project.return_value = Project(newest=Release("4.7.0", STALE_DATE))
        mock_latest.return_value = github_version("4.6.0")
        config_file = _scanned_config(
            mock_glob, config(f"rev: {COMMIT_SHA1}  # frozen: v4.5.0  # update-time: set[stale-after=0]\n")
        )
        config_file.write_text.assert_called_once_with(
            config(f"rev: {COMMIT_SHA2}  # frozen: v4.6.0  # update-time: set[stale-after=0]\n")
        )
        self.assert_new_version_logged(self.HOOK, "4.6.0", Location(config_file, 3))
        self.assert_no_warnings_logged()

    def test_a_bound_is_passed_to_the_source_and_the_bounded_release_pinned(
        self, mock_glob: Mock, mock_get_latest_version: Mock
    ):
        """Test that a specifier bound or a level is passed to the source, and the release it bounds is pinned."""
        mock_get_latest_version.return_value = github_version("4.6.0")
        for case, (directive, version_bound) in {
            "a specifier bound": ("allow[update<5]", bound(Verb.ALLOW, "update<5")),
            "a level": ("set[max-update-level=minor]", level_bound(UpdateLevel.MINOR)),
        }.items():
            with self.subTest(case):
                mock_get_latest_version.reset_mock()
                config_file = _scanned_config(mock_glob, config(f"rev: v4.5.0  # update-time: {directive}\n"))
                expected = config(f"rev: {COMMIT_SHA2}  # frozen: v4.6.0  # update-time: {directive}\n")
                config_file.write_text.assert_called_once_with(expected)
                self.assert_resolved(mock_get_latest_version, "v4.5.0", version_bound)
                self.assert_new_version_logged(self.HOOK, "4.6.0", Location(config_file, 3))
                self.assert_no_warnings_logged()


def _scanned_config(mock_glob: Mock, contents: str) -> Mock:
    """Run the updater on a pre-commit config holding the contents, and return that config."""
    config_file = discovered_file(mock_glob, contents)
    _update_pre_commit_configs()
    return config_file


def config(rev_block: str) -> str:
    """Return a pre-commit config with a single GitHub-hosted hook repository carrying the given rev block."""
    hooks = "hooks:\n      - id: trailing-whitespace\n"
    return f"repos:\n  - repo: https://github.com/pre-commit/pre-commit-hooks\n    {rev_block}    {hooks}"


@patch("pathlib.Path.glob")
class UpdatePreCommitConfigsThroughTheSourceTest(LoggingTestCase):
    """Unit tests for the pre-commit config updater, resolving versions through the GitHub source itself."""

    @kills.delete(
        PinUpdater._report_redundant_directives,
        "self.source.reports_vulnerabilities(reference.pinned) and ",
        "a `set[vulnerability-level=none]` on a pre-commit hook naming a branch is reported twice",
    )
    @patch_github(releases=[github_release_json("v1.1")], tags=[], commit=github_commits_json(COMMIT_SHA2))
    def test_vulnerability_level_none_marker_on_a_branch_is_reported_as_redundant_once(self, mock_glob: Mock):
        """Test that `set[vulnerability-level=none]` on a pre-commit hook naming a branch is reported once."""
        config_file = _scanned_config(mock_glob, config("rev: main  # update-time: set[vulnerability-level=none]\n"))
        self.assert_redundant_directive_logged(
            Cause.NO_VULNERABILITY_REPORTS,
            "pre-commit/pre-commit-hooks",
            Location(config_file, 3),
            "set[vulnerability-level=none]",
        )
