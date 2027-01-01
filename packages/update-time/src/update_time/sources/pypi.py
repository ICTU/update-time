"""The Python Package Index: the versions of a package, with their changes, publication dates, and yanks."""

import re
import string
from dataclasses import replace
from enum import StrEnum, auto
from functools import cache, partial
from typing import Final, NotRequired, TypedDict
lazy from datetime import datetime

from packaging.utils import parse_sdist_filename, parse_wheel_filename
lazy from packaging.version import Version

from update_time.domain.archival import Archival
from update_time.domain.changelog import NO_CHANGES, Changes
from update_time.domain.dependency import (
    DependencyVersion,
    PinnedDependency,
)
from update_time.domain.eligibility import CooldownWalk, first_eligible
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.project import Project, ProjectGetter, every_project
from update_time.domain.quarantine import Quarantine, QuarantineMeasure
from update_time.domain.release import Release
from update_time.domain.source import Source, every_dependency
from update_time.domain.version import is_another_build, is_valid, newer_releases, parsed_version, public_version
from update_time.domain.vulnerability import Ecosystem
from update_time.domain.yank import Yank
from update_time.formats.changelog import get_version_changes_from_changelog
from update_time.formats.markdown import is_content_type, is_file
from update_time.io.fetch import failure_reason, fetch, fetch_json
from update_time.io.log import Logger, get_logger
from update_time.primitives.lookup import LookedUp
from update_time.primitives.timestamp import newest_timestamp, parse_timestamp
lazy from update_time.domain.bound import VersionBound

from .github.changelog import (
    changes_from_changelog_file,
    changes_from_release,
    github_to_raw,
)

_LOG: Final[Logger] = get_logger("pypi")

# The PyPI host, serving both the JSON API (`/pypi/…/json`) and the Index API (`/simple/…`).
_PYPI: Final[str] = "https://pypi.org"

# The project-URL labels whose URL is fetched as a changelog file: PEP 753's `changelog` label with its aliases,
# spelled as `_normalized_label` returns them.
_CHANGELOG_URL_LABELS: Final[frozenset[str]] = frozenset({"changelog", "changes", "whatsnew", "history"})
# The project-URL labels whose URL is read as the source repository, likeliest label first: PEP 753's `source` label
# with its aliases, then its `homepage` label. All spelled as `_normalized_label` returns them.
_REPOSITORY_URL_LABELS_BY_RANK: Final[tuple[set[str], ...]] = (
    {"source", "repository", "sourcecode", "github"},
    {"homepage"},
)
_LABEL_NORMALIZATION: Final[frozendict[int, int | None]] = frozendict(
    str.maketrans("", "", string.punctuation + string.whitespace)
)
# Matches a GitHub repository URL wherever it sits in prose, such as the description a project posts to PyPI.
_GITHUB_URL_RE: Final[re.Pattern[str]] = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+")


def _normalized_label(label: str) -> str:
    """Return the project-URL label in the normalized form PEP 753 compares labels in.

    Deleting the punctuation and whitespace and lower-casing what remains makes `Source Code`, `source-code`, and
    `sourcecode` one label.
    """
    return label.translate(_LABEL_NORMALIZATION).lower()


def _repository_rank(label: str) -> int:
    """Return the rank of the project-URL label as a pointer to the source repository, the likeliest ranking lowest.

    A label that is none of the repository labels ranks last, behind every label that is one.
    """
    normalized = _normalized_label(label)
    for rank, labels in enumerate(_REPOSITORY_URL_LABELS_BY_RANK):
        if normalized in labels:
            return rank
    return len(_REPOSITORY_URL_LABELS_BY_RANK)


class _Info(TypedDict):
    """PyPI release info."""

    description: str
    # PyPI answers null for a package that posts a description without saying what markup it wrote it in.
    description_content_type: NotRequired[str | None]
    # PyPI answers null for a package that declares no project URLs.
    project_urls: NotRequired[dict[str, str] | None]


class _ReleaseMetadata(TypedDict):
    """PyPI release metadata."""

    info: _Info


