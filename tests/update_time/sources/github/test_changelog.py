"""Unit tests for the module reading a version's changes from GitHub."""

import unittest
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

import requests

from mutation_time.mutation import kills
from update_time.domain.github_repository import GitHubRepository
from update_time.io.log import Logger
from update_time.sources.github.changelog import (
    _changelog_file,
    _changes_from_files,
    _ContentJSON,
    _get_release,
    _list_contents,
    _list_tree,
    _package_names,
    changes_from_changelog_file,
    changes_from_release,
    github_to_raw,
    release_tags,
)
from update_time.sources.github.tags import TaggedVersion

from tests.http_mocks import mock_response, patch_get, patch_get_response, requested_urls, respond_per_url
from tests.update_time.base_test_cases import CacheClearingTestCase, LoggingTestCase
from tests.update_time.io.log_messages import message_of
from tests.update_time.sources.github_answers import (
    contents_entry,
    contents_json,
    contents_url,
    file_url,
    github_release_json,
    markdown_changelog,
    markdown_changes,
    page_url,
    releases_url,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from unittest.mock import Mock


class GitHubURLtoRawTest(unittest.TestCase):
    """Unit tests for the GitHub URL to raw URL function."""

    def test_non_github_url(self):
        """Test that non-GitHub URLs are unchanged."""
        non_github_url = "https://notgithub.com/blob/example.md"
        self.assertEqual(github_to_raw(non_github_url), non_github_url)

    def test_github_url_with_blob(self):
        """Test that a GitHub blob URL is rewritten to its raw URL, dropping the `/blob` segment."""
        github_url = "https://github.com/user/repo/blob/example.md"
        self.assertEqual(github_to_raw(github_url), "https://raw.githubusercontent.com/user/repo/example.md")

    def test_github_url_without_blob(self):
        """Test that a GitHub URL without a `/blob` segment is rewritten to its raw URL."""
        github_url = "https://github.com/user/repo/example.md"
        self.assertEqual(github_to_raw(github_url), "https://raw.githubusercontent.com/user/repo/example.md")


class GetReleaseTest(LoggingTestCase):
    """Unit tests for getting a release matching a specific package and version."""

    @patch_get_response(
        [
            github_release_json("puppeteer-core-v25.0.4", body="Changelog"),
            github_release_json("selenium-4.47.0", body="Changelog"),
            github_release_json("astro@7.1.4", body="Changelog"),
            github_release_json("pyproject-fmt/2.28.2", body="Changelog"),
        ]
    )
    def test_monorepo_tag_match(self):
        """Test finding a release in a monorepo, however its tags join the package name and the version."""
        cases = [
            ("puppeteer-core", "25.0.4", "puppeteer-core-v25.0.4"),
            ("selenium", "4.47.0", "selenium-4.47.0"),
            ("astro", "7.1.4", "astro@7.1.4"),
            ("pyproject-fmt", "2.28.2", "pyproject-fmt/2.28.2"),
        ]
        self.assert_releases("monorepo tagging per package", cases)

    def assert_releases(self, repository: str, cases: list[tuple[str, str, str]]) -> None:
        """Assert that each case's package and version resolve, in the repository, to the release its tag names."""
        for package, version, tag in cases:
            with self.subTest(tag=tag):
                self.assert_release(
                    _get_release(GitHubRepository("owner", repository), release_tags(package, version)),
                    tag,
                    "Changelog",
                )

    def assert_release(self, release: TaggedVersion | None, tag_name: str, body: str = "") -> None:
        """Assert that the release found is the one the tag names, carrying the changes it was published with."""
        self.assertEqual(cast("TaggedVersion", release).tag_name, tag_name)
        self.assertEqual(cast("TaggedVersion", release).body, body)

    @kills.append(
        release_tags,
        'for name in names for joiner in ("-v", "-", "@", "/")',
        ' if name == package or joiner != "/"',
        "a monorepo joining the unscoped name and the version with a slash has no changelog reported",
        raises="AttributeError: 'NoneType' object has no attribute 'tag_name'",
        case="gizmo/7.0.0",
    )
    @patch_get_response(
        [
            github_release_json("plugin-rsc@0.5.34"),
            github_release_json("plugin-react@6.1.1", body="Changelog"),
            github_release_json("widget-v1.2.3", body="Changelog"),
            github_release_json("gadget-4.5.6", body="Changelog"),
            github_release_json("gizmo/7.0.0", body="Changelog"),
        ]
    )
    def test_scoped_tag_without_its_scope_match(self):
        """Test finding a scoped npm package's release where the monorepo joins its unscoped name and version by `/`."""
        self.assert_releases("monorepo tagging without the scope", [("@scope/gizmo", "7.0.0", "gizmo/7.0.0")])

    @kills.replace(
        _package_names,
        "[package, unscoped]",
        "[unscoped, package]",
        "a repository tagging one version both with and without the scope has the wrong release reported for it",
    )
    @patch_get_response(
        [
            github_release_json("react@11.14.0", body="Unscoped"),
            github_release_json("@emotion/react@11.14.0", body="Scoped"),
        ]
    )
    def test_scoped_tag_takes_precedence(self):
        """Test that the tag carrying the scope wins over the one spelling the same version without it."""
        release = _get_release(GitHubRepository("emotion-js", "emotion"), release_tags("@emotion/react", "11.14.0"))
        self.assert_release(release, "@emotion/react@11.14.0", "Scoped")

    @patch_get_response(
        [
            github_release_json("v6.1.1", body="Version only"),
            github_release_json("plugin-react@6.1.1", body="Changelog"),
            github_release_json("v2.28.2", body="Version only"),
            github_release_json("pyproject-fmt/2.28.2", body="Changelog"),
        ]
    )
    def test_package_tag_takes_precedence(self):
        """Test that a tag naming the package wins over the tag naming the same version alone."""
        cases = [
            ("@vitejs/plugin-react", "6.1.1", "plugin-react@6.1.1"),
            ("pyproject-fmt", "2.28.2", "pyproject-fmt/2.28.2"),
        ]
        self.assert_releases("monorepo tagging the version too", cases)

    @kills.replace(
        release_tags,
        '"-v", "-"',
        '"-", "-v"',
        "a repository spelling one version's tag both ways has the wrong release reported for it",
    )
    @patch_get_response(
        [
            github_release_json("25.0.4"),
            github_release_json("v25.0.4"),
            github_release_json("puppeteer-core-25.0.4"),
            github_release_json("puppeteer-core-v25.0.4"),
        ]
    )
    def test_monorepo_tag_takes_precedence(self):
        """Test that the package-prefixed tag with a v wins over the other spellings of the same version."""
        self.assert_release(
            _get_release(GitHubRepository("puppeteer", "monorepo"), release_tags("puppeteer-core", "25.0.4")),
            "puppeteer-core-v25.0.4",
        )

    @patch_get_response(
        [github_release_json("v1.2.3", body="Changelog"), github_release_json("4.5.6", body="Changelog")]
    )
    def test_version_tag_match(self):
        """Test finding a release whose tag names the version alone, with or without a `v` prefix."""
        self.assert_releases("repo tagging the version alone", [("any", "1.2.3", "v1.2.3"), ("any", "4.5.6", "4.5.6")])

    @patch_get_response([github_release_json("v1.0")])
    def test_no_matching_tag(self):
        """Test that None is returned when no tag matches the requested version."""
        self.assertIsNone(
            _get_release(GitHubRepository("owner", "repo with non matching tag"), release_tags("any", "1.1"))
        )

    @patch_get()
    def test_repo_without_releases(self, mock_get: Mock):
        """Test that a non-OK response yields no release, and is reported as a failed fetch."""
        mock_get.return_value = mock_response([], ok=False)
        self.assertIsNone(
            _get_release(GitHubRepository("owner", "repo without releases for get_release"), release_tags("any", "1.0"))
        )
        self.assert_could_not_fetch_logged(mock_get().url, status=mock_get().status_code)

    @patch_get()
    def test_timeout(self, mock_get: Mock):
        """Test that a timed-out request yields no release, and is reported as a timeout."""
        mock_get.side_effect = requests.exceptions.Timeout
        self.assertIsNone(
            _get_release(GitHubRepository("owner", "repo without releases for get_release"), release_tags("any", "1.0"))
        )
        url = releases_url("owner/repo without releases for get_release")
        self.assert_logged(message_of(Logger.request_failed), url=url, failure="the request timed out")


class ChangesFromReleaseTest(CacheClearingTestCase):
    """Unit tests for getting the changelog from a GitHub release."""

    RELEASE_PAGE = "https://github.com/owner/repo/releases/tag/1.1"

    @patch_get()
    def test_no_repository(self, mock_get: Mock):
        """Test that the changes are empty, without querying GitHub, when there is no repository."""
        self.assertEqual(changes_from_release(None, "any", "1.0"), "")
        mock_get.assert_not_called()

    @patch_get_response([github_release_json("1.1", body="Changelog", html_url=RELEASE_PAGE)])
    def test_the_body_is_returned_as_markdown_linking_the_release_page(self):
        """Test that the body of the matching release is returned as Markdown, linking the release's page."""
        changes = changes_from_release(GitHubRepository("owner", "repo with changes"), "any", "1.1")
        self.assertEqual(changes, "Changelog")
        self.assertTrue(changes.markdown)
        self.assertEqual(changes.url, self.RELEASE_PAGE)

    @patch_get_response([github_release_json("9.9")])
    def test_no_matching_release(self):
        """Test that the changes are empty when no release matches the version."""
        self.assertEqual(
            changes_from_release(GitHubRepository("owner", "repo without matching release"), "any", "1.1"), ""
        )

    @kills.replace(
        TaggedVersion.from_release,
        'release.get("body")',
        'release["body"]',
        "a release GitHub answers without a body ends the run with a traceback",
        raises="KeyError: 'body'",
    )
    @patch_get_response(
        [{key: value for key, value in github_release_json("1.1", html_url=RELEASE_PAGE).items() if key != "body"}]
    )
    def test_release_without_body(self):
        """Test that the changes are empty when the release GitHub answers carries no body."""
        self.assertEqual(
            changes_from_release(GitHubRepository("owner", "repo without a release body"), "any", "1.1"), ""
        )


class ChangesFromChangelogFileTest(LoggingTestCase):
    """Unit tests for getting the changelog from a changelog file in a repository."""

    MONOREPO = GitHubRepository("org", "monorepo")
    CHANGELOG = markdown_changelog("1.1")
    CHANGES = markdown_changes("1.1")

    @kills.prepend(
        changes_from_changelog_file,
        "if directory and",
        "_list_contents(repository)\n    ",
        "a package whose own directory holds its changelog costs a listing of the repository's root as well",
    )
    @patch_get()
    def test_changelog_file_in_a_directory(self, mock_get: Mock):
        """Test that a changelog file in the package's directory supplies the changes, leaving the root unread."""
        self.create_responses(mock_get, {"packages/package": ("CHANGELOG.md",), "": ("README.md",)})
        self.assertEqual(changes_from_changelog_file(self.MONOREPO, "1.1", "packages/package"), self.CHANGES)
        self.assertNotIn(contents_url(self.MONOREPO), requested_urls(mock_get))

    def create_responses(
        self, mock_get: Mock, listings: dict[str, tuple[str, ...]], answers: Mapping[str, Mock] | None = None
    ) -> None:
        """Point the mock Session.get at a listing per directory, each giving the files that directory holds.

        Each file listed answers the changelog naming version 1.1. The answers given replace those for their URLs.
        """
        responses = {
            contents_url(self.MONOREPO, directory): mock_response(contents_json(*names))
            for directory, names in listings.items()
        }
        files = {file_url(name): mock_response(text=self.CHANGELOG) for names in listings.values() for name in names}
        respond_per_url(mock_get, responses | files | dict(answers or {}))

    @kills.replace(
        _ContentJSON,
        "git_url: str | None",
        "git_url: str",
        "a root listing holding an entry without a git URL, as GitHub's schema allows, is dropped with a warning",
    )
    @kills.delete(
        _list_tree,
        "git_url is None\n        or ",
        "a documentation directory without a git URL makes Update-time ask for the tree at `None`",
        raises="KeyError: 'None?recursive=1'",
    )
    @patch_get()
    def test_a_documentation_directory_without_a_git_url_is_passed_over(self, mock_get: Mock):
        """Test that a documentation directory GitHub lists with a null `git_url` is passed over, without a warning."""
        docs = contents_entry("docs", is_file=False) | {"git_url": None}
        respond_per_url(mock_get, {contents_url(self.MONOREPO): mock_response([docs])})
        self.assertEqual(changes_from_changelog_file(self.MONOREPO, "1.1"), "")
        self.assertEqual(requested_urls(mock_get), [contents_url(self.MONOREPO)])
        self.assert_no_warnings_logged()

    @patch_get()
    def test_directory_without_a_changelog_file(self, mock_get: Mock):
        """Test that a directory naming no changelog file leaves the repository's root to supply the changes."""
        self.create_responses(mock_get, {"packages/package": ("README.md",), "": ("CHANGELOG.md",)})
        self.assertEqual(changes_from_changelog_file(self.MONOREPO, "1.1", "packages/package"), self.CHANGES)
        self.assertIn(contents_url(self.MONOREPO, "packages/package"), requested_urls(mock_get))

    @kills.force_false(
        _changes_from_files,
        'is_file(entry["name"])',
        "a Markdown changelog in a repository's root is read as text, so its markup is shown raw",
        case="CHANGELOG.md",
    )
    @kills.force_true(
        _changes_from_files,
        'is_file(entry["name"])',
        "a changelog in a repository's root that is not Markdown is rendered as Markdown",
        case="CHANGELOG.rst",
    )
    @patch_get()
    def test_the_changes_link_the_files_page_in_the_markup_its_extension_names(self, mock_get: Mock):
        """Test that a changelog file's changes link its page, and that its extension says whether they're Markdown."""
        for name, markdown in {"CHANGELOG.md": True, "CHANGELOG.rst": False}.items():
            with self.subTest(changelog=name):
                self.create_responses(mock_get, {"": (name,)})
                changes = changes_from_changelog_file(self.MONOREPO, "1.1")
                self.assertEqual(changes, self.CHANGES)
                self.assertEqual(changes.markdown, markdown)
                self.assertEqual(changes.url, page_url(name))

    @kills.uncache(_changelog_file, "a changelog file is downloaded again for every package that falls back to it")
    @patch_get()
    def test_changelog_file_is_fetched_once(self, mock_get: Mock):
        """Test that two packages falling back to one changelog file cost a single fetch of it between them."""
        self.create_responses(mock_get, {"packages/one": (), "packages/two": (), "": ("CHANGELOG.md",)})
        self.assertEqual(changes_from_changelog_file(self.MONOREPO, "1.1", "packages/one"), self.CHANGES)
        self.assertEqual(changes_from_changelog_file(self.MONOREPO, "1.0", "packages/two"), "")
        self.assertEqual(requested_urls(mock_get).count(file_url("CHANGELOG.md")), 1)

    @kills.delete(
        _list_contents,
        "(HTTPStatus.NOT_FOUND,) if directory else ",
        "a package whose registry metadata names a directory that moved warns on every run",
        case="not served",
    )
    @kills.replace(
        _list_contents,
        "(HTTPStatus.NOT_FOUND,) if directory else ",
        "tuple(HTTPStatus) if directory else ",
        "GitHub refusing to list a package's directory goes unreported",
        case="refused",
    )
    @patch_get()
    def test_directory_that_cannot_be_listed_leaves_the_root_to_supply_the_changes(self, mock_get: Mock):
        """Test that a directory GitHub doesn't list leaves the root to supply the changes, warning only if refused."""
        cases = {  # The status GitHub answers the listing with, and whether that is a refusal
            "not served": (HTTPStatus.NOT_FOUND, False),
            "refused": (HTTPStatus.SERVICE_UNAVAILABLE, True),
        }
        for case, (status, refused) in cases.items():
            with self.subTest(case):
                unlisted = mock_response(ok=False, status_code=status, reason=status.phrase, url="https://not/listed")
                gone = contents_url(self.MONOREPO, "packages/gone")
                self.create_responses(mock_get, {"": ("CHANGELOG.md",)}, {gone: unlisted})
                self.assertEqual(changes_from_changelog_file(self.MONOREPO, "1.1", "packages/gone"), self.CHANGES)
                if refused:
                    self.assert_could_not_fetch_logged("https://not/listed", status=status, reason=status.phrase)
                else:
                    self.assert_no_warnings_logged()

    @kills.delete(
        _list_contents,
        " if isinstance(entries, list) else ()",
        "a directory the contents endpoint answers with a file ends the run with a traceback",
        raises="TypeError: string indices must be integers, not 'str'",
    )
    @kills.replace(
        _list_contents,
        ", _ContentsJSON)",
        ", list[_ContentJSON])",
        "the contents endpoint answers a directory with a file, and Update-time warns that it cannot read the answer",
    )
    @patch_get()
    def test_directory_answered_as_a_file(self, mock_get: Mock):
        """Test that a directory GitHub answers with a file leaves the repository's root to supply the changes."""
        file_json = contents_entry("package")
        package = contents_url(self.MONOREPO, "packages/package")
        self.create_responses(mock_get, {"": ("CHANGELOG.md",)}, {package: mock_response(file_json)})
        self.assertEqual(changes_from_changelog_file(self.MONOREPO, "1.1", "packages/package"), self.CHANGES)
        self.assert_no_warnings_logged()
