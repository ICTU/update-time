"""npmjs."""

import re
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Final, NotRequired, TypedDict

from update_time.domain.changelog import NO_CHANGES, Changes
from update_time.domain.github_repository import GITHUB, GitHubRepository
from update_time.domain.project import Project, ProjectGetter
from update_time.domain.release import Release
from update_time.domain.source import Source, every_dependency
from update_time.domain.vulnerability import Ecosystem
from update_time.domain.yank import Yank
from update_time.io.fetch import fetch_json
from update_time.io.log import get_logger
from update_time.primitives.timestamp import parse_timestamp

from .github.changelog import changes_from_changelog_file, changes_from_release

if TYPE_CHECKING:
    from datetime import datetime

    from update_time.io.log import Logger

_LOG: Final[Logger] = get_logger("npmjs")

# The npm registry API's base URL.
_REGISTRY: Final[str] = "https://registry.npmjs.org"

# The npm registry's `time` map carries two bookkeeping entries alongside the per-version publish times.
_TIME_BOOKKEEPING_KEYS: Final[frozenset[str]] = frozenset({"created", "modified"})


# Matches `github:` in npm's `github:owner/repo` host shorthand.
_HOST_SHORTHAND_RE: Final[re.Pattern[str]] = re.compile(r"^github:")
# Matches npm's bare `owner/repo` shorthand in full, e.g. `bower/bower`. A git URL and git's scp-like
# `git@github.com:owner/repo` never match, since `@` and `:` are outside the character class.
_BARE_SHORTHAND_RE: Final[re.Pattern[str]] = re.compile(r"^[\w.-]+/[\w.-]+$")


class _RepositoryJSON(TypedDict):
    """The repository object an npm version document names."""

    url: NotRequired[str]
    directory: NotRequired[str]  # The directory a monorepo builds the package from


class _VersionJSON(TypedDict):
    """The npm registry's document for one version of a package."""

    repository: NotRequired[_RepositoryJSON | str]
    # The message the maintainer withdrew the version with, npm's counterpart to a yank
    deprecated: NotRequired[str]


class _PackageJSON(TypedDict):
    """The npm registry's document for a package."""

    time: NotRequired[dict[str, str]]  # The publication timestamp per version
    versions: NotRequired[dict[str, _VersionJSON]]


def _expanded_shorthand(url: str) -> str:
    """Return npm's `github:owner/repo` and bare `owner/repo` shorthands as GitHub URLs, leaving others unchanged."""
    if _BARE_SHORTHAND_RE.match(url):
        return f"{GITHUB}/{url}"
    return _HOST_SHORTHAND_RE.sub(f"{GITHUB}/", url)


@dataclass(frozen=True, slots=True, kw_only=True)
class _PackageRepository:
    """Where an npm version document says the package's code lives: a GitHub repository, and a directory in it."""

    repository: GitHubRepository | None = None
    directory: str = ""

    @classmethod
    def from_metadata(cls, metadata: _VersionJSON) -> _PackageRepository:
        """Return the repository the metadata names, the directory it builds the package from included."""
        repository = metadata.get("repository", "")
        if isinstance(repository, dict):
            url, directory = repository.get("url", ""), repository.get("directory", "")
        else:
            url, directory = repository, ""
        return cls(
            repository=GitHubRepository.from_url(_expanded_shorthand(url) if isinstance(url, str) else ""),
            directory=directory,
        )


@cache
def _get_changes(package: str, version: str) -> Changes:
    """Return the changelog for the package and version, or empty string if it can't be fetched or found."""
    if (metadata := fetch_json(f"{_REGISTRY}/{package}/{version}", _LOG, body=_VersionJSON).value) is None:
        return NO_CHANGES
    package_repository = _PackageRepository.from_metadata(metadata)
    return changes_from_release(package_repository.repository, package, version) or changes_from_changelog_file(
        package_repository.repository, version, package_repository.directory
    )


@cache
def _package_metadata(package: str) -> _PackageJSON | None:
    """Get the npm registry's package document, or None if it can't be read."""
    return fetch_json(f"{_REGISTRY}/{package}", _LOG, body=_PackageJSON).value


def get_publication_datetime(package: str, version: str) -> datetime | None:
    """Return the datetime the version was published, or None when the registry doesn't date it.

    The registry dates the versions it lists, so one it does not list — a version published moments ago, or one it
    no longer serves — has no date to read.
    """
    return parse_timestamp((_package_metadata(package) or {}).get("time", {}).get(version))


def deprecation(package: str, version: str) -> Yank | None:
    """Return the version's deprecation state as a yank (npm's counterpart to a PyPI yank), or None if unknown.

    Read from the registry document's per-version metadata, where a deprecated version carries a `deprecated`
    message.
    """
    if (metadata := _package_metadata(package)) is None:
        return None
    if (listed := metadata.get("versions", {}).get(version)) is None:
        return None
    deprecated = listed.get("deprecated")
    return Yank(yanked=bool(deprecated), reason=deprecated if isinstance(deprecated, str) else "")


@ProjectGetter
def project(package: str) -> Project:
    """Return what the registry reports about the package: its newest release."""
    return Project(newest=_newest_release(package))


def _newest_release(package: str) -> Release | None:
    """Return the version the package published most recently with its date, or None when the registry dates none.

    The release is read from the registry document's `time` map, which dates every version the package published.
    """
    times = (_package_metadata(package) or {}).get("time", {})
    return Release.newest(
        Release(version=version, published=published)
        for version, time in times.items()
        if version not in _TIME_BOOKKEEPING_KEYS and (published := parse_timestamp(time)) is not None
    )


SOURCE: Final[Source] = Source(
    project=project,
    yank=deprecation,
    changes=_get_changes,
    publication_date=get_publication_datetime,
    ecosystem=Ecosystem.NPM,
    dates_versions_of=every_dependency,
)
