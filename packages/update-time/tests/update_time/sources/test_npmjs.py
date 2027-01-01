"""npmjs unit tests."""

from datetime import UTC, datetime
from typing import Final
from unittest.mock import Mock
lazy from collections.abc import Mapping

from mutation_time.mutation import kills

from update_time.domain.archival import Archival, ArchivedSubject
from update_time.domain.dependency import PinnedDependency
from update_time.domain.project import Project
from update_time.domain.quarantine import Quarantine, QuarantineMeasure
from update_time.domain.release import Release
from update_time.domain.yank import Yank
from update_time.sources import npmjs
from update_time.sources.npmjs import (
    _get_changes,
    _newest_release,
    _repository,
    _RepositoryJSON,
    _VersionJSON,
    deprecation,
    get_publication_datetime,
    project,
    quarantine,
)
lazy from update_time.formats.json import JSON

from tests.http_mocks import (
    error_response,
    mock_response,
    patch_get,
    patch_get_response,
    requested_urls,
    respond_per_url,
    unparsable_response,
)
from tests.update_time.base_test_cases import LoggingTestCase

from .github_answers import (
    contents_json,
    contents_url,
    file_url,
    github_release_json,
    markdown_changelog,
    markdown_changes,
    releases_url,
)
from .npm_answers import npm_package

# The repository the packages in these tests name, as owner and repository.
_REPOSITORY: Final[str] = "org/package"


def _package_url(package: str) -> str:
    """Return the URL the npm registry serves the package's document at."""
    return f"https://registry.npmjs.org/{package}"


class NpmjsPublicationDatetimeTest(LoggingTestCase):
    """Unit tests for the npmjs publication datetime fetcher."""

    @patch_get_response({"time": {"1.0": "20260530T10:14:40.567Z"}})
    def test_get_publication_datetime(self):
        """Test that the publication datetime can be fetched."""
        publication_datetime = datetime(2026, 5, 30, 10, 14, 40, 567000, tzinfo=UTC)
        self.assertEqual(publication_datetime, get_publication_datetime(PinnedDependency("package", "1.0")))

    @patch_get_response(ok=False)
    def test_get_publication_datetime_when_unreachable(self):
        """Test that an unreachable registry yields no publication date instead of crashing."""
        self.assertIsNone(get_publication_datetime(PinnedDependency("package", "1.0")))

    @kills.replace(
        npmjs.get_publication_datetime,
        '.get("time", {}).get(pinned.version))',
        '.get("time", {})[pinned.version])',
        raises="KeyError: '9.9'",
    )
    @patch_get_response({"time": {}})
    def test_get_publication_datetime_for_unlisted_version(self):
        """Test that a version the registry doesn't list yields no publication date instead of raising."""
        self.assertIsNone(get_publication_datetime(PinnedDependency("package", "9.9")))


class NpmjsNewestReleaseTest(LoggingTestCase):
    """Unit tests for the newest release (version + publication date) fetcher."""

    @patch_get_response({"time": {"2.0": "2020-01-01T00:00:00Z", "1.0.1": "2024-06-01T00:00:00Z"}})
    def test_newest_release(self):
        """Test that the version published most recently is returned, and not the highest one.

        The backport 1.0.1 was published after 2.0, which the dist-tag still names.
        """
        self.assertEqual(Release("1.0.1", datetime(2024, 6, 1, tzinfo=UTC)), _newest_release("package"))

    @patch_get_response(
        {
            "time": {
                "created": "2019-01-01T00:00:00Z",
                "modified": "2030-01-01T00:00:00Z",  # later than any version, but bookkeeping — must be ignored
                "1.0": "2020-01-01T00:00:00Z",
                "1.1": "2024-06-01T00:00:00Z",
            }
        }
    )
    def test_bookkeeping_entries_are_ignored(self):
        """Test that the `created` and `modified` entries are passed over, whatever they are dated."""
        self.assertEqual(Release("1.1", datetime(2024, 6, 1, tzinfo=UTC)), _newest_release("package"))

    @patch_get_response(ok=False)
    def test_unreachable(self):
        """Test that an unreachable registry yields no release instead of crashing."""
        self.assertIsNone(_newest_release("package"))

    @patch_get_response({"time": {"1.0.0": 5}}, url=_package_url("package"))
    def test_a_time_map_holding_a_number_yields_no_release_and_is_warned_about(self):
        """Test that a package document dating a version with a number is warned about, its newest release unknown."""
        self.assertIsNone(_newest_release("package"))
        reason = 'the response holds a value of the wrong type at ["time"]["1.0.0"]'
        self.assert_invalid_response_logged(_package_url("package"), reason)