def _project_metadata(package: str) -> _ProjectIndexJSON | None:
    """Get the package's metadata from PyPI's Index API, or None if it can't be read.

    The name is normalized first, so every spelling of one package shares a single request; the index redirects
    the other spellings to that one anyway. The response carries both the available `versions` (PEP 700) and each
    distribution file's `upload-time` (PEP 700).
    """
    url = f"{_PYPI}/simple/{normalized_python_name(package)}/"
    headers = {"Accept": "application/vnd.pypi.simple.v1+json"}
    return fetch_json(url, _LOG, body=_ProjectIndexJSON, headers=headers).value


# A distribution file as PyPI's Index API lists it. Its yank state is false, true, or the reason the file was yanked.
_IndexFileJSON = TypedDict(
    "_IndexFileJSON", {"filename": str, "upload-time": NotRequired[str], "yanked": NotRequired[bool | str]}
)


class _ProjectStatusJSON(TypedDict):
    """The status PEP 792 lets a project declare, with the reason published beside it.

    PEP 792's text spells the status key `state`, where PyPI's Index API documentation shows `status`.
    """

    status: NotRequired[str]
    reason: NotRequired[str | None]


# A project as PyPI's Index API lists it: its versions, its distribution files, and its status.
_ProjectIndexJSON = TypedDict(
    "_ProjectIndexJSON",
    {
        "versions": NotRequired[list[str]],
        "files": NotRequired[list[_IndexFileJSON]],
        "project-status": NotRequired[_ProjectStatusJSON | None],
    },
)


def _versions(package: str) -> list[Version]:
    """Return the releases the index lists under a version `packaging` can read, or none if the index is unreadable."""
    releases = (_project_metadata(package) or {}).get("versions", [])
    return [version for release in releases if (version := parsed_version(release))]


def _newest_release(package: DependencyName) -> Release | None:
    """Return the release the package published most recently, or None when the index dates none it can name.

    The release is read off the distribution files, pre-releases included. So a project that has just shipped a
    pre-release or a back-ported patch is dated by that upload. A file with no upload time is passed over, and so
    is one whose name holds no version, such as the `.egg` and `.exe` files PyPI stopped accepting.
    """
    return Release.newest(
        Release(version=str(version), published=published)
        for file in (_project_metadata(package) or {}).get("files", [])
        if (published := parse_timestamp(file.get("upload-time"))) is not None
        and (version := _distribution_version(file.get("filename", ""))) is not None
    )


class _ProjectStatus(StrEnum):
    """The project statuses PEP 792 defines that Update-time warns about."""

    ARCHIVED = auto()  # The project does not expect another release
    QUARANTINED = auto()  # The project is considered unsafe


@partial(ProjectGetter, may_report_archival=every_project)
def project(pinned: PinnedDependency) -> Project:
    """Return what PyPI reports about the project: its newest release, its archival, and its quarantine."""
    package = pinned.name
    return Project(newest=_newest_release(package), archival=_archival(package), quarantine=_quarantine(package))


def _archival(package: DependencyName) -> Archival | None:
    """Return what PyPI declares about the project: whether it is archived, and the reason published beside it.

    The archival is None where the Index API can't be read.
    """
    if (project_status := _project_status(package)) is None:
        return None
    return Archival(archived=project_status.get("status") == _ProjectStatus.ARCHIVED, reason=_reason(project_status))


def _quarantine(package: DependencyName) -> Quarantine | None:
    """Return the project's quarantine, or None where PyPI does not declare one or the Index API can't be read."""
    project_status = _project_status(package) or {}
    if project_status.get("status") != _ProjectStatus.QUARANTINED:
        return None
    return Quarantine(QuarantineMeasure.FILES_WITHHELD, reason=_reason(project_status))


def _project_status(package: DependencyName) -> _ProjectStatusJSON | None:
    """Return the status PyPI declares for the project, or None where the Index API can't be read."""
    if (metadata := _project_metadata(package)) is None:
        return None
    return metadata.get("project-status") or {}


