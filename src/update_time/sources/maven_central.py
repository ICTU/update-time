"""Maven Central, the repository Update-time reads a Maven artefact's versions and poms from.

Maven Central lists an artefact's directory with every version it holds and the date it published each of them,
so one request fetches them all. Maven's own `maven-metadata.xml` lists versions without publication dates. Beside
each version sits the pom it was published with, which may name the repository the project's source lives in.
"""

import re
from datetime import UTC, datetime
from functools import cache, partial
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

from update_time.domain.changelog import NO_CHANGES, Changes
from update_time.domain.cooldown import within_cooldown
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.project import Project, ProjectGetter, every_project
from update_time.domain.release import Release
from update_time.domain.source import Source
from update_time.domain.vulnerability import Ecosystem
from update_time.formats.xml import FORMAT, parse
from update_time.io.fetch import fetch, look_up, parse_failure
from update_time.io.log import get_logger
from update_time.manifests import pom_xml
from update_time.manifests.pom_xml import coordinates, is_resolved, parent, scm_urls, source_urls
from update_time.primitives.iterables import unique
from update_time.primitives.lookup import LookedUp

from .github.changelog import (
    changes_from_changelog_file,
    changes_from_tagged_release,
    release_tags,
)
from .github.project import archival

if TYPE_CHECKING:
    from collections.abc import Iterator

    from update_time.domain.name import DependencyName
    from update_time.domain.version import VersionString
    from update_time.formats.xml import XmlElement
    from update_time.io.log import Logger

_LOG: Final[Logger] = get_logger("maven central")

# A row of the listing: a version's directory and its date, in GMT. Matching the date by its shape ensures undated
# rows, such as the link to the parent directory, are skipped.
_VERSION_ROW: Final[re.Pattern[str]] = re.compile(
    r"""
    <a\ href="(?P<version>[\w.+-]+)/"[^>]*>[^<]*</a>  # the link to the version's directory
    \s+(?P<published>\d{4}-\d{2}-\d{2}\ \d{2}:\d{2})  # its date
    """,
    re.VERBOSE,
)
_PUBLISHED_FORMAT: Final[str] = "%Y-%m-%d %H:%M"


@partial(ProjectGetter, declares_archival=every_project)
def project(artefact: DependencyName) -> Project:
    """Return the artefact's newest release on Maven Central, with the archival GitHub declares for its source."""
    repository = _repository(artefact).value
    return Project(newest=_newest_release(artefact), archival=None if repository is None else archival(repository))


def _get_changes(artefact: DependencyName, version: VersionString) -> Changes:
    """Return the version's changes, from the release notes the artefact's GitHub repository published for it.

    The changes come from the repository's changelog file when it did not publish a release for the version.
    """
    repository = _repository(artefact).value
    if repository is None:
        return NO_CHANGES
    tags = _release_tags(artefact, repository, version)
    return changes_from_tagged_release(repository, tags) or _changes_from_changelog_file(repository, version)


# The qualifier Maven appends to a version, such as `-jre` or `.Final`, which a repository may leave out of its tags.
_QUALIFIER: Final[re.Pattern[str]] = re.compile(r"[.-][A-Za-z].*$")
# A Maven project may prefix a version's tag with one of these instead of a `v`, as JUnit tags `r6.1.3`.
_VERSION_PREFIXES: Final[tuple[str, ...]] = ("r", "version-", "REL")


def _spellings(version: VersionString) -> tuple[str, str]:
    """Return the spellings a repository may give the version: as Maven spells it, and without its qualifier."""
    return (version, _QUALIFIER.sub("", version))


def _release_tags(artefact: DependencyName, repository: GitHubRepository, version: VersionString) -> list[str]:
    """Return the tags the artefact's repository may release the version under, the version as Maven spells it first.

    A repository may tag a release by the artifact's name, without its group, or by its own name.
    """
    _group_id, artifact_id = pom_xml.coordinates(artefact)
    tags = (
        tag
        for spelling in _spellings(version)
        for tag in [
            *release_tags(artifact_id, spelling, repository.name),
            *(f"{prefix}{spelling}" for prefix in _VERSION_PREFIXES),
        ]
    )
    return unique(tags)


def _changes_from_changelog_file(repository: GitHubRepository, version: VersionString) -> Changes:
    """Return the version's changes from the repository's changelog file, the version as Maven spells it first."""
    for spelling in _spellings(version):
        if changes := changes_from_changelog_file(repository, spelling):
            return changes
    return NO_CHANGES


def _repository(artefact: DependencyName) -> LookedUp[GitHubRepository]:
    """Return the GitHub repository of the artefact's project, read from the pom beside its newest release.

    Where the project's source lives is a fact about the project rather than about a version. A project that moved to
    GitHub names the repository in its later poms alone. Update-time can read a pom only for an artefact it found a
    dated version of. The repository is absent where the poms Update-time read name none on GitHub.
    """
    newest = _newest_release(artefact)
    return LookedUp(None) if newest is None else _pom_repository(artefact, newest.version)


def lacks_a_github_repository(artefact: DependencyName) -> bool:
    """Return whether the poms Update-time reads for the artefact name no GitHub repository.

    Those are the pom beside its newest release, and its parent pom where the pom's `<scm>` does not name a URL. The
    answer is False where Update-time could not read the listing or one of those poms, since a pom it could not read
    may name a GitHub repository.
    """
    return _repository(artefact).absent