class NpmjsArchivalTest(LoggingTestCase):
    """Unit tests for telling the packages whose archival GitHub may declare from the rest."""

    @kills.force_true(_repository, "repository is None", case="a repository on GitHub")
    @kills.replace(
        _repository, "repository is None", '"repository" not in metadata', case="a repository outside GitHub"
    )
    @kills.replace(
        _repository,
        'metadata.get("repository")',
        'metadata["repository"]',
        case="no repository",
        raises="KeyError: 'repository'",
    )
    @kills.replace(
        _repository, '"repository") or ""', '"repository", "")', case="a repository of null", raises=AttributeError
    )
    @kills.append(_repository, "LookedUp(None", ", absent=True", case="a document that fails to fetch")
    def test_archival_may_be_reported_unless_the_registry_names_no_github_repository(self):
        """Test that a package document rules archival out where it does not name a GitHub repository."""
        for case, (response, reported) in {
            "a repository on GitHub": (mock_response({"repository": _REPOSITORY}), True),
            "a repository outside GitHub": (mock_response({"repository": {"url": "https://gitlab.com/o/r"}}), False),
            "no repository": (mock_response({}), False),
            "a repository of null": (mock_response({"repository": None}), False),
            "a document that fails to fetch": (error_response(503), True),
        }.items():
            with self.subTest(case=case), patch_get(return_value=response):
                self.assertEqual(project.may_report_archival(PinnedDependency(case, "1.0")), reported)


class NpmjsQuarantineTest(LoggingTestCase):
    """Unit tests for recognising the placeholder npm publishes for a package that contained malicious code."""

    @kills.force_true(quarantine, "_repository(pinned.name).value != _PLACEHOLDER_REPOSITORY", case="a placeholder")
    @kills.replace(
        quarantine,
        "_repository(pinned.name).value != _PLACEHOLDER_REPOSITORY",
        "_repository(pinned.name).absent",
        case="a repository of the same name",
    )
    def test_a_package_naming_the_repository_of_the_placeholder_is_quarantined(self):
        """Test that a placeholder's own release and archival are left out, and any other package's are not."""
        newest = Release("0.0.1-security", datetime(2018, 11, 29, tzinfo=UTC))
        archival = Archival(subject=ArchivedSubject.REPOSITORY)
        for case, (repository, expected) in {
            "a placeholder": ("npm/security-holder", Project(quarantine=Quarantine(QuarantineMeasure.PLACEHOLDER))),
            "a repository of the same name": ("yandex/security-holder", Project(newest=newest, archival=archival)),
        }.items():
            with self.subTest(case=case), patch_get(return_value=npm_package(repository)):
                self.assertEqual(project(PinnedDependency(case, "1.0")), expected)


class NpmjsDeprecationTest(LoggingTestCase):
    """Unit tests for reading a version's npm deprecation state."""

    @patch_get_response({"versions": {"1.0": {"deprecated": "use 2.0 instead"}}})
    def test_deprecated_version(self):
        """Test that a deprecated version's flag and message are returned."""
        self.assertEqual(deprecation(PinnedDependency("package", "1.0")), Yank(yanked=True, reason="use 2.0 instead"))

    @kills.replace(
        deprecation,
        'listed.get("deprecated")',
        'listed["deprecated"]',
        raises="KeyError: 'deprecated'",
        case="no deprecation",
    )
    @kills.replace(_VersionJSON, "NotRequired[str | bool]", "NotRequired[str]", case="a deprecation of false")
    @patch_get()
    def test_undeprecated_version(self, mock_get: Mock):
        """Test that a version without a deprecation message is not flagged."""
        for case, metadata in {"no deprecation": {}, "a deprecation of false": {"deprecated": False}}.items():
            with self.subTest(case=case):
                mock_get.return_value = mock_response({"versions": {"1.0": metadata}})
                self.assertEqual(deprecation(PinnedDependency("package", "1.0")), Yank())

    @patch_get_response({"versions": {}})
    def test_unlisted_version(self):
        """Test that a version the registry doesn't list has an unknown deprecation state."""
        self.assertIsNone(deprecation(PinnedDependency("package", "9.9")))

    @patch_get_response(ok=False)
    def test_unreachable_registry(self):
        """Test that a failed registry request leaves the deprecation state unknown."""
        self.assertIsNone(deprecation(PinnedDependency("package", "1.0")))
        self.assert_could_not_fetch_logged()

    @patch_get(Mock(return_value=unparsable_response(ok=True, url=_package_url("package"))))
    def test_package_document_that_is_not_json(self):
        """Test that a package document that is not JSON leaves the deprecation state unknown, and is warned about."""
        self.assertIsNone(deprecation(PinnedDependency("package", "1.0")))
        self.assert_invalid_json_logged(_package_url("package"))


