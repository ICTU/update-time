"""Test helpers that simulate an OCI registry, plus Docker Hub."""

import unittest
from enum import Enum, auto
from typing import cast
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse
lazy from collections.abc import Mapping
lazy from datetime import datetime

from update_time.sources.oci import _DOCKER_HUB_OCI_HOST
lazy from update_time.formats.json import JSON

from tests.http_mocks import RequestStub, error_response, mock_response

from .fixtures import DIGEST, PAST_COOLDOWN_DATE
from .sources.docker_hub_answers import docker_tag


class RegistryRequestsMixin(unittest.TestCase):
    """Mix in to patch Session.get and Session.head with one shared mock, exposed as `self.requests`."""

    def setUp(self) -> None:
        """Patch Session.get and Session.head with a single shared mock for the duration of the test."""
        super().setUp()
        self.requests = Mock()
        for target in ("requests.Session.get", "requests.Session.head"):
            patcher = patch(target, self.requests)
            self.addCleanup(patcher.stop)
            patcher.start()


def manifest_url(repository: str, reference: str) -> str:
    """Return the URL ghcr.io serves the manifest at that the tag or digest names."""
    return f"https://ghcr.io/v2/{repository}/manifests/{reference}"


def config_descriptor(digest: str, media_type: str = "application/vnd.oci.image.config.v1+json") -> dict[str, JSON]:
    """Return what a manifest says about the config of its artefact, an image's config by default."""
    return {"mediaType": media_type, "digest": digest}


def blob_url(repository: str, digest: str) -> str:
    """Return the URL ghcr.io serves the blob of the digest at, such as an image's config."""
    return f"https://ghcr.io/v2/{repository}/blobs/{digest}"


def image_config(source: str) -> dict[str, JSON]:
    """Return the config of an image whose label names the source."""
    return {"config": {"Labels": {"org.opencontainers.image.source": source}}}


def registry_serving_one_digest(
    *names: str, digest: str = DIGEST, pushed: datetime | None = PAST_COOLDOWN_DATE
) -> RequestStub:
    """Return a registry whose tags of the names all serve the digest, pushed at the date given."""
    return mock_docker_registry(*(docker_tag(name, digest, tag_last_pushed=pushed) for name in names))


class RepositoryState(Enum):
    """A state of the image's repository that a test can have the registry report: active, archived, or not served."""

    ACTIVE = auto()  # Served, and active on Docker Hub.
    ARCHIVED = auto()  # Served, and archived on Docker Hub.
    UNSERVED = auto()  # Not served at all.


def mock_docker_registry(  # noqa: PLR0913 — what the registry serves
    *tags: dict[str, JSON],
    documents: Mapping[str, dict[str, JSON]] = frozendict(),
    names: list[str] | None = None,
    unavailable: Endpoint | None = None,
    repository: RepositoryState = RepositoryState.ACTIVE,
    challenge: bool = True,
    page_size: int | None = None,
) -> RequestStub:
    """Return a Session.get/.head side effect that mimics an OCI registry plus Docker Hub's proprietary API.

    The documents are what the URLs serve besides: the manifest of a tag or a digest, a config, a GitHub repository.
    """
    by_name = {cast("str", tag["name"]): tag for tag in tags}
    tag_names = list(by_name) if names is None else names

    def get(url: str, *_args: object, **_kwargs: object) -> Mock:
        if url.endswith("/v2/"):  # OCI auth challenge probe.
            return probe_response(url, challenge=challenge)
        if "/token" in url and "/v2/" not in url:  # Token endpoint discovered from the challenge.
            return mock_response({"token": "token"})  # nosec
        if "/tags/list" in url:
            names_ok = unavailable is not Endpoint.TAG_NAMES
            return _tags_list_response(url, tag_names, list_ok=names_ok, page_size=page_size)
        if "/manifests/" in url:
            return _manifest_response(url, by_name, documents)
        if url in documents:
            return mock_response(documents[url])
        return _docker_hub_response(url, tags, by_name, unavailable, repository)

    def unserved(url: str, *_args: object, **_kwargs: object) -> Mock:
        if url.endswith("/v2/") or url.startswith("https://auth.docker.io/"):  # Docker Hub still hands out a token.
            return get(url)
        if "/token" in url:
            return _forbidden(url)
        return _not_found(url) if "/tags?" in url or not challenge else _refusal(url)

    return unserved if repository is RepositoryState.UNSERVED else get


def probe_response(url: str, *, challenge: bool) -> Mock:
    """Answer the OCI `/v2/` auth probe: a `401` challenge pointing at the token endpoint, or `200` when anonymous."""
    if not challenge:  # Anonymous registry: no challenge, so the client proceeds without a token.
        return mock_response({}, ok=True, status_code=200)
    return unauthorized(url, headers={"WWW-Authenticate": _bearer(url)})


def unauthorized(url: str, headers: dict[str, str] | None) -> Mock:
    """Answer a request with a 401, as a registry does for a repository it does not serve or a probe it challenges."""
    return error_response(401, {}, url=url, headers=headers or {})