def _pom_repository(artefact: DependencyName, version: VersionString) -> LookedUp[GitHubRepository]:
    """Return the GitHub repository the version's pom names, or else the one its parent pom names."""
    pom = _pom(artefact, version)
    if pom is None:
        return LookedUp(None)
    named = _named_repository(pom, artefact)
    if not named.absent:
        return named
    parent_pom = _parent_pom(pom)
    if parent_pom.value is None:
        return LookedUp(None, absent=parent_pom.absent)
    return _named_repository(parent_pom.value, artefact)


def _parent_pom(pom: XmlElement) -> LookedUp[XmlElement]:
    """Return the parent pom to read the repository from, absent where there is none to read.

    There is none where the pom's `<scm>` names a URL of its own, or where the pom does not name a parent.
    """
    if scm_urls(pom):
        return LookedUp(None, absent=True)
    parent_pom = parent(pom)
    return LookedUp(None, absent=True) if parent_pom is None else LookedUp(_pom(parent_pom.name, parent_pom.version))


def _named_repository(pom: XmlElement, artefact: DependencyName) -> LookedUp[GitHubRepository]:
    """Return the GitHub repository the pom names for the artefact, absent where it names none."""
    for url in source_urls(pom, artefact):
        if (repository := GitHubRepository.from_url(url)) is not None and is_resolved(str(repository)):
            return LookedUp(repository)
    return LookedUp(None, absent=True)


@cache
def _pom(artefact: DependencyName, version: VersionString) -> XmlElement | None:
    """Return the pom served beside the artefact's version, or None where it is unserved or unparsable."""
    _group_id, artifact_id = pom_xml.coordinates(artefact)
    url = f"{_artefact_url(artefact)}/{version}/{artifact_id}-{version}.pom"
    response = fetch(url, _LOG)
    if response is None:
        return None
    pom = parse(response.content)
    if pom is None:
        _LOG.invalid_response(url, parse_failure(FORMAT))
    return pom


def _newest_release(artefact: DependencyName) -> Release | None:
    """Return the version Maven Central published most recently with its date, or None where it dates none."""
    return Release.newest(
        Release(match["version"], published)
        for match in _rows(artefact)
        if (published := _published(match["published"])) is not None
    )


def publication(artefact: DependencyName, version: VersionString) -> datetime | None:
    """Return the date Maven Central's listing gives the artefact's version, or None where it does not list it."""
    rows = (row for row in _rows(artefact) if row["version"] == version)
    return next((_published(row["published"]) for row in rows), None)


def versions_held_back(artefact: DependencyName, cooldown_days: int) -> tuple[str, ...]:
    """Return the artefact's versions published inside the cooldown, and the ones whose date does not parse."""
    return tuple(row["version"] for row in _rows(artefact) if _held_back(artefact, row, cooldown_days))


def _held_back(artefact: DependencyName, row: re.Match[str], cooldown_days: int) -> bool:
    """Return whether the cooldown holds the row's version back, which it does where the date does not parse."""
    published = _published(row["published"])
    if published is None:
        _LOG.unreadable_publication_date(artefact, row["version"], row["published"])
        return True
    return within_cooldown(published, cooldown_days)


def _artefact_url(artefact: DependencyName) -> str:
    """Return the URL of the artefact's own directory on Maven Central.

    Maven names an artefact `groupId:artifactId`, and serves it under the group's dots spelled as directories.
    """
    group_id, artifact_id = coordinates(artefact)
    return f"https://repo1.maven.org/maven2/{group_id.replace('.', '/')}/{artifact_id}"


def serves(artefact: DependencyName) -> bool:
    """Return whether Maven Central serves the artefact, which it does unless it answers that it lacks a listing."""
    return not _listing(artefact).absent


def _rows(artefact: DependencyName) -> Iterator[re.Match[str]]:
    """Return the rows of the artefact's listing, none where Update-time could not read the listing."""
    return _VERSION_ROW.finditer(_listing(artefact).value or "")


@cache
def _listing(artefact: DependencyName) -> LookedUp[str]:
    """Return the directory listing Maven Central serves for the artefact, absent where it serves none.

    A project can depend on an artefact Maven Central does not serve, so a missing listing is reported at debug. Any
    other error warns, since the cooldown then held nothing back for an artefact Maven Central does have.
    """
    url = f"{_artefact_url(artefact)}/"
    found = look_up(url, _LOG, statuses_meaning_absent=(HTTPStatus.NOT_FOUND,))
    if found.absent:
        _LOG.unserved_listing(url, found.reason)
        return LookedUp(None, absent=True)
    if (response := found.value) is None:
        return LookedUp(None)
    return LookedUp(response.text)


def _published(published: str) -> datetime | None:
    """Return the date the listing holds for a version, or None where that date does not parse.

    Maven Central dates a row in GMT without naming the zone. The pattern matches the date by its shape, so a
    month or a day outside the calendar reaches this format.
    """
    try:
        return datetime.strptime(published, _PUBLISHED_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return None


SOURCE = Source(project=project, changes=_get_changes, publication_date=publication, ecosystem=Ecosystem.MAVEN)