class GetChangesRepositoryTest(LoggingTestCase):
    """Unit tests for locating the changelog from npm's varied `repository` metadata."""

    @patch_get_response(ok=False)
    def test_get_changes_when_unreachable(self):
        """Test that an unreachable registry yields no changelog instead of crashing."""
        self.assertEqual(_get_changes(PinnedDependency("package", "1.0")), "")

    @patch_get(Mock(return_value=unparsable_response(ok=True, url=_package_url("package"))))
    def test_get_changes_when_the_package_document_is_not_json(self):
        """Test that a package document that is not JSON is warned about, and the version gets an empty changelog."""
        self.assertEqual(_get_changes(PinnedDependency("package", "1.0")), "")
        self.assert_invalid_json_logged(_package_url("package"))

    def test_unreadable_repository(self):
        """Test that metadata naming no GitHub URL yields no changelog, without raising and without asking GitHub."""
        for package, metadata in (
            ("no_repo", {}),  # no `repository` field
            ("null_repo", {"repository": None}),
            ("no_url", {"repository": {"type": "git"}}),
        ):
            with self.subTest(metadata=metadata), patch_get_response({"versions": {"1.0": metadata}}) as mock_get:
                self.assertEqual(_get_changes(PinnedDependency(package, "1.0")), "")
                self.assertEqual(requested_urls(mock_get), [_package_url(package)])
                self.assert_no_warnings_logged()

    @kills.append(_RepositoryJSON, "url: NotRequired[str", " | int", raises=TypeError)
    @patch_get_response({"versions": {"1.0": {"repository": {"url": 42}}}}, url=_package_url("package"))
    def test_a_repository_url_that_is_not_a_string_is_warned_about(self):
        """Test that metadata whose repository URL is a number is warned about, and gives an empty changelog."""
        self.assertEqual(_get_changes(PinnedDependency("package", "1.0")), "")
        reason = 'the response holds a value of the wrong type at ["versions"]["1.0"]["repository"]["url"]'
        self.assert_invalid_response_logged(_package_url("package"), reason)

    @patch_get()
    def test_repository_naming_a_github_repository(self, mock_get: Mock):
        """Test that every spelling of a GitHub repository npm allows is used to find the changelog."""
        release = github_release_json("1.0", body="Changelog")
        for package, repository in (
            ("host_shorthand", "github:org/package"),
            ("bare_shorthand", "org/package"),
            ("https_repo", {"url": "git+https://github.com/org/package.git"}),
        ):
            with self.subTest(repository=repository):
                mock_get.reset_mock()
                responses = {
                    _package_url(package): _package_document(repository),
                    releases_url(_REPOSITORY): mock_response([release]),
                }
                respond_per_url(mock_get, responses)
                self.assertEqual(_get_changes(PinnedDependency(package, "1.0")), "Changelog")
                self.assertEqual(requested_urls(mock_get), [_package_url(package), releases_url(_REPOSITORY)])


def _package_document(repository: JSON) -> Mock:
    """Return the npm registry's package document, listing version 1.0 with the repository it names."""
    return mock_response({"versions": {"1.0": {"repository": repository}}})


class GetChangesFallbackTest(LoggingTestCase):
    """Unit tests for the changelog file read when the repository publishes no matching release."""

    CHANGELOG = markdown_changelog("1.0")
    CHANGES = markdown_changes("1.0")

    @patch_get()
    def test_changelog_file_when_no_release_matches(self, mock_get: Mock):
        """Test that a repository publishing no release for the version has its changelog file read."""
        self.create_responses(mock_get, _REPOSITORY, [], {"": "CHANGELOG.md"})
        self.assertEqual(_get_changes(PinnedDependency("package", "1.0")), self.CHANGES)

    def create_responses(
        self, mock_get: Mock, name: str, releases: list, listings: Mapping[str, str], repository: dict | str = ""
    ) -> None:
        """Point the mock Session.get at the package's registry document, its releases, and a listing per directory.

        The repository called `name` serves the releases and the listings, each giving the file that directory
        holds, keyed by directory and by the empty string for its root. A file named like a changelog answers the
        changelog naming version 1.0.
        """
        responses = {
            _package_url("package"): _package_document(repository or name),
            releases_url(name): mock_response(releases),
            **{
                contents_url(name, directory): mock_response(contents_json(file))
                for directory, file in listings.items()
            },
            file_url("CHANGELOG.md"): mock_response(text=self.CHANGELOG),
        }
        respond_per_url(mock_get, responses)

    @patch_get()
    def test_no_changelog_file_when_a_release_matches(self, mock_get: Mock):
        """Test that a repository publishing a release for the version has no changelog file read."""
        release = github_release_json("1.0", body="Release notes")
        self.create_responses(mock_get, _REPOSITORY, [release], {"": "CHANGELOG.md"})
        self.assertEqual(_get_changes(PinnedDependency("package", "1.0")), "Release notes")
        self.assertNotIn(contents_url(_REPOSITORY), requested_urls(mock_get))

    @kills.force_empty_string(npmjs._get_changes, "package_repository.directory")
    @patch_get()
    def test_changelog_file_in_the_directory_the_registry_names(self, mock_get: Mock):
        """Test that the directory the registry names is where the package's changelog file is looked for."""
        repository = {"url": "https://github.com/org/monorepo", "directory": "packages/package"}
        listings = {"": "README.md", "packages/package": "CHANGELOG.md"}
        self.create_responses(mock_get, "org/monorepo", [], listings, repository)
        self.assertEqual(_get_changes(PinnedDependency("package", "1.0")), self.CHANGES)
