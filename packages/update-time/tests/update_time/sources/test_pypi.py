"""Unit tests for the PyPI module."""

from collections.abc import Mapping
from datetime import UTC, datetime
from http import HTTPStatus
lazy from unittest.mock import Mock

import requests
from mutation_time.mutation import kills

from update_time.domain.archival import Archival
from update_time.domain.bound import NO_BOUND, Verb, VersionBound
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.dependency import DependencyVersion, PinnedDependency
from update_time.domain.quarantine import Quarantine, QuarantineMeasure
from update_time.domain.release import Release
from update_time.domain.yank import Yank
from update_time.formats.markdown import is_file as is_markdown_file
from update_time.io.log import _CHANGELOG
from update_time.sources.github import changelog as changelog_module
from update_time.sources.github.changelog import (
    _changes_from_files,
    _changes_from_tree,
    _is_changelog_file,
    _list_tree,
    changes_from_changelog_file,
)
from update_time.sources.pypi import (
    _archival,
    _changelog_from_description,
    _changelog_from_github_url_in_description,
    _changelog_from_url,
    _get_changes,
    _get_latest_version,
    _is_offered,
    _names_the_package,
    _newest_release,
    _project_status,
    _quarantine,
    _reason,
    _yank_state,
    project,
    publication_date,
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
from tests.update_time.domain_objects import bound, days_ago
from tests.update_time.io.log_messages import url_not_served
from tests.update_time.updaters.fixtures import PYPI_RECENT_UPLOAD

from .github_answers import (
    contents_entry,
    contents_url,
    file_url,
    github_release_json,
    markdown_changelog,
    markdown_changes,
    releases_url,
    tree_url,
)
from .pypi_answers import (
    ARCHIVED,
    PYPI_OLD_UPLOAD,
    QUARANTINED,
    dated_pypi_index,
    pypi_index,
    pypi_release,
    release_metadata,
    yanked_file,
)

# What a name in a repository's root listing maps to: a file's text, a directory with no tree to list, or a
# directory's recursive tree listing as an entry per path below it. A path maps to its text, or to None for a
# path that is itself a directory.
type _RootEntry = str | Mapping[str, str | None] | None


@patch_get()
class GetChangesTest(LoggingTestCase):
    """Unit tests for getting the changes."""

    def test_no_url_found(self, mock_get: Mock):
        """Test that the changes are empty if no changelog URL is returned by PyPI."""
        self.create_mock_response(mock_get, release_metadata({"description": "Package-foo description"}))
        self.assertEqual(_get_changes(PinnedDependency("pycparser", "1.0")), "")

    def create_mock_response(
        self,
        mock_get: Mock,
        *json: dict | list,
        text: str = "",
        status_code: int = HTTPStatus.OK,
        content_type: str | None = "text/text",
    ) -> None:
        """Point the mock Session.get at one response whose successive `.json()` calls return the given payloads."""
        ok = status_code < HTTPStatus.BAD_REQUEST
        headers = {} if content_type is None else {"Content-Type": content_type}
        response = mock_response(text=text, status_code=status_code, ok=ok, headers=headers)
        response.json.side_effect = list(json)
        mock_get.return_value = response

    def test_changelog_url_found_links_the_published_url(self, mock_get: Mock):
        """Test that a changelog URL under any label read as one supplies the changes, linking that URL as published."""
        changelog = markdown_changelog("1.1")
        url = "https://github.com/owner/repo/blob/main/CHANGELOG.md"
        for key in ("changelog", "changes", "whatsnew", "history", "What's New"):
            with self.subTest(key=key):
                self.create_mock_response(mock_get, _metadata({key: url}), text=changelog)
                changes = _get_changes(PinnedDependency(f"package-2-{key}", "1.1"))
                self.assertEqual(changes, markdown_changes("1.1"))
                self.assertEqual(changes.url, url)

    @kills.replace(_get_changes, "public_version(pinned.version)", "pinned.version")
    def test_a_local_version_takes_the_changes_of_the_release_it_is_a_build_of(self, mock_get: Mock):
        """Test that PyPI is asked for the release without the label, and that its changes are returned."""
        self.create_mock_response(mock_get, _metadata({"changelog": "https://changes"}), text=markdown_changelog("1.1"))
        self.assertEqual(_get_changes(PinnedDependency("package-local", "1.1+local")), markdown_changes("1.1"))
        self.assertEqual(mock_get.call_args_list[0].args[0], "https://pypi.org/pypi/package-local/1.1/json")

    @kills.force_false(_changelog_from_url, "is_content_type(content_type)")
    def test_the_content_type_says_the_changelog_url_is_markdown(self, mock_get: Mock):
        """Test that a changelog URL served as Markdown is read as Markdown, whatever its name says."""
        urls = {"changelog": "https://changes"}
        self.create_mock_response(
            mock_get, _metadata(urls), text=markdown_changelog("1.1"), content_type="text/markdown"
        )
        changes = _get_changes(PinnedDependency("package-served-as-markdown", "1.1"))
        self.assertEqual(changes, markdown_changes("1.1"))
        self.assertTrue(changes.markdown)

    @kills.force_true(_changelog_from_url, "is_content_type(content_type) or is_file(url)", case="CHANGELOG.rst")
    @kills.replace(is_markdown_file, "urlparse(name).path", "name", case="CHANGELOG.md#unreleased")
    @kills.replace(is_markdown_file, "urlparse(name).path", 'name.partition("#")[0]', case="CHANGELOG.md?token=abc")
    @kills.replace(is_markdown_file, "urlparse(name).path", 'name.partition("?")[0]', case="CHANGELOG.md#unreleased")
    def test_the_changelog_url_extension_says_whether_the_changes_are_markdown(self, mock_get: Mock):
        """Test that the extension of the changelog URL PyPI publishes says whether its changes are Markdown."""
        names = {"CHANGELOG.rst": False, "CHANGELOG.md#unreleased": True, "CHANGELOG.md?token=abc": True}
        for name, markdown in names.items():
            with self.subTest(name=name):
                url = f"https://changes/{name}"
                self.create_mock_response(mock_get, _metadata({"changelog": url}), text=markdown_changelog("1.1"))
                changes = _get_changes(PinnedDependency(f"package-{name}", "1.1"))
                self.assertEqual(changes, markdown_changes("1.1"))
                self.assertEqual(changes.markdown, markdown)

    @kills.replace(
        _changelog_from_url,
        'changelog_response.headers.get("Content-Type", "")',
        'changelog_response.headers["Content-Type"]',
        raises="KeyError: 'Content-Type'",
    )
    def test_changelog_url_without_content_type(self, mock_get: Mock):
        """Test that the changes are returned when the changelog URL's server sends no Content-Type header."""
        self.create_mock_response(
            mock_get, _metadata({"changelog": "https://changes"}), text=markdown_changelog("1.1"), content_type=None
        )
        self.assertEqual(_get_changes(PinnedDependency("humanize", "1.1")), markdown_changes("1.1"))

    def test_changelog_url_serving_html_supplies_no_changes(self, mock_get: Mock):
        """Test that a changelog URL answering with HTML gives empty changes, since a web page is not a changelog."""
        metadata = _metadata({"changelog": "https://changes"})
        self.create_mock_response(mock_get, metadata, text=markdown_changelog("1.1"), content_type="text/html")
        self.assertEqual(_get_changes(PinnedDependency("package-served-as-html", "1.1")), "")

    def test_changelog_url_gives_error(self, mock_get: Mock):
        """Test that a changelog URL that gives an HTTP error doesn't stop the later heuristics."""
        changelog = "1.1\n- Fixed ...\n- Added ..."
        project_urls = {"changelog": "https://changes"}
        metadata = release_metadata(
            {"description": f"Package description\n{changelog}\n", "project_urls": project_urls}
        )
        self.create_mock_response_per_url(mock_get, metadata, unreachable_url="https://changes")
        self.assertEqual(_get_changes(PinnedDependency("certifi", "1.1")), changelog)

    def create_mock_response_per_url(self, mock_get: Mock, metadata: dict, unreachable_url: str) -> None:
        """Point the mock Session.get at the release metadata, answering the unreachable URL with an HTTP error."""
        unreachable = error_response(HTTPStatus.NOT_FOUND)
        reachable = mock_response(metadata, status_code=HTTPStatus.OK, ok=True)
        mock_get.side_effect = lambda url, **_kwargs: unreachable if url == unreachable_url else reachable

    def test_repository_url_found(self, mock_get: Mock):
        """Test that the changes are returned if PyPI returns a repository URL, under any label read as one."""
        changelog = markdown_changelog("1.1")
        docs = "https://docs"
        for key in ("repository", "source", "homepage", "Source Code", "GitHub"):
            with self.subTest(key=key):
                # Each case names a repository of its own, since a GitHub API URL is fetched once per run.
                repo = f"https://github.com/org/repo-{key.replace(' ', '-')}"
                self.create_mock_response(
                    mock_get, _metadata({"docs": docs, key: repo}), [github_release_json("1.1", body=changelog)]
                )
                self.assertEqual(_get_changes(PinnedDependency(f"package-4-{key}", "1.1")), changelog)

    def test_which_project_url_is_read_as_the_repository(self, mock_get: Mock):
        """Test which of a release's project URLs is read as the repository whose releases hold the changes."""
        changelog = markdown_changelog("1.1")
        for case, (project_urls, repository) in {
            "a GitHub URL under another label": (
                {"Documentation": "https://idna.readthedocs.io", "Bug Tracker": "https://github.com/kjd/idna"},
                "kjd/idna",
            ),
            "a URL labelled as the repository before a GitHub URL under another label": (
                {"Funding": "https://github.com/aio-libs/.github", "Source": "https://github.com/aio-libs/yarl"},
                "aio-libs/yarl",
            ),
            "a URL labelled as the source before the homepage": (
                {
                    "Homepage": "https://github.com/python/typing",
                    "Source": "https://github.com/python/typing_extensions",
                },
                "python/typing_extensions",
            ),
        }.items():
            with self.subTest(case=case):
                mock_get.reset_mock()
                self.create_mock_response(
                    mock_get, _metadata(project_urls), [github_release_json("1.1", body=changelog)]
                )
                self.assertEqual(_get_changes(PinnedDependency(repository, "1.1")), changelog)
                self.assert_releases_requested(mock_get, repository)

    def assert_releases_requested(self, mock_get: Mock, *repositories: str) -> None:
        """Assert that GitHub was asked for the releases of exactly these repositories, in this order."""
        requested = [url for url in requested_urls(mock_get) if "/releases" in url]
        self.assertEqual(requested, [releases_url(repository) for repository in repositories])

    def test_changelog_in_description_links_the_release_page(self, mock_get: Mock):
        """Test that the description supplies the changes, linking the release's PyPI page, without project URLs."""
        changelog = "1.1\n- Fixed ...\n- Added ..."
        for case, project_urls in (("missing", {}), ("null", {"project_urls": None})):
            with self.subTest(project_urls=case):
                package = f"package-5-{case}"
                info = {"description": f"Package description\n{changelog}\n"} | project_urls
                self.create_mock_response(mock_get, release_metadata(info))
                changes = _get_changes(PinnedDependency(package, "1.1"))
                self.assertEqual(changes, changelog)
                self.assertEqual(changes.url, f"https://pypi.org/project/{package}/1.1/")

    @kills.force_true(_changelog_from_description, "is_content_type(content_type)", case="text/x-rst")
    @kills.force_false(
        _changelog_from_description, "is_content_type(content_type)", case="text/markdown; charset=UTF-8; variant=GFM"
    )
    def test_the_content_type_says_whether_the_description_is_markdown(self, mock_get: Mock):
        """Test that the content type PyPI reports for a description says whether its changes are Markdown."""
        changelog_text = "1.1\n- Fixed ...\n- Added ..."
        for content_type, markdown in {"text/markdown; charset=UTF-8; variant=GFM": True, "text/x-rst": False}.items():
            with self.subTest(content_type=content_type):
                info = {
                    "description": f"Package description\n{changelog_text}\n",
                    "description_content_type": content_type,
                }
                self.create_mock_response(mock_get, release_metadata(info))
                changes = _get_changes(PinnedDependency(f"package-6-{content_type}", "1.1"))
                self.assertEqual(changes, changelog_text)
                self.assertEqual(changes.markdown, markdown)

    def test_github_url_in_description_that_has_no_changelog(self, mock_get: Mock):
        """Test that a GitHub release without a body yields no changelog."""
        self.create_description_responses(mock_get, "Package description\nhttps://github.com/pytest-dev/pluggy\n")
        self.assertEqual(_get_changes(PinnedDependency("pluggy", "1.1")), "")

    def create_description_responses(self, mock_get: Mock, description: str, body: str | None = None) -> None:
        """Point the mock Session.get at the PyPI metadata carrying that description, and at one GitHub release.

        The release stands for what a repository linked in the description answers for version 1.1, so its body
        is the changelog such a link supplies, or the null GitHub reports for a release published without notes.
        """
        self.create_mock_response(
            mock_get, release_metadata({"description": description}), [github_release_json("1.1", body=body)]
        )

    @kills.replace(
        _changelog_from_github_url_in_description,
        "for match in _GITHUB_URL_RE.finditer(description):",
        "for match in list(_GITHUB_URL_RE.finditer(description))[:1]:",
    )
    def test_another_projects_url_in_description_is_passed_over(self, mock_get: Mock):
        """Test that a description linking another project before the package's own reports the package's changes."""
        changelog = "1.1\n- Fixed ...\n- Added ..."
        description = "Badge https://github.com/readme/featured\nSource https://github.com/python-attrs/attrs\n"
        self.create_description_responses(mock_get, description, changelog)
        self.assertEqual(_get_changes(PinnedDependency("attrs", "1.1")), changelog)
        self.assert_releases_requested(mock_get, "python-attrs/attrs")

    @kills.replace(
        _names_the_package,
        "normalized_python_name(repository.name) == normalized_python_name(package)",
        "repository.name == package",
        case="python-pillow/Pillow",
    )
    @kills.replace(
        _names_the_package,
        "normalized_python_name(repository.name) == normalized_python_name(package)",
        'repository.name.lower().replace(".", "-") == package',
        case="Ousret/charset_normalizer",
    )
    @kills.replace(
        _names_the_package,
        "normalized_python_name(repository.name) == normalized_python_name(package)",
        'repository.name.lower().replace("_", "-") == package',
        case="zopefoundation/zope.interface",
    )
    @kills.replace(
        _names_the_package,
        "normalized_python_name(repository.name) == normalized_python_name(package)",
        'repository.name.replace("_", "-").replace(".", "-") == package',
        case="python-pillow/Pillow",
    )
    def test_a_repository_name_matches_the_package_name_once_normalized(self, mock_get: Mock):
        """Test that a repository name counts as the package's when PyPI normalizes both to the same name."""
        changelog = "1.1\n- Fixed ...\n- Added ..."
        for repository, package in {
            "Ousret/charset_normalizer": "charset-normalizer",
            "python-pillow/Pillow": "pillow",
            "zopefoundation/zope.interface": "zope-interface",
        }.items():
            with self.subTest(repository=repository):
                mock_get.reset_mock()
                description = f"Package description\nhttps://github.com/{repository}\n"
                self.create_description_responses(mock_get, description, changelog)
                self.assertEqual(_get_changes(PinnedDependency(package, "1.1")), changelog)
                self.assert_releases_requested(mock_get, repository)

    @kills.replace(
        _names_the_package,
        "normalized_python_name(repository.name) == normalized_python_name(package)",
        "normalized_python_name(package) in normalized_python_name(repository.name)",
    )
    def test_a_repository_name_that_extends_the_package_name_does_not_match(self, mock_get: Mock):
        """Test that a repository whose name only starts with the package's name is not asked for its releases."""
        description = "Package description\nhttps://github.com/chrisjsewell/markdown-it-pyrs\n"
        self.create_description_responses(mock_get, description, "1.1\n- Fixed ...\n- Added ...")
        self.assertEqual(_get_changes(PinnedDependency("markdown-it-py", "1.1")), "")
        self.assert_releases_requested(mock_get)

    @kills.replace(
        changes_from_changelog_file,
        "return _changes_from_files(root, version) or _changes_from_documentation(repository, root, version)",
        "return _changes_from_documentation(repository, root, version) or _changes_from_files(root, version)",
    )
    def test_changelog_file_in_the_repository_root(self, mock_get: Mock):
        """Test that a changelog file in the root supplies the changes, leaving the documentation directory unread."""
        changelog = "Changelog\n=========\n\n1.1\n===\n\n- Fixed foo\n\n1.0\n===\n\n- Fixed bar\n"
        files: dict[str, _RootEntry] = {
            "README.md": "Not a changelog",
            "CHANGES.rst": changelog,
            "doc": {"source/changes.rst": changelog},
        }
        self.create_discovery_responses(mock_get, "gevent", files=files, repository="gevent/gevent")
        self.assertEqual(_get_changes(PinnedDependency("gevent", "1.1")), "1.1\n===\n\n- Fixed foo")
        self.assertNotIn(tree_url("doc"), requested_urls(mock_get))

    def create_discovery_responses(
        self,
        mock_get: Mock,
        *packages: str,
        files: Mapping[str, _RootEntry] | None = None,
        repository: str,
        description: str = "Package description",
        extra: Mapping[str | None, Mock] | None = None,
    ) -> None:
        """Point the mock Session.get at the responses for packages whose metadata names one GitHub repository.

        The repository's root lists an entry per name in `files`. The repository publishes no releases.
        """
        info: dict[str, JSON] = {
            "description": description,
            "project_urls": {"Source": f"https://github.com/{repository}"},
        }
        entries = (files or {}).items()
        trees = {name: paths for name, paths in entries if isinstance(paths, Mapping)}
        responses: dict[str | None, Mock] = {
            **{self.metadata_url(package): mock_response(release_metadata(info)) for package in packages},
            releases_url(repository): mock_response([]),
            contents_url(repository): mock_response([self.root_entry(name, entry) for name, entry in entries]),
            **{file_url(name): mock_response(text=text) for name, text in entries if isinstance(text, str)},
            **{
                tree_url(directory): mock_response({"tree": [self.tree_entry(*path) for path in paths.items()]})
                for directory, paths in trees.items()
            },
            **{
                self.nested_file_url(repository, directory, path): mock_response(text=text)
                for directory, paths in trees.items()
                for path, text in paths.items()
                if text is not None
            },
            **(extra or {}),
        }
        respond_per_url(mock_get, responses)

    @staticmethod
    def metadata_url(package: str, version: str = "1.1") -> str:
        """Return the URL PyPI serves the release metadata of the package and version at."""
        return f"https://pypi.org/pypi/{package}/{version}/json"

    @staticmethod
    def root_entry(name: str, entry: _RootEntry) -> dict[str, JSON]:
        """Return the root listing entry for the name, one with no file to fetch when the name maps to no text."""
        is_file = isinstance(entry, str)
        return {"type": "file" if is_file else "dir", **contents_entry(name, is_file=is_file)}

    @staticmethod
    def tree_entry(path: str, text: str | None) -> dict[str, str]:
        """Return the tree listing entry for the path, a directory below the tree when it maps to no text."""
        return {"path": path, "type": "blob" if text is not None else "tree"}

    @staticmethod
    def nested_file_url(repository: str, directory: str, path: str) -> str:
        """Return the URL of the file at that path below the directory."""
        return f"https://raw.githubusercontent.com/{repository}/HEAD/{directory}/{path}"

    def test_changelog_file_in_a_documentation_directory_links_its_page(self, mock_get: Mock):
        """Test that a documentation directory's changelog supplies the changes the root lacks, linking its page."""
        changelog = "Changelog\n=========\n\n1.1\n===\n\n- Fixed foo\n"
        stub = "Please see the online documentation for the latest changelog\n"
        for directory, path, package, repository in (
            ("doc", "source/changes.rst", "gitpython", "gitpython-developers/GitPython"),
            ("docs", "changelog.rst", "celery", "celery/celery"),
        ):
            with self.subTest(directory=directory):
                files: dict[str, _RootEntry] = {"CHANGES": stub, directory: {path: changelog}}
                self.create_discovery_responses(mock_get, package, files=files, repository=repository)
                changes = _get_changes(PinnedDependency(package, "1.1"))
                self.assertEqual(changes, "1.1\n===\n\n- Fixed foo")
                self.assertFalse(changes.markdown)
                self.assertEqual(changes.url, f"https://github.com/{repository}/blob/HEAD/{directory}/{path}")

    @kills.force_false(_changes_from_tree, "is_file(name)")
    def test_markdown_changelog_in_a_documentation_directory(self, mock_get: Mock):
        """Test that a changelog file below a documentation directory is read by its own extension."""
        files: dict[str, _RootEntry] = {"docs": {"changelog.md": markdown_changelog("1.1")}}
        self.create_discovery_responses(mock_get, "flask", files=files, repository="pallets/flask")
        changes = _get_changes(PinnedDependency("flask", "1.1"))
        self.assertEqual(changes, markdown_changes("1.1"))
        self.assertTrue(changes.markdown)

    def test_documentation_changelog_naming_no_version(self, mock_get: Mock):
        """Test that a documentation directory whose changelog names another version supplies no changes."""
        repository = "gitpython-developers/GitPython"
        tree = {"source/conf.py": "project = 'GitPython'\n", "source/changes.rst": "0.9\n===\n\n- Fixed bar\n"}
        self.create_discovery_responses(mock_get, "gitpython", files={"doc": tree}, repository=repository)
        self.assertEqual(_get_changes(PinnedDependency("gitpython", "1.1")), "")
        requested = requested_urls(mock_get)
        self.assertIn(tree_url("doc"), requested)
        self.assertIn(self.nested_file_url(repository, "doc", "source/changes.rst"), requested)
        self.assertNotIn(self.nested_file_url(repository, "doc", "source/conf.py"), requested)

    def test_root_directory_other_than_documentation(self, mock_get: Mock):
        """Test that a root directory other than the documentation directory is not listed."""
        files: dict[str, _RootEntry] = {
            "tests": {"test_app.py": "import flask\n"},
            "docs": {"changelog.rst": "1.1\n===\n\n- Fixed foo\n"},
        }
        self.create_discovery_responses(mock_get, "flask", files=files, repository="pallets/flask")
        self.assertEqual(_get_changes(PinnedDependency("flask", "1.1")), "1.1\n===\n\n- Fixed foo")
        self.assertNotIn(tree_url("tests"), requested_urls(mock_get))

    @kills.delete(_list_tree, ' if entry["type"] == "blob"')
    def test_changelog_named_directory_in_the_tree(self, mock_get: Mock):
        """Test that a directory in the tree named like a changelog is passed over without a request."""
        repository = "pallets/flask"
        directory_url = self.nested_file_url(repository, "docs", "changelog")
        # The `changelog` directory answers a text naming no version, rather than raising, so a request for it
        # fails the assertion below rather than the whole test.
        self.create_discovery_responses(
            mock_get,
            "flask",
            files={"docs": {"changelog": None, "changelog.rst": "1.1\n===\n\n- Fixed foo\n"}},
            repository=repository,
            extra={directory_url: mock_response(text="Nothing to report")},
        )
        self.assertEqual(_get_changes(PinnedDependency("flask", "1.1")), "1.1\n===\n\n- Fixed foo")
        self.assertNotIn(directory_url, requested_urls(mock_get))

    def test_tree_listing_unreachable(self, mock_get: Mock):
        """Test that a tree listing that can't be fetched yields no changes, and is reported as unreachable."""
        doc_tree_url = tree_url("doc")
        unreachable = error_response(HTTPStatus.NOT_FOUND, url=doc_tree_url)
        self.create_discovery_responses(
            mock_get,
            "gitpython",
            files={"doc": {"source/changes.rst": "1.1\n===\n\n- Fixed foo\n"}},
            repository="gitpython-developers/GitPython",
            extra={doc_tree_url: unreachable},
        )
        self.assertEqual(_get_changes(PinnedDependency("gitpython", "1.1")), "")
        self.assert_could_not_fetch_logged(doc_tree_url)

    @kills.delete(_changes_from_files, "and url ")
    def test_changelog_named_entry_that_is_no_file(self, mock_get: Mock):
        """Test that an entry named like a changelog with no file to fetch is passed over without a request."""
        changelog = "Changelog\n=========\n\n1.1\n===\n\n- Fixed foo\n"
        # The null download URL of the `news` directory answers a text naming no version, rather than raising.
        self.create_discovery_responses(
            mock_get,
            "pip",
            files={"news": None, "NEWS.rst": changelog},
            repository="pypa/pip",
            extra={None: mock_response(text="Nothing to report")},
        )
        self.assertEqual(_get_changes(PinnedDependency("pip", "1.1")), "1.1\n===\n\n- Fixed foo")
        self.assertNotIn(None, requested_urls(mock_get))

    def test_release_is_read_before_the_repository_root(self, mock_get: Mock):
        """Test that a package whose release answers costs no root listing, and reports the release's changes."""
        release = github_release_json("1.1", body="## 1.1\n- Fixed in the release")
        self.create_discovery_responses(
            mock_get,
            "urllib3",
            files={"CHANGES.rst": "1.1\n===\n\n- Fixed in the file\n"},
            repository="urllib3/urllib3",
            extra={releases_url("urllib3/urllib3"): mock_response([release])},
        )
        self.assertEqual(_get_changes(PinnedDependency("urllib3", "1.1")), "## 1.1\n- Fixed in the release")
        self.assert_root_listed(mock_get)

    def assert_root_listed(self, mock_get: Mock, *repositories: str) -> None:
        """Assert that GitHub was asked for the root listing of exactly these repositories, in this order."""
        requested = [url for url in requested_urls(mock_get) if url.endswith("/contents/")]
        self.assertEqual(requested, [contents_url(repository) for repository in repositories])

    @kills.prepend(
        _get_changes,
        "if changelog := _changelog_from_description(info, pinned):",
        "for url in repository_urls:\n"
        "        if changelog := changes_from_changelog_file(GitHubRepository.from_url(url), pinned.version):\n"
        "            return changelog\n"
        "    ",
    )
    def test_description_is_read_before_the_repository_root(self, mock_get: Mock):
        """Test that a package whose description holds the changes costs no root listing, and reports those."""
        description = "Package description\n1.1\n- Fixed in the description\n"
        self.create_discovery_responses(
            mock_get,
            "six",
            files={"CHANGES.rst": "1.1\n===\n\n- Fixed in the file\n"},
            repository="benjaminp/six",
            description=description,
        )
        self.assertEqual(_get_changes(PinnedDependency("six", "1.1")), "1.1\n- Fixed in the description")
        self.assert_root_listed(mock_get)

    @kills.replace(
        _get_changes,
        "if changelog := _changelog_from_description(info, pinned):",
        "changelog = _changelog_from_description(info, pinned)\n"
        '    if changelog or _GITHUB_URL_RE.search(info["description"]):',
    )
    def test_repository_root_is_read_when_the_description_names_another_project(self, mock_get: Mock):
        """Test that a description linking only another project leaves the repository root to supply the changes."""
        changelog = "# Changelog\n\n## 1.1\n\n- Fixed foo\n\n## 1.0\n\n- Fixed bar\n"
        description = "Package description\nBuilt with https://github.com/sloria/environs\n"
        self.create_discovery_responses(
            mock_get,
            "python-dotenv",
            files={"CHANGELOG.md": changelog},
            repository="theskumar/python-dotenv",
            description=description,
        )
        self.assertEqual(_get_changes(PinnedDependency("python-dotenv", "1.1")), "## 1.1\n\n- Fixed foo")
        self.assert_releases_requested(mock_get, "theskumar/python-dotenv")
        self.assert_root_listed(mock_get, "theskumar/python-dotenv")

    @kills.delete(changelog_module, ', "history", "news", "releases"', case="history.txt")
    @kills.delete(changelog_module, '"changes", ', case="CHANGES.rst")
    @kills.delete(changelog_module, '"history", ', case="history.txt")
    @kills.delete(changelog_module, '"news", ', case="News")
    @kills.delete(changelog_module, ', "releases"', case="RELEASES.RST")
    def test_root_entries_that_count_as_the_changelog(self, mock_get: Mock):
        """Test which names a root entry is read as the changelog under, compared without regard for case."""
        changelog = "1.1\n===\n\n- Fixed foo\n"
        for index, name in enumerate(("CHANGES.rst", "history.txt", "News", "RELEASES.RST")):
            with self.subTest(name=name):
                mock_get.reset_mock()
                package, repository = f"package-19-{index}", f"org/repo-{index}"
                self.create_discovery_responses(mock_get, package, files={name: changelog}, repository=repository)
                self.assertEqual(_get_changes(PinnedDependency(package, "1.1")), "1.1\n===\n\n- Fixed foo")
                self.assert_root_listed(mock_get, repository)

    @kills.delete(_is_changelog_file, "stem in _CHANGELOG_FILE_NAMES and ", case="README.md")
    @kills.delete(_is_changelog_file, " and dot + extension in _CHANGELOG_FILE_EXTENSIONS", case="changelog.d")
    def test_root_entries_that_do_not_count_as_the_changelog(self, mock_get: Mock):
        """Test that a root entry is not read as the changelog when its name or its extension is not a changelog's."""
        changelog = "1.1\n===\n\n- Fixed foo\n"
        for index, name in enumerate(("README.md", "changelog.d")):
            with self.subTest(name=name):
                mock_get.reset_mock()
                package, repository = f"package-19-{index}", f"org/repo-{index}"
                self.create_discovery_responses(mock_get, package, files={name: changelog}, repository=repository)
                self.assertEqual(_get_changes(PinnedDependency(package, "1.1")), "")
                self.assert_root_listed(mock_get, repository)

    def test_root_listing_unreachable(self, mock_get: Mock):
        """Test that a root listing that can't be fetched yields no changes, and is reported as unreachable."""
        root_url = contents_url("pypa/packaging")
        unreachable = error_response(HTTPStatus.NOT_FOUND, url=root_url)
        self.create_discovery_responses(
            mock_get, "packaging", repository="pypa/packaging", extra={root_url: unreachable}
        )
        self.assertEqual(_get_changes(PinnedDependency("packaging", "1.1")), "")
        self.assert_root_listed(mock_get, "pypa/packaging")
        self.assert_could_not_fetch_logged(root_url)

    @kills.append(_changes_from_files, "(changes := _changes_from_changelog_url(url, version))", " is not None")
    def test_changelog_file_naming_no_version_is_passed_over(self, mock_get: Mock):
        """Test that a root holding a changelog file naming no version is searched on for one that names it."""
        files = {"CHANGELOG.md": "Changelog\n\n## 0.9\n\n- Fixed bar\n", "CHANGES.rst": "1.1\n===\n\n- Fixed foo\n"}
        self.create_discovery_responses(mock_get, "cryptography", files=files, repository="pyca/cryptography")
        self.assertEqual(_get_changes(PinnedDependency("cryptography", "1.1")), "1.1\n===\n\n- Fixed foo")

    def test_release_metadata_unreachable(self, mock_get: Mock):
        """Test that the changes are empty, other sources go unasked, and the failure is logged when PyPI refuses."""
        self.create_mock_response(mock_get, {"message": "Not Found"}, status_code=HTTPStatus.NOT_FOUND)
        self.assertEqual(_get_changes(PinnedDependency("setuptools", "1.1")), "")
        self.assert_releases_requested(mock_get)
        self.assert_could_not_fetch_logged(status=HTTPStatus.NOT_FOUND)

    @kills.delete_statement(
        _changelog_from_url, "_LOG.unserved_changelog(changelog_response.url, failure_reason(changelog_response))"
    )
    @kills.replace(_changelog_from_url, "failure_reason(changelog_response))", "changelog_response.reason)")
    def test_changelog_url_not_served(self, mock_get: Mock):
        """Test that a changelog URL the source does not serve yields no changes, and is reported at debug level."""
        mock_get.return_value = error_response(
            HTTPStatus.NOT_FOUND,
            text=markdown_changelog("1.0"),
            url="https://changes",
            headers={"Content-Type": "text/text"},
        )
        self.assertEqual(_changelog_from_url("https://changes", "1.0"), "")
        log_method, fields = url_not_served("https://changes", "HTTP 404 Not Found", _CHANGELOG)
        self.assert_logged(log_method, **fields)
        self.assert_no_warnings_logged()

    @kills.delete(
        _changelog_from_url, "if changelog_response is None:\n        return NO_CHANGES\n    ", raises=AttributeError
    )
    def test_changelog_url_times_out(self, mock_get: Mock):
        """Test that a changelog URL that times out yields no changes, and is reported as a timeout."""
        mock_get.side_effect = requests.exceptions.Timeout
        self.assertEqual(_changelog_from_url("https://changes", "1.0"), "")
        self.assert_timeout_logged("https://changes")


def _metadata(project_urls: dict[str, str]) -> dict[str, JSON]:
    """Return the metadata PyPI serves for a release whose project lists the URLs."""
    return release_metadata({"description": "Package-foo description", "project_urls": project_urls})


class GetPublicationDateTimeTest(LoggingTestCase):
    """Unit tests for getting the publication date time of releases."""

    @patch_get()
    def test_max_publication_datetime(self, mock_get: Mock):
        """Test that the latest publication datetime is returned if there are multiple distributions."""
        files = [
            {"filename": "package-1.0.tar.gz", "upload-time": "2026-05-30T12:00:03.678901Z"},
            {"filename": "package-1.0-py3-none-any.whl", "upload-time": "2026-05-30T12:00:03.543210Z"},
        ]
        mock_get.return_value = pypi_index("1.0", files=files)
        published = datetime(2026, 5, 30, 12, 0, 3, 678901, tzinfo=UTC)
        self.assertEqual(published, publication_date(PinnedDependency("package", "1.0")))

    @patch_get_response(ok=False)
    def test_no_publication_datetime_when_the_index_cannot_be_fetched(self):
        """Test that a release whose Index API listing PyPI does not serve has no publication datetime."""
        self.assertIsNone(publication_date(PinnedDependency("package", "1.0")))
        self.assert_could_not_fetch_logged()


class NewestReleaseTest(LoggingTestCase):
    """Unit tests for the release a package published most recently."""

    @patch_get_response({"versions": ["1.0"]})
    def test_no_files(self):
        """Test that no release is returned when the Index API lists no distribution files."""
        self.assertIsNone(_newest_release("no_files"))

    @patch_get_response(
        {
            "versions": ["1.0.1", "2.0"],
            "files": [
                {"filename": "example-2.0.tar.gz", "upload-time": "2020-01-01T00:00:00Z"},
                {"filename": "example-1.0.1.tar.gz", "upload-time": "2020-06-01T00:00:00Z"},
                {"filename": "no-upload-time.whl"},
                {"filename": "unreadable-name.txt", "upload-time": "2021-01-01T00:00:00Z"},
            ],
        }
    )
    def test_newest_across_files(self):
        """Test that the newest release is the one whose upload is the most recent.

        The backport 1.0.1 was uploaded after 2.0, so the highest version is not the one measured. The upload
        after it names no version, and the file without an upload time names no date.
        """
        self.assertEqual(Release("1.0.1", datetime(2020, 6, 1, tzinfo=UTC)), _newest_release("files"))

    @patch_get_response(ok=False)
    def test_fetch_failure(self):
        """Test that no release is returned when the Index API can't be fetched."""
        self.assertIsNone(_newest_release("error"))
        self.assert_could_not_fetch_logged()


class ArchivalTest(LoggingTestCase):
    """Unit tests for the archival state PyPI declares for a project."""

    @kills.replace(
        _project_status,
        'return metadata.get("project-status") or {}',
        'return metadata.get("project-status", {})',
        case="project-status-served-as-null",
    )
    @kills.replace(
        _reason,
        'return project_status.get("reason") or ""',
        'return project_status.get("reason", "")',
        case="archived-project-with-a-null-reason",
    )
    @kills.replace(
        _archival,
        'project_status.get("status") == _ProjectStatus.ARCHIVED',
        'project_status.get("status") is not None',
        case="active-project",
    )
    @kills.delete(_archival, ", reason=_reason(project_status)", case="archived-project-with-a-reason")
    @patch_get()
    def test_project_status(self, mock_get: Mock):
        """Test that a project reads as archived exactly when the Index API declares that status for it.

        A `project-status` or a `reason` served as null names none.
        """
        cases: dict[str, tuple[Mapping, Archival]] = {
            "active-project": ({"project-status": {"status": "active"}}, Archival()),
            "archived-project-with-a-reason": (
                {"project-status": {"status": "archived", "reason": "superseded by humanize2"}},
                Archival(archived=True, reason="superseded by humanize2"),
            ),
            "project-status-served-as-null": ({"project-status": None}, Archival()),
            "archived-project-with-a-null-reason": (
                {"project-status": {"status": "archived", "reason": None}},
                Archival(archived=True),
            ),
        }
        for package, (body, expected) in cases.items():
            with self.subTest(package=package):
                mock_get.return_value = mock_response(body)
                self.assertEqual(_archival(package), expected)

    @patch_get_response(ok=False)
    def test_a_failed_request_leaves_the_archival_unknown(self):
        """Test that a failed Index API request leaves the archival unknown, rather than reading as active."""
        self.assertIsNone(_archival("unreachable"))
        self.assert_could_not_fetch_logged()


class QuarantineTest(LoggingTestCase):
    """Unit tests for the quarantine PyPI declares for a project."""

    @kills.replace(
        _quarantine,
        "_reason(project_status)",
        'project_status["reason"]',
        raises=KeyError,
        case="quarantined-project",
    )
    @kills.delete(_quarantine, "reason=_reason(project_status)", case="quarantined-project-with-a-reason")
    @kills.replace(_quarantine, "!= _ProjectStatus.QUARANTINED", 'in (None, "archived")', case="active-project")
    @kills.replace(_quarantine, "!= _ProjectStatus.QUARANTINED", 'in (None, "active")', case="archived-project")
    @patch_get()
    def test_project_status(self, mock_get: Mock):
        """Test that a project reads as quarantined exactly when the Index API declares that status for it."""
        cases: dict[str, tuple[Mapping[str, JSON], Quarantine | None]] = {
            "quarantined-project": (QUARANTINED, Quarantine(QuarantineMeasure.FILES_WITHHELD)),
            "quarantined-project-with-a-reason": (
                {"status": "quarantined", "reason": "malware"},
                Quarantine(QuarantineMeasure.FILES_WITHHELD, reason="malware"),
            ),
            "active-project": ({"status": "active"}, None),
            "archived-project": (ARCHIVED, None),
        }
        for package, (project_status, expected) in cases.items():
            with self.subTest(package=package):
                mock_get.return_value = pypi_index(project_status=project_status)
                self.assertEqual(project(PinnedDependency(package, "1.0")).quarantine, expected)

    @kills.delete(_quarantine, " or {}", raises=AttributeError)
    @patch_get_response(ok=False)
    def test_a_failed_request_does_not_read_as_quarantined(self):
        """Test that a failed Index API request does not read as quarantined."""
        self.assertIsNone(project(PinnedDependency("unreachable-index", "1.0")).quarantine)
        self.assert_could_not_fetch_logged()


@patch_get()
class GetLatestVersionTest(LoggingTestCase):
    """Unit tests for getting the latest version from PyPI.

    `_latest_version` makes its requests in a fixed order, so each test's `mock_get.side_effect` mirrors it.
    """

    def test_invalid_current_version(self, mock_get: Mock):
        """Test that an invalid current version is returned unchanged without querying PyPI."""
        self.assertEqual(_latest_version("package", "not a version").version, "not a version")
        mock_get.assert_not_called()

    def test_which_listings_leave_the_pin_where_it_is(self, mock_get: Mock):
        """Test which listings leave the pin on the version it already names.

        Each case supplies the listing alone, so a case that asked for a release's metadata would run past the end of
        it.
        """
        fresh = dated_pypi_index("1.0", "1.1", upload_time=PYPI_RECENT_UPLOAD)
        for case, (package, responses) in {
            "no newer version": ("no_newer", [pypi_index("1.0")]),
            "a prerelease": ("prerelease", [dated_pypi_index("1.0", "2.0b1")]),
            "an unparsable version": ("invalid_release", [pypi_index("1.0", "not-a-version")]),
            "a release without files": ("no_files", [pypi_index("1.0", "1.1")]),
            "a release inside the cooldown": ("fresh", [fresh]),
        }.items():
            with self.subTest(case=case):
                mock_get.side_effect = responses
                self.assertEqual(_latest_version(package, "1.0").version, "1.0")

    def test_new_version(self, mock_get: Mock):
        """Test that the latest version is returned, with its publication date."""
        mock_get.side_effect = [dated_pypi_index("1.0", "1.1"), pypi_release()]
        latest = _latest_version("new_version", "1.0")
        self.assertEqual(latest.version, "1.1")
        self.assertEqual(datetime(2020, 1, 1, tzinfo=UTC), latest.publication.value)

    def test_new_version_of_a_release_without_project_urls(self, mock_get: Mock):
        """Test that a release whose metadata reports the project URLs as null is adopted like any other."""
        mock_get.side_effect = [dated_pypi_index("1.0", "1.1"), pypi_release(project_urls=None)]
        self.assertEqual(_latest_version("null_urls", "1.0").version, "1.1")

    @kills.delete(_get_latest_version, " if not is_another_build(current_version, str(version))")
    def test_a_pin_with_a_local_version_stays_where_the_newer_release_has_no_label(self, mock_get: Mock):
        """Test that a pin with a local version stays where the index lists a newer release without its label."""
        mock_get.side_effect = [dated_pypi_index("1.0", "1.1"), pypi_release()]
        self.assertEqual(_latest_version("local", "1.0+local").version, "1.0+local")
        mock_get.assert_called_once()

    def test_highest_version(self, mock_get: Mock):
        """Test that the highest of multiple newer versions is returned."""
        mock_get.side_effect = [dated_pypi_index("1.0", "1.2", "1.1"), pypi_release()]
        self.assertEqual(_latest_version("highest", "1.0").version, "1.2")

    def test_newest_release_attached(self, mock_get: Mock):
        """Test that the newest release is attached, and not the version the run leaves the pin on.

        The cooldown holds 2.0 back, so the pin stays on 1.0 while 2.0 is the release that dates the package.
        """
        fresh = PYPI_RECENT_UPLOAD
        files = [{"filename": "package-1.0.tar.gz", "upload-time": PYPI_OLD_UPLOAD}]
        files += [{"filename": "package-2.0.tar.gz", "upload-time": fresh}]
        mock_get.side_effect = [pypi_index("1.0", "2.0", files=files), pypi_release()]
        self.assertEqual(_latest_version("stale", "1.0").version, "1.0")
        self.assertEqual(
            Release("2.0", datetime.fromisoformat(fresh)), project(PinnedDependency("stale", "1.0")).newest
        )

    def test_bound_narrows_candidates(self, mock_get: Mock):
        """Test that a version bound drops out-of-bound candidates so a bounded version wins over a higher one."""
        files = [
            {"filename": f"package-{version}.tar.gz", "upload-time": PYPI_OLD_UPLOAD} for version in ("1.9", "2.0")
        ]
        mock_get.side_effect = [pypi_index("1.0", "1.9", "2.0", files=files), pypi_release()]
        self.assertEqual(_latest_version("bounded", "1.0", bound(Verb.ALLOW, "update<2")).version, "1.9")

    @kills.delete(_is_offered, " and not _yank(files).yanked", case="a yanked release")
    @kills.delete(_is_offered, "bool(files) and ", case="a release without distribution files")
    def test_a_release_the_index_does_not_offer_is_skipped(self, mock_get: Mock):
        """Test that of the releases the bound excludes, the version carries the newest one the index offers."""
        offered: dict[str, str | bool] = {"filename": "package-2.0.tar.gz"}
        for case, files in {
            "a yanked release": [offered, yanked_file("package-3.0.tar.gz")],
            "a release without distribution files": [offered],
        }.items():
            with self.subTest(case=case):
                mock_get.return_value = pypi_index("1.0", "2.0", "3.0", files=files)
                latest = _latest_version(case, "1.0", bound(Verb.ALLOW, "update<2"))
                self.assertEqual((latest.version, latest.excluded_version), ("1.0", "2.0"))

    def test_yanked_current_version_attached(self, mock_get: Mock):
        """Test that when the pin stays put on a yanked version, its yank reason is attached from the Index API."""
        mock_get.side_effect = [
            pypi_index("1.0", files=[yanked_file("yanked_pin-1.0.tar.gz", reason="broke Python 3.10")])
        ]
        latest = _latest_version("yanked_pin", "1.0")
        self.assertEqual(latest.version, "1.0")
        self.assertEqual(latest.yank, Yank(yanked=True, reason="broke Python 3.10"))

    def test_yanked_current_version_without_reason(self, mock_get: Mock):
        """Test that a yanked pin with no maintainer reason is flagged as yanked with an empty reason."""
        mock_get.side_effect = [pypi_index("1.0", files=[yanked_file("yanked_pin-1.0-py3-none-any.whl")])]
        self.assertEqual(_latest_version("yanked_pin", "1.0").yank, Yank(yanked=True))

    def test_no_yank_when_the_update_moves_away(self, mock_get: Mock):
        """Test that a run updating away from a yanked pin reports no yank, since the pin no longer sits on one."""
        files: list[dict[str, str | bool]] = [
            yanked_file("moved-1.0.tar.gz", reason="broke Python 3.10"),
            {"upload-time": PYPI_OLD_UPLOAD},
        ]
        mock_get.side_effect = [pypi_index("1.0", "1.1", files=files), pypi_release()]
        latest = _latest_version("moved", "1.0")
        self.assertEqual(latest.version, "1.1")
        self.assertEqual(latest.yank, Yank())

    def test_a_failed_index_request_leaves_the_yank_unknown(self, mock_get: Mock):
        """Test that a failed Index API request leaves the yank state of the pin's version unknown."""
        mock_get.return_value = error_response(503, {})
        latest = _latest_version("unreachable", "1.0")
        self.assertEqual(latest.version, "1.0")
        self.assertIsNone(latest.yank)
        self.assert_could_not_fetch_logged()

    def test_an_index_answer_that_is_not_json_leaves_the_yank_unknown(self, mock_get: Mock):
        """Test that an Index API answer that is not JSON leaves the pin's yank state unknown, and is warned about."""
        url = "https://pypi.org/simple/unreadable/"
        mock_get.return_value = unparsable_response(ok=True, url=url)
        latest = _latest_version("unreadable", "1.0")
        self.assertEqual(latest.version, "1.0")
        self.assertIsNone(latest.yank)
        self.assert_invalid_json_logged(url)

    def test_a_version_the_index_does_not_list_has_an_unknown_yank_state(self, mock_get: Mock):
        """Test that a version missing from the Index API's versions has an unknown yank state."""
        mock_get.return_value = pypi_index("2.0", files=[yanked_file("unlisted-2.0.tar.gz")])
        self.assertIsNone(_yank_state(PinnedDependency("unlisted", "1.0")))

    def test_yanked_file_of_another_version_ignored(self, mock_get: Mock):
        """Test that a yanked file of another version, or an unparsable filename, leaves the pin unyanked."""
        files = [yanked_file("pin-0.9.tar.gz", reason="old"), yanked_file("not-a-distribution")]
        mock_get.side_effect = [pypi_index("1.0", files=files)]
        self.assertEqual(_latest_version("pin", "1.0").yank, Yank())

    def test_cooldown_decides_eligibility(self, mock_get: Mock):
        """Test that a release is held back or adopted according to the cooldown the getter is passed."""
        published = days_ago(10).isoformat()
        for cooldown_days, expected in ((30, "1.0"), (5, "1.1")):
            with self.subTest(cooldown_days=cooldown_days):
                mock_get.side_effect = [dated_pypi_index("1.0", "1.1", upload_time=published), pypi_release()]
                self.assertEqual(_latest_version("package", "1.0", cooldown_days=cooldown_days).version, expected)


def _latest_version(
    package: str, current_version: str, version_bound: VersionBound = NO_BOUND, cooldown_days: int = COOLDOWN.default
) -> DependencyVersion:
    """Return what the source resolves for the package and version, as a test writes them."""
    return _get_latest_version(PinnedDependency(package, current_version), version_bound, cooldown_days)
