"""The npm registry: the versions of a package, with their changes, publication dates, and deprecations."""

import re
from dataclasses import dataclass
from functools import partial
from typing import Final, NotRequired, TypedDict
lazy from datetime import datetime

from update_time.domain.github_repository import GITHUB, GitHubRepository
from update_time.domain.project import Project, ProjectGetter
from update_time.domain.quarantine import Quarantine, QuarantineMeasure
from update_time.domain.release import Release
from update_time.domain.source import Source, every_dependency
from update_time.domain.vulnerability import Ecosystem
from update_time.domain.yank import Yank
from update_time.io.fetch import fetch_json
from update_time.io.log import Logger, get_logger
from update_time.primitives.lookup import LookedUp
from update_time.primitives.timestamp import parse_timestamp
lazy from update_time.domain.changelog import Changes
lazy from update_time.domain.dependency import PinnedDependency

from .github.changelog import changes_from_changelog_file, changes_from_release
from .github.project import archival

_LOG: Final[Logger] = get_logger("npmjs")

# The npm registry's `time` map carries two bookkeeping entries alongside the per-version publish times.
_TIME_BOOKKEEPING_KEYS: Final[frozenset[str]] = frozenset({"created", "modified"})

# The repository of the placeholder npm publishes for a package that contained malicious code.
_PLACEHOLDER_REPOSITORY: Final[GitHubRepository] = GitHubRepository("npm", "security-holder")

# Matches `github:` in npm's `github:owner/repo` host shorthand.
_HOST_SHORTHAND_RE: Final[re.Pattern[str]] = re.compile(r"^github:")
# Matches npm's bare `owner/repo` shorthand in full, e.g. `bower/bower`. A git URL and git's scp-like
# `git@github.com:owner/repo` never match, since `@` and `:` are outside the character class.
_BARE_SHORTHAND_RE: Final[re.Pattern[str]] = re.compile(r"^[\w.-]+/[\w.-]+$")


class _RepositoryJSON(TypedDict):
    """The repository object a package or a version names in the npm registry's package document."""

    url: NotRequired[str]
    directory: NotRequired[str]  # The directory a monorepo builds the package from


class _VersionJSON(TypedDict):
    """One version of a package, as the npm registry's package document lists it."""

    repository: NotRequired[_RepositoryJSON | str | None]
    # The message the maintainer withdrew the version with, npm's counterpart to a yank. Some versions say false.
    deprecated: NotRequired[str | bool]


class _PackageJSON(TypedDict):
    """The npm registry's document for a package."""

    repository: NotRequired[_RepositoryJSON | str | None]
    time: NotRequired[dict[str, str]]  # The publication timestamp per version
    versions: NotRequired[dict[str, _VersionJSON]]


@dataclass(frozen=True, slots=True, kw_only=True)
class _PackageRepository:
    """Where the npm registry says a package's or a version's code lives: a GitHub repository and a directory in it."""

    repository: GitHubRepository | None = None
    directory: str = ""

    @classmethod
    def from_metadata(cls, repository: _RepositoryJSON | str) -> _PackageRepository:
        """Return the repository a `repository` field names, with the directory it builds the package from."""
        if isinstance(repository, str):
            url, directory = repository, ""
        else:
            url, directory = repository.get("url", ""), repository.get("directory", "")
        # npm's `github:owner/repo` and bare `owner/repo` shorthands name a repository on GitHub.
        url = f"{GITHUB}/{url}" if _BARE_SHORTHAND_RE.match(url) else _HOST_SHORTHAND_RE.sub(f"{GITHUB}/", url)
        return cls(repository=GitHubRepository.from_url(url), directory=directory)


def _get_changes(pinned: PinnedDependency) -> Changes:
    """Return the changelog for the pinned version, or empty string if it can't be fetched or found."""
    package_repository = _PackageRepository.from_metadata((_listed_version(pinned) or {}).get("repository") or "")
    return changes_from_release(package_repository.repository, pinned) or changes_from_changelog_file(
        package_repository.repository, pinned.version, package_repository.directory
    )


def _listed_version(pinned: PinnedDependency) -> _VersionJSON | None:
    """Return the version as the npm registry's package document lists it, or None if the document does not list it."""
    return (_package_metadata(pinned.name) or {}).get("versions", {}).get(pinned.version)


def _package_metadata(package: str) -> _PackageJSON | None:
    """Get the npm registry's package document, or None if it can't be read."""
    return fetch_json(f"https://registry.npmjs.org/{package}", _LOG, body=_PackageJSON).value


def get_publication_datetime(pinned: PinnedDependency) -> datetime | None:
    """Return the datetime the version was published, or None when the registry doesn't date it.

    The registry dates the versions it lists, so one it does not list — a version published moments ago, or one it
    no longer serves — has no date to read.
    """
    return parse_timestamp((_package_metadata(pinned.name) or {}).get("time", {}).get(pinned.version))


def deprecation(pinned: PinnedDependency) -> Yank | None:
    """Return the version's deprecation state as a yank (npm's counterpart to a PyPI yank), or None if unknown.

    Read from the registry document's per-version metadata, where a deprecated version carries a `deprecated`
    message.
    """
    if (listed := _listed_version(pinned)) is None:
        return None
    return Yank.from_flag(flag=listed.get("deprecated"))


def _may_have_a_github_repository(pinned: PinnedDependency) -> bool:
    """Return whether the package has a GitHub repository, or its document could not be read and may name one."""
    return not _repository(pinned.name).absent


@partial(ProjectGetter, may_report_archival=_may_have_a_github_repository)
def project(pinned: PinnedDependency) -> Project:
    """Return the package's newest release on the npm registry, with the archival GitHub declares for its source.

    A quarantined package has neither, since the release and the repository the registry names are the placeholder's.
    """
    if (found := quarantine(pinned)) is not None:
        return Project(quarantine=found)
    return Project(newest=_newest_release(pinned.name), archival=archival(_repository(pinned.name).value))


def quarantine(pinned: PinnedDependency) -> Quarantine | None:
    """Return the package's quarantine, or None where npm did not replace the package with a placeholder."""
    if _repository(pinned.name).value != _PLACEHOLDER_REPOSITORY:
        return None
    return Quarantine(QuarantineMeasure.PLACEHOLDER)


def _repository(package: str) -> LookedUp[GitHubRepository]:
    """Return the GitHub repository the registry names for the package, absent where it names none."""
    if (metadata := _package_metadata(package)) is None:
        return LookedUp(None)
    repository = _PackageRepository.from_metadata(metadata.get("repository") or "").repository
    return LookedUp(repository, absent=repository is None)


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
