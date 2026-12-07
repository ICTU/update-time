"""A GitHub repository's version tags, each with the release that carries it, if any."""

from dataclasses import dataclass, replace
from datetime import datetime
from functools import cached_property, partial, total_ordering
from typing import TYPE_CHECKING, Final, NotRequired, TypedDict

from packaging.version import Version

from update_time.domain.changelog import NO_CHANGES, Changes
from update_time.domain.github_repository import GITHUB, GitHubRepository
from update_time.domain.version import is_valid, parsed_version
from update_time.io.log import get_logger
from update_time.primitives.lookup import DeferredLookup, LookedUp
from update_time.primitives.timestamp import parse_timestamp

from .api import PER_PAGE, listing
from .commits import GitRef, commit_date, get_commit

if TYPE_CHECKING:
    from update_time.domain.version import VersionString
    from update_time.io.log import Logger
    from update_time.primitives.lookup import Lookup

_LOG: Final[Logger] = get_logger("github")


class _TaggedCommit(TypedDict):
    """The commit a tag points to, in a GitHub tags endpoint result."""

    sha: str


def highest_version_at(repository: GitHubRepository, sha: str) -> TaggedVersion | None:
    """Return the highest of the commit's version tags that could be an update, or None."""
    tagged = repository_versions(repository) or ()
    return max([version for version in tagged if version.sha == sha and version.is_candidate], default=None)


def repository_versions(repository: GitHubRepository) -> list[TaggedVersion] | None:
    """Return the repository's versions: its tags with their releases, plus the releases whose tag wasn't listed.

    A tag without a release takes the publication date of the first release of the same commit. Both endpoints return
    their first page only, so a release can fall outside the tags listed. None means neither endpoint answered.
    """
    releases = list_releases(repository)
    tags = list_tags(repository)
    if releases is None and tags is None:
        return None
    releases_by_tag = {release["tag_name"]: release for release in releases or ()}
    listed_tags = {tag["name"] for tag in tags or ()}
    tagged_versions = [TaggedVersion.from_tag(repository, tag, releases_by_tag.get(tag["name"])) for tag in tags or ()]
    release_dates_by_sha: dict[str, datetime] = {}
    for published_at, sha in sorted(
        (version.published_at, version.sha) for version in tagged_versions if version.published_at
    ):
        release_dates_by_sha.setdefault(sha, published_at)
    tagged_versions = [
        version if version.has_release else replace(version, published_at=release_dates_by_sha.get(version.sha))
        for version in tagged_versions
    ]
    tagged_versions.extend(
        TaggedVersion.from_release(repository, release)
        for tag_name, release in releases_by_tag.items()
        if tag_name not in listed_tags
    )
    return tagged_versions


def list_releases(repository: GitHubRepository) -> tuple[_ReleaseJSON, ...] | None:
    """Fetch the GitHub releases for a repository, or None when they couldn't be fetched."""
    return listing(repository, f"releases?per_page={PER_PAGE}", body=list[_ReleaseJSON])


class _ReleaseJSON(TypedDict):
    """A release from the GitHub releases endpoint."""

    tag_name: str
    body: NotRequired[str | None]  # Optional in GitHub's schema, and null for a release published without notes
    html_url: str  # The release's page on GitHub
    draft: bool
    prerelease: bool
    published_at: str | None  # None for a draft, which hasn't been published
    created_at: str  # The date of the commit the release's tag points at


def list_tags(repository: GitHubRepository) -> tuple[_TagJSON, ...] | None:
    """Fetch the GitHub tags for a repository, or None when they couldn't be fetched."""
    return listing(repository, f"tags?per_page={PER_PAGE}", body=list[_TagJSON])


class _TagJSON(TypedDict):
    """A tag from the GitHub tags endpoint."""

    name: str
    commit: _TaggedCommit


