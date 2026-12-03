"""A version's changes on GitHub, read from its release notes or from a changelog file in the repository."""

from functools import cache
from http import HTTPStatus
from typing import TYPE_CHECKING, Final, NotRequired, TypedDict, cast
from urllib.parse import urlparse

from update_time.domain.changelog import NO_CHANGES, Changes, get_version_changes_from_changelog
from update_time.domain.github_repository import GITHUB, GitHubRepository
from update_time.formats.markdown import EXTENSION as MARKDOWN_EXTENSION
from update_time.formats.markdown import is_file
from update_time.formats.restructured_text import EXTENSION as RST_EXTENSION
from update_time.io.fetch import fetch
from update_time.io.log import get_logger

from .api import GITHUB_API, github_json, look_up_github
from .tags import (
    TaggedVersion,
    list_releases,
)

if TYPE_CHECKING:
    from update_time.io.log import Logger

_LOG: Final[Logger] = get_logger("github")

# The host serving a repository's files as raw content.
_RAW_GITHUB: Final[str] = "https://raw.githubusercontent.com"
# The names a repository gives the changelog file, and the extensions it carries, compared in lower case.
_CHANGELOG_FILE_NAMES: Final[frozenset[str]] = frozenset({"changes", "changelog", "history", "news", "releases"})
_CHANGELOG_FILE_EXTENSIONS: Final[frozenset[str]] = frozenset({"", MARKDOWN_EXTENSION, RST_EXTENSION, ".txt"})
# The names a repository gives the directory it keeps its documentation in, compared in lower case.
_DOCUMENTATION_DIRECTORY_NAMES: Final[frozenset[str]] = frozenset({"doc", "docs"})


class _TreeEntryJSON(TypedDict):
    """An entry in a GitHub repository's tree listing."""

    # Relative to the tree that was listed, so a path below `doc` reads `source/changes.rst`.
    path: str
    type: str  # `blob` for a file, `tree` for a directory


def github_to_raw(url: str) -> str:
    """Convert GitHub URLs to URLs that return raw content."""
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.netloc == "github.com":
        raw_path = parsed.path.replace("/blob/", "/")
        return f"{_RAW_GITHUB}{raw_path}"
    return url


def changes_from_release(repository: GitHubRepository | None, package: str, version: str) -> Changes:
    """Return the body of the GitHub release matching the package and version."""
    return changes_from_tagged_release(repository, release_tags(package, version))


def changes_from_tagged_release(repository: GitHubRepository | None, tags: list[str]) -> Changes:
    """Return the body of the GitHub release carrying the first of the tags."""
    if repository is None:
        return NO_CHANGES
    release = _get_release(repository, tags)
    return release.body if release else NO_CHANGES


def _get_release(repository: GitHubRepository, tags: list[str]) -> TaggedVersion | None:
    """Get the release carrying the first of the tags that the repository released under."""
    releases_by_tag = {release["tag_name"]: release for release in (list_releases(repository) or ())}
    for tag in tags:
        if tag in releases_by_tag:
            return TaggedVersion.from_release(repository, releases_by_tag[tag])
    return None


def release_tags(package: str, version: str, *aliases: str) -> list[str]:
    """Return the tags a repository may release the package's version under, in order of preference.

    The first four repeat for each name `_package_names` returns, and then for each alias:
    1. `<name>-v<version>` (monorepo, e.g. `puppeteer-core-v25.0.4`).
    2. `<name>-<version>` (monorepo without the `v`, e.g. `selenium-4.47.0`).
    3. `<name>@<version>` (monorepo joining the two with an `@`, e.g. `astro@7.1.4`).
    4. `<name>/<version>` (monorepo joining the two with a slash, e.g. `pyproject-fmt/2.28.2`).
    5. `v<version>` (e.g. `v25.0.4`).
    6. `<version>` (e.g. `25.0.4`).
    """
    names = [*_package_names(package), *aliases]
    return [*[f"{name}{joiner}{version}" for name in names for joiner in ("-v", "-", "@", "/")], f"v{version}", version]


def _package_names(package: str) -> list[str]:
    """Return the names a repository may tag the package's releases under, the package's own spelling first.

    A monorepo tags a scoped npm package's releases by the name without the scope, so `@vitejs/plugin-react` gets both
    `@vitejs/plugin-react` and `plugin-react`.
    """
    unscoped = package.rpartition("/")[2]
    return [package] if unscoped == package else [package, unscoped]


