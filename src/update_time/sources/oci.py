"""Get the latest available image tags from OCI registries (Docker Hub and others).

This is a generic OCI distribution client: it resolves image references on any registry (Docker Hub, ghcr.io,
mcr.microsoft.com, quay.io, ...) by listing tag names, discovering the registry's auth via the OCI
`WWW-Authenticate` challenge, and reading the digest to pin from the tag's manifest. It also finds the GitHub
repository an image is built from, in the image's annotations and labels. Docker-Hub-specific behavior (the push date
the cooldown and the staleness check rely on, a repository's archival, and credentials that raise the rate limit)
lives in `docker_hub`.
"""

import re
from functools import cache, partial
from http import HTTPStatus
from typing import Final, NotRequired, TypedDict, cast
lazy from collections.abc import Callable, Iterator, Mapping
lazy from datetime import datetime

from update_time.domain.bound import BLOCK_ALL_UPDATES, NO_BOUND, NewVersionGetter, VersionBound
from update_time.domain.dependency import (
    UNDATED,
    DependencyVersion,
    FloatingPin,
    PinnedDependency,
    Unserved,
)
from update_time.domain.eligibility import CooldownWalk, first_eligible
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.image import Image
from update_time.domain.image_tag import DEFAULT_TAG, ImageTag, newest_image_release
from update_time.domain.project import Project, ProjectGetter
from update_time.domain.source import NotLookedUp, Source, every_dependency_looked_up
from update_time.io.fetch import Response, failure_reason, fetch, fetch_json, json_body, look_up, next_page_url
from update_time.io.log import Logger, get_logger
from update_time.manifests.image_reference import VARIABLE
from update_time.primitives.lookup import DeferredLookup, LookedUp, Lookup
lazy from update_time.domain.version import VersionString

from . import docker_hub
from .docker_hub import credentials, last_pushed, newest_pushes, tag_listing
from .github.project import archival

_LOG: Final[Logger] = get_logger("oci")

# The OCI registry host of Docker Hub, which differs from the user-facing `docker.io` alias.
_DOCKER_HUB_OCI_HOST: Final[str] = "registry-1.docker.io"

# The page size for the registry's tag listing. `_tag_names` follows the registry's pagination links, so this only
# sizes the pages, it does not cap how many tags are considered.
_TAGS_PAGE_SIZE: Final[int] = 1000

# Why a page of the tag listing cannot be read: its next link points back at a page the listing read before.
_LINK_TO_A_PAGE_READ: Final[str] = "the response links to a page already read"

# What a registry's challenge says when it refuses the token rather than the repository the token is for.
_AUTHORIZATION_REFUSED: Final[str] = 'error="invalid_token"'

# Media types offered when requesting a manifest, so the registry returns the multi-arch index digest (the
# digest to pin) when the image is multi-arch, and the single image-manifest digest otherwise.
_MANIFEST_MEDIA_TYPES: Final[tuple[str, ...]] = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)


def _on_docker_hub(pinned: PinnedDependency) -> bool:
    """Return whether the pinned image is on Docker Hub, the one registry that dates the tags it serves."""
    return Image.of(pinned.name).on_docker_hub


def _latest_tag(
    pinned: PinnedDependency, version_bound: VersionBound, cooldown_days: int, project_bound: VersionBound = NO_BOUND
) -> DependencyVersion:
    """Return the tag to pin the reference to.

    The digest comes back even when the current version is already the latest, so an unpinned reference can be
    pinned without bumping its version.
    """
    return _resolved_tag(Image.of(pinned.name), pinned.version, version_bound, cooldown_days, project_bound)


def bounded_tag_getter(project_bound: VersionBound) -> NewVersionGetter:
    """Return a getter of the latest tag that both the project's bound and the reference's bound in force keep."""
    return partial(_latest_tag, project_bound=project_bound)