@total_ordering
@dataclass(frozen=True, kw_only=True)
class TaggedVersion:
    """A version of a GitHub repository, known from its tag, its release, or both."""

    repository: GitHubRepository
    tag_name: str
    body: Changes = NO_CHANGES
    draft: bool = False
    prerelease: bool = False
    published_at: datetime | None = None
    sha: str = ""  # The tagged commit's SHA, when the version came from the tags endpoint (which lists it)
    has_release: bool = True  # False for a version that was tagged but not published as a GitHub release

    @classmethod
    def from_tag(cls, repository: GitHubRepository, tag: _TagJSON, release: _ReleaseJSON | None) -> TaggedVersion:
        """Create a TaggedVersion from a GitHub tags endpoint result, enriched with the tag's release when there is one.

        A tag without a release takes its pre-release flag from its version, such as `v4.0.0-alpha.8`.
        """
        sha = tag["commit"]["sha"]
        if release is not None:
            return replace(cls.from_release(repository, release), sha=sha)
        tag_name = tag["name"]
        prerelease = (version := parsed_version(tag_name)) is not None and version.is_prerelease
        return cls(repository=repository, tag_name=tag_name, prerelease=prerelease, sha=sha, has_release=False)

    @classmethod
    def from_release(cls, repository: GitHubRepository, release: _ReleaseJSON) -> TaggedVersion:
        """Create a TaggedVersion from a GitHub releases endpoint result.

        GitHub renders a release body as Markdown, whatever the repository's own changelog file is written in. A release
        whose tag was moved onto a commit made after its publication takes the commit's date.
        """
        published_at = parse_timestamp(release["published_at"])
        if published_at is not None:
            published_at = max(published_at, datetime.fromisoformat(release["created_at"]))
        return cls(
            repository=repository,
            tag_name=release["tag_name"],
            body=Changes(release.get("body") or "", markdown=True, url=release["html_url"]),
            draft=release["draft"],
            prerelease=release["prerelease"],
            published_at=published_at,
        )

    def __lt__(self, other: TaggedVersion) -> bool:
        """Order by version, and equal versions by how precisely they are spelled."""
        return (self.version, len(self.version.release)) < (other.version, len(other.version.release))

    @property
    def version(self) -> Version:
        """Return the tag's version. Version accepts (and normalizes away) the common `v` prefix."""
        return Version(self.tag_name)

    @property
    def version_string(self) -> VersionString:
        """Return the tag's version without its `v` prefix, leaving a tag that names no version as it is."""
        return str(self.version) if self.has_valid_version else self.tag_name

    @property
    def has_valid_version(self) -> bool:
        """Return whether the tag is a valid version."""
        return is_valid(self.tag_name)

    @property
    def is_candidate(self) -> bool:
        """Return whether this version could be an update: a valid, non-draft, non-prerelease version."""
        return not self.draft and not self.prerelease and self.has_valid_version

    @cached_property
    def commit_sha(self) -> str | None:
        """Return the commit SHA for this version's tag — as listed by the tags endpoint, or fetched — or None."""
        if self.sha:
            return self.sha
        dependency = self.dependency
        found = get_commit(self.repository, self.tag_name)
        if (commit := found.value) is None:
            _LOG.no_commit_sha(
                dependency, self.tag_name, found.reason, f"{GITHUB}/{dependency}/releases/tag/{self.tag_name}"
            )
            return None
        return commit["sha"]

    @property
    def dependency(self) -> str:
        """Return the dependency the version belongs to, named after its repository."""
        return str(self.repository)

    @cached_property
    def publication(self) -> Lookup[datetime]:
        """Look up the publication date, or else, for a tag without a release, the tagged commit's committer date.

        A tag can be created long after its commit, so the committer date can overstate the version's age.
        """
        if self.has_release or self.published_at is not None:
            return LookedUp(self.published_at)
        return DeferredLookup(partial(commit_date, self.repository, self._commit_ref))

    @property
    def _commit_ref(self) -> GitRef:
        """Return the ref the commits endpoint knows the tagged commit by: its listed SHA, or else the tag name."""
        return self.sha or self.tag_name


def lists_every_tag(tags: tuple[_TagJSON, ...]) -> bool:
    """Return whether the listing holds every tag of the repository, as a page with room to spare does."""
    return len(tags) < PER_PAGE
