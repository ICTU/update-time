"""jsDelivr CDN (limited to the npm packages referenced from a Sphinx config at the moment).

The version list and per-file Subresource Integrity hashes come from jsDelivr's package API at data.jsdelivr.com.
The publication date used for the cooldown comes from the npm registry, through the `npmjs` source, because
jsDelivr doesn't expose it.
"""

from functools import partial
from typing import Final, NotRequired, TypedDict

lazy from packaging.version import Version

from update_time.domain.cooldown import CooldownWalk, first_eligible
from update_time.domain.dependency import (
    DependencyVersion,
    PinnedDependency,
    Unserved,
)
from update_time.domain.version import VersionString, is_valid, parsed_version
from update_time.io.fetch import fetch_json
from update_time.io.log import Logger, get_logger
from update_time.primitives.lookup import LookedUp
lazy from update_time.domain.bound import NewVersionGetter, VersionBound
lazy from update_time.domain.name import DependencyName

from .npmjs import deprecation, get_publication_datetime

_LOG: Final[Logger] = get_logger("jsdelivr")
_HEADERS: Final[frozendict[str, str]] = frozendict(
    {"User-Agent": "Update-time dependency update tool (https://github.com/ICTU/update-time)"}
)
_JSDELIVR_PACKAGE_API: Final[str] = "https://data.jsdelivr.com/v1/packages/npm"


def version_getter(filename: str) -> NewVersionGetter:
    """Return a new-version getter for the file a jsDelivr URL references.

    The file is part of the reference rather than of the dependency, and the `NewVersionGetter` contract leaves no
    room for it, so each reference closes over its own.
    """

    def get_latest_version(
        pinned: PinnedDependency, version_bound: VersionBound, cooldown_days: int
    ) -> DependencyVersion:
        """Return the latest jsDelivr version published outside the cooldown, with the file's integrity hash.

        The current version comes back unchanged where the referenced file's integrity hash can't be resolved, since
        updating the version without a matching hash would break the Subresource Integrity check.
        """
        if not is_valid(pinned.version):
            return DependencyVersion(version=pinned.version, unserved=Unserved.VERSION)
        candidates = version_bound.candidates(_listed_versions(pinned.name), pinned.version)
        latest = first_eligible(
            candidates,
            lambda version, walk: _eligible_version(pinned, version, filename, walk),
            lambda _: False,
            pinned.version,
            cooldown_days,
        )
        return latest.with_yank_state(pinned.version, partial(deprecation, pinned.name))

    return get_latest_version


def _listed_versions(dependency: DependencyName) -> tuple[Version, ...]:
    """Return the versions jsDelivr lists for the package, or none if the listing can't be read."""
    url = f"{_JSDELIVR_PACKAGE_API}/{dependency}"
    if (listing := fetch_json(url, _LOG, body=_PackageListingJSON, headers=_HEADERS).value) is None:
        return ()
    return tuple(version for entry in listing.get("versions", []) if (version := parsed_version(entry["version"])))


class _PackageListingJSON(TypedDict):
    """jsDelivr's listing of an npm package: the versions it serves."""

    versions: NotRequired[list[_ListedVersionJSON]]


def _eligible_version(
    pinned: PinnedDependency, version: Version, filename: str, walk: CooldownWalk
) -> DependencyVersion | None:
    """Return the version with its integrity hash when it's eligible, or None when it's too fresh or deprecated.

    A version that is eligible but whose referenced file has no integrity hash ends the walk: it returns the current
    version unchanged rather than skipping to an older one, since bumping without a matching hash would break the
    Subresource Integrity check. A version the npm registry dates nowhere counts as too fresh, since a version it
    has yet to date is one it has just received.
    """
    version_string = str(version)
    if (yank := deprecation(pinned.name, version_string)) is not None and yank.yanked:
        return None
    published = get_publication_datetime(pinned.name, version_string)
    if published is None or walk.holds_back(version_string, published):
        return None
    if integrity := integrity_hash(pinned.name, version_string, filename):
        return DependencyVersion(version_string, sha=integrity, publication=LookedUp(published))
    _LOG.no_integrity_hash(pinned.name, version_string, filename)
    return DependencyVersion(version=pinned.version)


def integrity_hash(dependency: DependencyName, version: VersionString, filename: str) -> str:
    """Return the Subresource Integrity hash of the referenced file at the version, or "" if it can't be read.

    The hash must match the file referenced in the URL, not the package's default entry point (which jsDelivr does
    not always list as a hashable file).
    """
    hashes = _file_hashes(dependency, version)
    return f"sha256-{hashes[filename]}" if filename in hashes else ""


def _file_hashes(dependency: DependencyName, version: VersionString) -> frozendict[str, str]:
    """Return the hash of each file jsDelivr lists for the version, or none if the listing can't be read."""
    url = f"{_JSDELIVR_PACKAGE_API}/{dependency}@{version}?structure=flat"
    if (listing := fetch_json(url, _LOG, body=_FileListingJSON, headers=_HEADERS).value) is None:
        return frozendict()
    return frozendict({entry["name"]: entry["hash"] for entry in listing["files"]})


class _FileListingJSON(TypedDict):
    """jsDelivr's flat listing of the files in a version of an npm package."""

    files: list[_ListedFileJSON]


class _ListedVersionJSON(TypedDict):
    """A version in jsDelivr's listing of an npm package."""

    version: str


class _ListedFileJSON(TypedDict):
    """A file in jsDelivr's flat listing: its path, and the base64 of its SHA-256 hash."""

    name: str
    hash: str