def _resolved_tag(
    image: Image,
    current_tag: VersionString,
    version_bound: VersionBound,
    cooldown_days: int,
    project_bound: VersionBound,
) -> DependencyVersion:
    """Return the tag the run leaves the reference on, with the digest that pins it.

    Keeps the tag's non-numerical parts while upgrading its version. A tag naming a channel rather than a version
    is floating, and resolves to the concrete tag that channel currently serves instead of to a newer one. A
    reference naming no tag equals `latest`, so it resolves the way a floating tag does. A bound narrows the candidates
    by their main version alone, leaving the labels to match as they otherwise would. The reference's bound does not
    drop the current tag, since the reference uses that one already.

    One request lists the tag names, and each candidate examined costs one more, for its digest. On Docker Hub, the
    cooldown costs another for the candidate's push date.
    """
    current = ImageTag(name=current_tag or DEFAULT_TAG)
    if current.is_floating:
        return _resolved_floating_tag(image, current)
    names = _tag_names(image)
    if names.absent:
        return _repository_not_served(current)
    if current.version is None:
        # A tag Update-time can read as neither a version nor a channel, such as `debian:dev-2024`: it names no
        # version to advance, so the tag stands and the digest it serves pins it.
        if (tag := _get_tag(image, current.name)) is None:
            return DependencyVersion(version=current.name, unserved=Unserved.VERSION)
        return DependencyVersion(version=current.name, sha=tag.digest, publication=tag.pushed)
    # An `ignore[update]` leaves the digest unused, so the current tag is not asked for it.
    kept_tag = None if version_bound == BLOCK_ALL_UPDATES else current.name
    candidates = [
        tag
        for tag in (ImageTag(name=name) for name in names.value or [])
        if tag.is_candidate_for(current)
        and project_bound.keeps(tag.sortable_version, current_tag)
        and not tag.is_another_spelling_of(current)
    ]
    return first_eligible(
        candidates,
        lambda candidate, walk: _eligible_tag(image, current, candidate, walk),
        current_tag,
        cooldown_days,
        keeps=lambda candidate: version_bound.keeps(candidate.sortable_version, current_tag),
        is_current=lambda candidate: candidate.name == kept_tag,
    )


def image_source(
    image_not_pulled: Callable[[PinnedDependency], NotLookedUp | None] = every_dependency_looked_up,
) -> Source:
    """Return the source that resolves image tags, and does not look up the images a file does not pull."""
    return Source(
        project=_project,
        new_version=_latest_tag,
        dates_versions_of=_on_docker_hub,
        why_not_looked_up=partial(_image_not_looked_up, image_not_pulled),
    )


def _image_not_looked_up(
    image_not_pulled: Callable[[PinnedDependency], NotLookedUp | None], pinned: PinnedDependency
) -> NotLookedUp | None:
    """Return why no registry is asked about the pinned image, or None when one is."""
    if re.search(VARIABLE, f"{pinned.name}:{pinned.version}"):
        return NotLookedUp.THROUGH_A_VARIABLE
    return image_not_pulled(pinned)


def _resolved_floating_tag(image: Image, current: ImageTag) -> DependencyVersion:
    """Return the concrete tag a floating tag serves, with its digest, or the floating tag unchanged.

    What a floating tag serves is decided by its digest, so its aliases — the tags sharing that digest — are the
    candidates `ImageTag.ranked_aliases` ranks. Docker Hub lists the digest of every tag, so one listing gives them
    all; another registry lists names only, so `_walked_floating_tag` asks it tag by tag instead.
    """
    if not image.on_docker_hub:
        return _walked_floating_tag(image, current)
    if (listing := tag_listing(image.repository, current.name).value) is None:
        return _repository_not_served(current)
    if not (digest := listing.digests.get(current.name)):
        reason_no_version_was_pinned = (
            FloatingPin.NOT_LISTED if listing.examined_all else FloatingPin.NOT_AMONG_EXAMINED
        )
        return _unpinned_floating_tag(current, reason_no_version_was_pinned)
    pushed = listing.pushed(current.name)
    aliases = [ImageTag(name=name) for name, tag_digest in listing.digests.items() if tag_digest == digest]
    if not (ranked := current.ranked_aliases(aliases)):
        return _unpinned_floating_tag(current, FloatingPin.NO_VERSION_TAG, digest, pushed)
    return DependencyVersion(version=ranked[0].name, sha=digest, publication=pushed, floating=FloatingPin.RESOLVED)


# How many tags the walk asks for a manifest at most, so that a repository whose tags the floating tag's image
# sorts below cannot turn one reference into dozens of requests. A floating tag serves a recent image, so its
# concrete tag sorts high among the versions; a walk that reaches this many without a match gives up.
_MAX_FLOATING_TAG_PROBES: Final[int] = 25