def _reason(project_status: _ProjectStatusJSON) -> str:
    """Return the reason published beside the status, empty where there is none."""
    return project_status.get("reason") or ""


def _get_latest_version(pinned: PinnedDependency, version_bound: VersionBound, cooldown_days: int) -> DependencyVersion:
    """Return the latest stable release of the package that is available outside the cooldown.

    Returns the current version unchanged when it is invalid or already the latest eligible version. A release that is
    another build than a local version, such as 2.2.0 for 2.1.0+cu118, is not eligible.
    """
    package, current_version = pinned.name, pinned.version
    if not is_valid(current_version):
        return DependencyVersion(version=current_version)
    candidates = newer_releases(_versions(package), current_version)
    latest = first_eligible(
        [version for version in candidates if not is_another_build(current_version, str(version))],
        lambda version, walk: _eligible_release(package, version, walk),
        current_version,
        cooldown_days,
        keeps=lambda version: version_bound.keeps(version, current_version),
        is_offered=lambda version: _is_offered(package, version),
    )
    return latest.with_yank_state(pinned, _yank_state)


def _yank_state(pinned: PinnedDependency) -> Yank | None:
    """Return the version's yank state (PEP 592), or None where the Index API can't be read or doesn't list it.

    The Index API lists each distribution file's yank state (`false`, `true`, or the reason string); a version is
    yanked when one of its files is. Files whose name doesn't parse to a version are skipped. So the Index API lists
    only versions that parse.
    """
    if (version := parsed_version(pinned.version)) is None or version not in _versions(pinned.name):
        return None
    return _yank(_release_files(pinned.name, version))


def _yank(files: list[_IndexFileJSON]) -> Yank:
    """Return the yank state of the release whose distribution files these are: yanked when one of them is."""
    for file in files:
        if yanked := file.get("yanked"):
            return Yank.from_flag(flag=yanked)
    return Yank()


def _release_files(package: str, version: Version) -> list[_IndexFileJSON]:
    """Return the distribution files the Index API lists for the version, or none if the index can't be read."""
    files = (_project_metadata(package) or {}).get("files", [])
    return [file for file in files if _distribution_version(file.get("filename", "")) == version]


@cache
def _distribution_version(filename: str) -> Version | None:
    """Return the version encoded in a distribution filename, or None when it can't be parsed."""
    parse = parse_wheel_filename if filename.endswith(".whl") else parse_sdist_filename
    try:
        return parse(filename)[1]
    except ValueError:  # InvalidWheelFilename, InvalidSdistFilename, and InvalidVersion all subclass ValueError.
        return None


def _is_offered(package: str, version: Version) -> bool:
    """Return whether the index lists distribution files for the release, and does not mark it yanked."""
    files = _release_files(package, version)
    return bool(files) and not _yank(files).yanked


def _eligible_release(package: str, version: Version, walk: CooldownWalk) -> DependencyVersion | None:
    """Return the release as a DependencyVersion when it's eligible, or None when it's undated or held back."""
    latest = str(version)
    published = _upload_time(_release_files(package, version))
    if published is None or walk.holds_back(Release(latest, published)):
        return None
    changes = _get_changes(PinnedDependency(package, latest))
    return DependencyVersion(latest, changes=changes, publication=LookedUp(published))


def _get_changes(pinned: PinnedDependency) -> Changes:
    """Return the changelog for the pinned version of the PyPI package.

    Since there's no standardized way that PyPI packages refer to a changelog, apply several heuristics to find it.
    PyPI does not serve local versions, so one takes the changelog of the release it is a build of.
    """
    pinned = replace(pinned, version=public_version(pinned.version))
    url = f"{_PYPI}/pypi/{pinned.name}/{pinned.version}/json"
    if (metadata := fetch_json(url, _LOG, body=_ReleaseMetadata).value) is None:
        return NO_CHANGES
    info = metadata["info"]
    urls = info.get("project_urls") or {}
    for label, url in urls.items():
        if _normalized_label(label) in _CHANGELOG_URL_LABELS and (
            changelog := _changelog_from_url(url, pinned.version)
        ):
            return changelog
    repository_urls = [url for _, url in sorted(urls.items(), key=lambda item: _repository_rank(item[0]))]
    for url in repository_urls:
        if changelog := changes_from_release(GitHubRepository.from_url(url), pinned):
            return changelog
    if changelog := _changelog_from_description(info, pinned):
        return changelog
    for url in repository_urls:
        if changelog := changes_from_changelog_file(GitHubRepository.from_url(url), pinned.version):
            return changelog
    return NO_CHANGES


