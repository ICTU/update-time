"""What GitHub reports about the project behind a repository: its newest release, and whether it is archived."""

from functools import cache, partial
from http import HTTPStatus
from typing import Final, TypedDict

from update_time.domain.archival import Archival, ArchivedSubject
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.project import Project, ProjectGetter, every_project
from update_time.domain.release import Release
from update_time.domain.version import parsed_version
from update_time.io.log import Logger, get_logger
lazy from update_time.domain.dependency import PinnedDependency

from .api import GITHUB_API, github_json
from .tags import TaggedVersion, list_releases, list_tags

_LOG: Final[Logger] = get_logger("github")


@partial(ProjectGetter, may_report_archival=every_project)
def project(pinned: PinnedDependency) -> Project:
    """Return what GitHub reports about the repository the dependency names: its newest release, and its archival."""
    repository = GitHubRepository.of(pinned.name)
    return Project(newest=_newest_release(repository), archival=archival(repository))


def _newest_release(repository: GitHubRepository) -> Release | None:
    """Return the repository's most recently published version with its date, or None if it has none or is unknown.

    Every release counts, pre-releases and backports included, and so does a tag that runs ahead of them. Only that tag
    is dated, since dating a tag costs a commits request. Where the releases or the tags can't be fetched, the newest
    release is unknown, since the listing that failed may hold a newer one.
    """
    if (releases := list_releases(repository)) is None or list_tags(repository) is None:
        return None
    versions = [TaggedVersion.from_release(repository, release) for release in releases]
    if (tag := _newest_tag_beyond_releases(repository)) is not None:
        versions.append(tag)
    return Release.newest(
        Release(version=version.version_string, published=published)
        for version in versions
        if (published := version.publication.value) is not None
    )


def _newest_tag_beyond_releases(repository: GitHubRepository) -> TaggedVersion | None:
    """Return the highest-versioned tag when it runs ahead of every dated release, or None.

    The highest tag may be a pre-release, and so may the dated releases the tag is measured against.
    """
    versioned_tags = [(version, tag) for tag in list_tags(repository) or () if (version := parsed_version(tag["name"]))]
    if not versioned_tags:
        return None
    # The key limits the comparison to the version: at equal versions (a moving `v5` tag next to `v5.0.0`) comparing
    # the whole pair would fail on the tag dicts.
    newest_version, newest_tag = max(versioned_tags, key=lambda versioned_tag: versioned_tag[0])
    release_versions = [
        version
        for release in list_releases(repository) or ()
        if release["published_at"] and (version := parsed_version(release["tag_name"]))
    ]
    if release_versions and newest_version <= max(release_versions):
        return None
    return TaggedVersion.from_tag(repository, newest_tag, release=None)


@cache
def archival(repository: GitHubRepository | None) -> Archival | None:
    """Return what GitHub declares about the repository: whether it is archived, or None where it can't be read.

    The archival of a dependency without a known repository is None as well. A dependency may name a private
    repository, which GitHub answers 404 for, so a 404 is logged at debug.
    """
    if repository is None:
        return None
    url = f"{GITHUB_API}/{repository}"
    found = github_json(url, (HTTPStatus.NOT_FOUND,), body=_GitHubRepositoryJSON)
    if found.absent:
        _LOG.unserved_repository(url, found.reason)
    if (metadata := found.value) is None:
        return None
    return Archival(archived=metadata["archived"], subject=ArchivedSubject.REPOSITORY)


class _GitHubRepositoryJSON(TypedDict):
    """What the GitHub repository endpoint declares about a repository."""

    archived: bool