def _walked_floating_tag(image: Image, current: ImageTag) -> DependencyVersion:
    """Return the concrete tag serving the floating tag's digest, found by asking the registry tag by tag.

    A registry other than Docker Hub lists tag names without their digests, so each candidate costs a manifest
    request. The walk stops at `_MAX_FLOATING_TAG_PROBES` candidates. The tag names are listed first, since the
    registry refuses that listing for a repository it does not serve.
    """
    names = _tag_names(image)
    if names.absent:
        return _repository_not_served(current)
    digest = _manifest_digest(image, current.name)
    if not digest:
        return _unpinned_floating_tag(current, FloatingPin.NO_MANIFEST)
    ordered = current.ranked_aliases([ImageTag(name=name) for name in names.value or []])
    for candidate in ordered[:_MAX_FLOATING_TAG_PROBES]:
        if _manifest_digest(image, candidate.name) == digest:
            return DependencyVersion(version=candidate.name, sha=digest, floating=FloatingPin.RESOLVED)
    examined_all = len(ordered) <= _MAX_FLOATING_TAG_PROBES
    return _unpinned_floating_tag(
        current, FloatingPin.NO_VERSION_TAG if examined_all else FloatingPin.NO_VERSION_TAG_EXAMINED, digest
    )


def _repository_not_served(current: ImageTag) -> DependencyVersion:
    """Return the tag as it is, on a repository the registry does not serve, so nothing pins or dates it."""
    return DependencyVersion(version=current.name, unserved=Unserved.REPOSITORY)


def _unpinned_floating_tag(
    current: ImageTag, reason: FloatingPin, digest: str = "", pushed: Lookup[datetime] = UNDATED
) -> DependencyVersion:
    """Return the floating tag as it is, carrying why no version was pinned in its place.

    It carries the digest the tag serves, and when the tag was pushed, where those are known.
    """
    return DependencyVersion(
        version=current.name, sha=digest, publication=pushed, floating=reason, unserved=reason.unserved
    )


def _may_report_archival(pinned: PinnedDependency) -> bool:
    """Return whether Docker Hub declares the image's archival, or GitHub may declare it for the image's source."""
    return _on_docker_hub(pinned) or not _source_repository(pinned).absent


@partial(ProjectGetter, may_report_archival=_may_report_archival)
def _project(pinned: PinnedDependency) -> Project:
    """Return the image's newest release and its archival, which GitHub declares for an image outside Docker Hub.

    The newest release is the tag the registry pushed most recently, and is the whole image's, whatever labels its tag
    carries. Only Docker Hub exposes a push date (the OCI protocol doesn't), so an image on another registry is never
    flagged as stale.
    """
    image = Image.of(pinned.name)
    if not image.on_docker_hub:
        return Project(archival=archival(_source_repository(pinned).value))
    return Project(
        newest=newest_image_release(newest_pushes(image.repository)), archival=docker_hub.archival(image.repository)
    )


def _source_repository(pinned: PinnedDependency) -> LookedUp[GitHubRepository]:
    """Return the GitHub repository the pinned image names as its source, absent where the image names none."""
    image = Image.of(pinned.name)
    if _tag_names(image).absent:
        return LookedUp(None, absent=True)
    for described in _descriptions(image, pinned.version or DEFAULT_TAG):
        if described.value is None:
            return described.failure()
        if source := described.value.get("org.opencontainers.image.source"):
            repository = GitHubRepository.from_url(source)
            return LookedUp(repository, absent=repository is None)
    return LookedUp(None, absent=True)


# The media types of an image's config. Another artefact, such as a devcontainer feature, has a config without labels.
_IMAGE_CONFIG_MEDIA_TYPES: Final[frozenset[str]] = frozenset(
    {"application/vnd.oci.image.config.v1+json", "application/vnd.docker.container.image.v1+json"}
)


def _descriptions(image: Image, tag: str) -> Iterator[LookedUp[Mapping[str, str]]]:
    """Yield what the image's manifests say about it in annotations, and then what its config says in labels.

    Each document is requested only when its description is read. The platforms of an image are built from one
    source, so the first one speaks for all.
    """
    manifest = _registry_json(image, f"manifests/{tag}", body=_ManifestJSON)
    yield _annotations(manifest)
    if platforms := (manifest.value or {}).get("manifests"):
        yield LookedUp(platforms[0].get("annotations") or {})
        manifest = _registry_json(image, f"manifests/{platforms[0]['digest']}", body=_ManifestJSON)
        yield _annotations(manifest)
    descriptor = (manifest.value or {}).get("config", {})
    if descriptor.get("mediaType") in _IMAGE_CONFIG_MEDIA_TYPES:
        yield _labels(_registry_json(image, f"blobs/{descriptor['digest']}", body=_ImageConfigJSON))