def publication_date(pinned: PinnedDependency) -> datetime | None:
    """Return the datetime the version was published, or None if it can't be read or has no distribution files."""
    return _upload_time(_files_of(pinned))


def first_publication_date(pinned: PinnedDependency) -> datetime | None:
    """Return when the first of the version's distribution files was uploaded, or None if it can't be read."""
    return min(filter(None, (parse_timestamp(file.get("upload-time")) for file in _files_of(pinned))), default=None)


def _files_of(pinned: PinnedDependency) -> list[_IndexFileJSON]:
    """Return the distribution files of the version, of which there are none where the version can't be read."""
    return [] if (parsed := parsed_version(pinned.version)) is None else _release_files(pinned.name, parsed)


def _upload_time(files: list[_IndexFileJSON]) -> datetime | None:
    """Return when the newest of the release's distribution files was uploaded, or None if there are none."""
    return newest_timestamp(file.get("upload-time") for file in files)


def _changelog_from_url(url: str, version: str) -> Changes:
    """Get the changelog from the URL.

    Another project's metadata is not the reader's to fix, so a URL its source does not serve is reported at debug
    level rather than warned about. A raw file host labels every file it serves `text/plain`, so the URL's own
    extension answers where the content type does not.
    """
    changelog_response = fetch(github_to_raw(url), _LOG)
    if changelog_response is None:
        return NO_CHANGES
    if not changelog_response.ok:
        _LOG.unserved_changelog(changelog_response.url, failure_reason(changelog_response))
        return NO_CHANGES
    content_type = changelog_response.headers.get("Content-Type", "")
    if content_type.startswith("text/html"):
        return NO_CHANGES
    changes = get_version_changes_from_changelog(changelog_response.text, version)
    return Changes(changes, markdown=is_content_type(content_type) or is_file(url), url=url)


def _changelog_from_description(info: _Info, pinned: PinnedDependency) -> Changes:
    """Get the changelog from the description posted to PyPI, or from the releases of the repository it links."""
    description = info["description"]
    content_type = info.get("description_content_type") or ""
    changes = Changes(
        get_version_changes_from_changelog(description, pinned.version),
        markdown=is_content_type(content_type),
        url=f"{_PYPI}/project/{pinned.name}/{pinned.version}/",
    )
    return changes or _changelog_from_github_url_in_description(description, pinned)


def _changelog_from_github_url_in_description(description: str, pinned: PinnedDependency) -> Changes:
    """Get the changelog from a GitHub URL in the description whose repository carries the package's name.

    A description links the repositories of other projects as well as the package's own, and another project's
    repository can hold a release tagged with the version asked for, whose notes describe that project's release.
    """
    for match in _GITHUB_URL_RE.finditer(description):
        if (repository := GitHubRepository.from_url(match.group())) is not None and _names_the_package(
            repository, pinned.name
        ):
            return changes_from_release(repository, pinned)
    return NO_CHANGES


def _names_the_package(repository: GitHubRepository, package: str) -> bool:
    """Return whether the repository carries the package's name."""
    return normalized_python_name(repository.name) == normalized_python_name(package)


SOURCE: Final[Source] = Source(
    project=project,
    yank=_yank_state,
    changes=_get_changes,
    publication_date=publication_date,
    ecosystem=Ecosystem.PYPI,
    new_version=_get_latest_version,
    dates_versions_of=every_dependency,
)