def changes_from_changelog_file(repository: GitHubRepository | None, version: str, directory: str = "") -> Changes:
    """Return the version's changes from a changelog file in the repository, or nothing when there is none.

    A monorepo keeps a package's changelog in the directory it builds that package from, or keeps one changelog for all
    its packages at the root. A monorepo that versions its packages apart may describe another package's version of
    the same number at the root, and those are then the changes returned. Some projects keep the changelog in a
    documentation directory, and leave a root file that only links to it.
    """
    if repository is None:
        return NO_CHANGES
    if directory and (changes := _changes_from_files(_list_contents(repository, directory) or (), version)):
        return changes
    root = _list_contents(repository) or ()
    return _changes_from_files(root, version) or _changes_from_documentation(repository, root, version)


def _changes_from_files(entries: tuple[_ContentJSON, ...], version: str) -> Changes:
    """Return the version's changes from a changelog file among the entries, or nothing when none holds them."""
    for entry in entries:
        url = entry["download_url"]
        if _is_changelog_file(entry["name"]) and url and (changes := _changes_from_changelog_url(url, version)):
            return Changes(changes, markdown=is_file(entry["name"]), url=entry["html_url"] or "")
    return NO_CHANGES


def _is_changelog_file(name: str) -> bool:
    """Return whether the name is one a repository gives its changelog file."""
    stem, dot, extension = name.lower().partition(".")
    return stem in _CHANGELOG_FILE_NAMES and dot + extension in _CHANGELOG_FILE_EXTENSIONS


def _changes_from_changelog_url(url: str, version: str) -> str:
    """Return the version's changes from the changelog file the URL serves, or nothing when there are none."""
    return get_version_changes_from_changelog(_changelog_file(url), version)


@cache
def _changelog_file(url: str) -> str:
    """Fetch the changelog file the URL serves once per run, or an empty string when it can't be fetched."""
    response = fetch(url, _LOG)
    return response.text if response is not None else ""


def _list_contents(repository: GitHubRepository, directory: str = "") -> tuple[_ContentJSON, ...] | None:
    """Fetch the entries in a directory of a repository, its root by default, or None when they can't be fetched.

    GitHub answers 404 for a directory the repository does not serve. That is unremarkable, so it goes unreported.
    GitHub answers a path naming a file with that file's entry, which lists nothing.
    """
    found = look_up_github(
        f"{GITHUB_API}/{repository}/contents/{directory}", (HTTPStatus.NOT_FOUND,) if directory else ()
    )
    # A type checker does not take a union as a body type, so the cast hides the entry from it.
    if (entries := github_json(found, body=cast("type[list[_ContentJSON]]", _ContentsJSON)).value) is None:
        return None
    return tuple(entries) if isinstance(entries, list) else ()


def _changes_from_documentation(repository: GitHubRepository, root: tuple[_ContentJSON, ...], version: str) -> Changes:
    """Return the version's changes from a changelog file below a documentation directory the root names."""
    for entry in root:
        if entry["name"].lower() in _DOCUMENTATION_DIRECTORY_NAMES and (
            changes := _changes_from_tree(repository, entry, version)
        ):
            return changes
    return NO_CHANGES


def _changes_from_tree(repository: GitHubRepository, directory: _ContentJSON, version: str) -> Changes:
    """Return the version's changes from a changelog file below the directory, or nothing when none names them."""
    root_url = f"{_RAW_GITHUB}/{repository}/HEAD/{directory['name']}"
    page_root_url = f"{GITHUB}/{repository}/blob/HEAD/{directory['name']}"
    for path in _list_tree(directory["git_url"]):
        name = path.rpartition("/")[2]
        if _is_changelog_file(name) and (changes := _changes_from_changelog_url(f"{root_url}/{path}", version)):
            return Changes(changes, markdown=is_file(name), url=f"{page_root_url}/{path}")
    return NO_CHANGES


def _list_tree(git_url: str | None) -> tuple[str, ...]:
    """Fetch the paths of the files below the tree the URL names, or an empty tuple without a URL or a listing."""
    if (
        git_url is None
        or (listing := github_json(look_up_github(f"{git_url}?recursive=1"), body=_TreeJSON).value) is None
    ):
        return ()
    tree = listing.get("tree", [])
    return tuple(entry["path"] for entry in tree if entry["type"] == "blob")


class _TreeJSON(TypedDict):
    """A tree from the GitHub trees endpoint, listed recursively."""

    tree: NotRequired[list[_TreeEntryJSON]]


# What the contents endpoint answers: the entries of a directory, or the entry of a file.
type _ContentsJSON = list[_ContentJSON] | _ContentJSON


class _ContentJSON(TypedDict):
    """An entry in a GitHub repository's contents listing."""

    name: str
    # Null for an entry that is no file to fetch, such as a directory: pip's root keeps its `news` fragments in one.
    download_url: str | None
    html_url: str | None  # The entry's page on GitHub, which GitHub's schema lets be null
    # The endpoint listing the entry: its tree for a directory, its blob for a file. GitHub's schema lets it be null.
    git_url: str | None