def _bearer(url: str) -> str:
    """Return the challenge of the registry the URL is on, pointing at the registry's token endpoint."""
    return f'Bearer realm="{token_endpoint(url)}",service="{_host(url)}"'


def token_endpoint(url: str) -> str:
    """Return the token endpoint of the registry the URL is on, which its challenge names as the realm."""
    host = _host(url)
    return "https://auth.docker.io/token" if host == _DOCKER_HUB_OCI_HOST else f"https://{host}/token"


def _host(url: str) -> str:
    """Return the host the URL is on."""
    return url.removeprefix("https://").split("/", maxsplit=1)[0]


class Endpoint(Enum):
    """An endpoint of the registry a test can make unavailable, so the code under test meets that failure."""

    TAG_NAMES = auto()  # The OCI listing of tag names.
    TAG_DIGESTS = auto()  # Docker Hub's listing of every tag with its digest.
    PUSH_DATE = auto()  # Docker Hub's per-tag metadata, which carries the push date.


def _tags_list_response(url: str, tag_names: list[str], *, list_ok: bool, page_size: int | None) -> Mock:
    """Answer `tags/list`: a 503 when `list_ok` is false, else the names — one `page_size` page (with a next link)."""
    if not list_ok:
        return service_unavailable(url)
    if page_size is None:
        return mock_response({"tags": tag_names}, ok=True, status_code=200, url=url)
    last = parse_qs(urlparse(url).query).get("last", [None])[0]  # The name the previous page ended on, if any.
    start = tag_names.index(last) + 1 if last and last in tag_names else 0
    page = tag_names[start : start + page_size]
    links = {"next": {"url": f"?last={page[-1]}", "rel": "next"}} if start + page_size < len(tag_names) else {}
    return mock_response({"tags": page}, ok=True, status_code=200, url=url, links=links)


def service_unavailable(url: str) -> Mock:
    """Answer a request with a 503, as a registry does that cannot serve the request for now."""
    return error_response(503, {}, url=url)


def _manifest_response(url: str, by_name: dict[str, dict[str, JSON]], documents: Mapping[str, dict[str, JSON]]) -> Mock:
    """Answer a manifest request: the document, the tag's digest in the header, or a 404 if both are unknown."""
    tag = by_name.get(url.rsplit("/manifests/", maxsplit=1)[-1], {} if url in documents else None)
    if tag is None:
        return _not_found(url)
    digest = cast("str", tag.get("digest", ""))
    return mock_response(documents.get(url, {}), headers={"Docker-Content-Digest": digest} if digest else {})


def _docker_hub_response(
    url: str,
    tags: tuple[dict[str, JSON], ...],
    by_name: dict[str, dict[str, JSON]],
    unavailable: Endpoint | None,
    repository: RepositoryState,
) -> Mock:
    """Answer a request to Docker Hub's proprietary API: the tag listing, a repository, or a tag's push date."""
    if "/tags?" in url:  # The tag listing: every tag with its digest.
        return _tag_digests_response(url, tags, ok=unavailable is not Endpoint.TAG_DIGESTS)
    if "/namespaces/" in url and "/tags" not in url:  # A request about the repository, rather than about its tags.
        return mock_response({"status_description": "archived" if repository is RepositoryState.ARCHIVED else "active"})
    # A tag's metadata, which carries its push date. Only a tag that resolved a digest gets this far.
    ok = unavailable is not Endpoint.PUSH_DATE
    return mock_response(by_name.get(url.rsplit("/tags/", maxsplit=1)[-1], {})) if ok else service_unavailable(url)


def _tag_digests_response(url: str, tags: tuple[dict[str, JSON], ...], *, ok: bool) -> Mock:
    """Answer Docker Hub's tag listing: the requested page of tags with their digests, or a 503 when unavailable.

    The page and its size are read from the URL, as Docker Hub reads them, and a page that leaves tags unlisted
    carries the `next` URL of the page after it.
    """
    if not ok:
        return service_unavailable(url)
    query = parse_qs(urlparse(url).query)
    page, page_size = int(query.get("page", ["1"])[0]), int(query["page_size"][0])
    start = (page - 1) * page_size
    listed = list(tags)[start : start + page_size]
    more = (
        f"{url.split('?', maxsplit=1)[0]}?page={page + 1}&page_size={page_size}"
        if start + page_size < len(tags)
        else None
    )
    return mock_response({"count": len(tags), "next": more, "results": listed})


def _forbidden(url: str) -> Mock:
    """Answer a request with a 403, as a registry's token endpoint does for a repository the registry does not serve."""
    return error_response(403, {}, url=url)


def _not_found(url: str) -> Mock:
    """Answer a request with a 404, as the registry does for an endpoint or a tag it does not serve."""
    return error_response(404, {}, url=url)


def _refusal(url: str) -> Mock:
    """Answer a request for a repository the registry does not serve, with the challenge the registry sends.

    Docker Hub says the token it handed out does not reach the repository, and ghcr.io adds nothing to its challenge.
    """
    challenge = _bearer(url)
    if _host(url) == _DOCKER_HUB_OCI_HOST:
        challenge += ',error="insufficient_scope"'
    return unauthorized(url, headers={"WWW-Authenticate": challenge})