def _annotations(manifest: LookedUp[_ManifestJSON]) -> LookedUp[Mapping[str, str]]:
    """Return the annotations of the manifest, or why the manifest was not found."""
    return manifest.failure() if manifest.value is None else LookedUp(manifest.value.get("annotations") or {})


def _labels(config: LookedUp[_ImageConfigJSON]) -> LookedUp[Mapping[str, str]]:
    """Return the labels of the image's config, or why the config was not found."""
    if config.value is None:
        return config.failure()
    return LookedUp((config.value.get("config") or {}).get("Labels") or {})


def _registry_json[Body](image: Image, path: str, *, body: type[Body]) -> LookedUp[Body]:
    """Return the JSON at the path under the image's repository, absent where the registry does not serve it."""
    return fetch_json(
        _registry_url(image, path),
        _LOG,
        body=body,
        headers=_manifest_headers(image),
        statuses_meaning_absent=(HTTPStatus.NOT_FOUND,),
    )


class _DescriptorJSON(TypedDict):
    """What a manifest says about a document it refers to."""

    digest: str
    mediaType: NotRequired[str]
    annotations: NotRequired[dict[str, str] | None]


class _ManifestJSON(TypedDict):
    """The manifest of an image, which refers to the image's config, or else to a manifest per platform."""

    annotations: NotRequired[dict[str, str] | None]
    manifests: NotRequired[list[_DescriptorJSON]]
    config: NotRequired[_DescriptorJSON]


class _ContainerJSON(TypedDict):
    """The container settings of an image."""

    Labels: NotRequired[dict[str, str] | None]


class _ImageConfigJSON(TypedDict):
    """The config of an image."""

    config: NotRequired[_ContainerJSON | None]


def _eligible_tag(image: Image, current: ImageTag, candidate: ImageTag, walk: CooldownWalk) -> DependencyVersion | None:
    """Return the candidate, resolved to its digest, when it is eligible, or None when it isn't.

    A cooldown that applies holds back a candidate whose push date Docker Hub failed to report, and every tag between
    it and the current one.
    """
    latest = _get_tag(image, candidate.name)
    if latest is None:
        return None
    report_undated = partial(_LOG.undated_push, image.name, candidate.name, current.name)
    if not walk.past(candidate.name, latest.pushed, report_undated):
        return None
    return DependencyVersion(version=candidate.name, sha=latest.digest, publication=latest.pushed)


def _registry_host(image: Image) -> str:
    """Return the OCI registry API host for the image, which for Docker Hub differs from the `docker.io` alias."""
    return _DOCKER_HUB_OCI_HOST if image.on_docker_hub else cast("str", image.host)


@cache
def _tag_names(image: Image) -> LookedUp[list[str]]:
    """Fetch all tag names for an image from its OCI registry's names-only listing.

    Where the registry refuses the repository, the names are absent. Any other failure is logged, and leaves the
    names listed until then.
    """
    headers = _auth_headers(image)
    url: str | None = _registry_url(image, f"tags/list?n={_TAGS_PAGE_SIZE}")
    names: list[str] = []
    visited: set[str] = set()
    while url:
        visited.add(url)
        response = fetch(url, _LOG, headers=headers)
        if response is None:
            break
        if _refuses_the_repository(response):
            return LookedUp(None, absent=True)
        if not response.ok:
            _LOG.request_failed(response.url, failure_reason(response))
            break
        if (page := json_body(LookedUp(response), _LOG, body=_TagListJSON).value) is None:
            break
        names.extend(page.get("tags") or [])
        if (url := next_page_url(response)) in visited:
            _LOG.invalid_response(response.url, _LINK_TO_A_PAGE_READ)
            break
    return LookedUp(names)


class _TagListJSON(TypedDict):
    """One page of an OCI registry's tag list."""

    tags: NotRequired[list[str] | None]


def _refuses_the_repository(response: Response) -> bool:
    """Return whether the registry answered that it does not serve the repository, rather than refusing the token."""
    if response.status_code == HTTPStatus.NOT_FOUND:
        return True
    challenge = response.headers.get("WWW-Authenticate", "")
    return response.status_code == HTTPStatus.UNAUTHORIZED and _AUTHORIZATION_REFUSED not in challenge


def _get_tag(image: Image, name: str) -> ImageTag | None:
    """Return the tag with the digest its OCI manifest holds, or None when the registry does not serve one.

    The digest comes from the OCI manifest, which works on every registry. Docker Hub's proprietary API reports a push
    date, which the OCI protocol does not expose; see `docker_hub`. So the cooldown applies to a Docker Hub tag alone,
    and the push date is read when the cooldown needs it.
    """
    digest = _manifest_digest(image, name)
    if not digest:
        return None
    if not image.on_docker_hub:
        return ImageTag(name=name, digest=digest)
    return ImageTag(name=name, digest=digest, pushed=DeferredLookup(last_pushed, image.repository, name))


def _manifest_digest(image: Image, tag: str) -> str:
    """Return the digest to pin for an image tag, read from its OCI manifest, or empty string if unavailable.

    A `HEAD` on the manifest returns the canonical digest in the `Docker-Content-Digest` header (the multi-arch
    index digest when the Accept header offers the index/list media types). This works on every OCI registry.
    """
    url = _registry_url(image, f"manifests/{tag}")
    response = look_up(url, _LOG, method="head", headers=_manifest_headers(image)).value
    if response is None:
        return ""
    return response.headers.get("Docker-Content-Digest", "")


def _manifest_headers(image: Image) -> dict[str, str]:
    """Return the headers for requesting a manifest or a config, with the token to pull with, if any."""
    return {"Accept": ", ".join(_MANIFEST_MEDIA_TYPES), **_auth_headers(image)}


def _registry_url(image: Image, path: str) -> str:
    """Return the URL of the path under the image's repository on its registry."""
    return f"https://{_registry_host(image)}/v2/{image.repository}/{path}"


def _auth_headers(image: Image) -> dict[str, str]:
    """Return the Authorization header for pulling from the registry, or no header for anonymous access."""
    # Docker Hub is the only registry Update-time holds credentials for, which raise its rate limit.
    token = _registry_token(_registry_host(image), image.repository, credentials() if image.on_docker_hub else None)
    return {"Authorization": f"Bearer {token}"} if token else {}


def _registry_token(host: str, repository: str, credentials: tuple[str, str] | None = None) -> str | None:
    """Return a pull token for the repository, from the token endpoint the registry's challenge names.

    A registry that does not challenge, such as mcr.microsoft.com, is asked without a token. The credentials, if any,
    authenticate the token request. A 403, as ghcr.io answers for a repository it does not serve, is not logged,
    since the registry refuses the tag names next. Any other failure is logged.
    """
    if (params := _registry_challenge(host)) is None:
        return None  # Anonymous registry (or an unexpected response): proceed without a token.
    realm = params.pop("realm", "")
    params["scope"] = f"repository:{repository}:pull"
    found = fetch_json(
        realm, _LOG, body=_TokenJSON, statuses_meaning_absent=(HTTPStatus.FORBIDDEN,), params=params, auth=credentials
    )
    if (token := found.value) is None:
        return None
    return token.get("token") or token.get("access_token")


_CHALLENGE_PARAMETER_PATTERN: Final[re.Pattern[str]] = re.compile(r'\b(\w++)="([^"]*)"')


def _registry_challenge(host: str) -> dict[str, str] | None:
    """Return the parameters of the bearer challenge the registry answers its probe with, or None if it sends none."""
    probe = fetch(f"https://{host}/v2/", _LOG)
    if probe is None:
        return None
    challenge = probe.headers.get("WWW-Authenticate", "")
    if probe.status_code != HTTPStatus.UNAUTHORIZED or not challenge.lower().startswith("bearer "):
        return None
    # Pull out each `key="value"` pair. The word boundary keeps the scan linear. It rejects a start position inside
    # a run of word characters at once. No match can start there anyway: a match starting at the run's first
    # character spans the same run. The `++` and the `[^"]*` match each pair without giving characters back.
    return dict(_CHALLENGE_PARAMETER_PATTERN.findall(challenge))


class _TokenJSON(TypedDict):
    """A registry's token, under the name `token` or `access_token`."""

    token: NotRequired[str]
    access_token: NotRequired[str]


SOURCE: Final[Source] = image_source()
