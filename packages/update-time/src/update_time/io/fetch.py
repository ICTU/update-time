"""Shared HTTP helpers: the one place the tool reaches the network, as the architecture tests require."""

import threading
from collections.abc import Collection, Hashable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache
from typing import Final, Protocol, TypedDict, Unpack, cast
from urllib.parse import urljoin

import requests

from update_time.formats.json import FORMAT, JSON, JSONPath, shape_problem
from update_time.primitives.lookup import LookedUp

lazy from .log import Logger

# A session reuses its connections. Each thread gets a session of its own, since requests does not document a session
# as thread-safe.
_SESSIONS: Final[threading.local] = threading.local()

type Response = requests.Response
type _Fetched = Response | None


class _RateLimit(Protocol):
    """A source's limit on the number of requests, which its responses report."""

    def is_used_up(self) -> bool:
        """Return whether the source refuses every request for now."""

    def read(self, response: Response) -> None:
        """Read from the response whether the limit is used up."""


class _Request(TypedDict, total=False):
    """What a request sends besides its URL."""

    headers: Mapping[str, str]
    params: Mapping[str, str]
    auth: tuple[str, str] | None
    json: object  # simplint: ignore[imprecise-annotation] # a TypedDict does not fit a JSON type


def fetch_json[Body](  # noqa: PLR0913 — each keyword is a part of the request the caches tell apart
    url: str,
    logger: Logger,
    *,
    body: type[Body],
    method: str = "get",
    statuses_meaning_absent: Collection[int] = (),
    rate_limit: _RateLimit | None = None,
    **request: Unpack[_Request],
) -> LookedUp[Body]:
    """Return the JSON body of the URL's response as the body type, or why the request failed, logged unless absent.

    The body is fetched, read, and logged once per process for each request.
    """
    absent = tuple(statuses_meaning_absent)
    sent = _SentRequest(
        url=url, method=method, statuses_meaning_absent=absent, logger=logger, request=request, rate_limit=rate_limit
    )
    return _fetched_json(sent, body=cast("type", body))


@dataclass(frozen=True, slots=True, kw_only=True)
class _SentRequest:
    """A request as the caches tell it apart: its URL, method, statuses meaning absent, and what it sends."""

    url: str
    method: str
    statuses_meaning_absent: tuple[int, ...] = ()
    sends: Hashable = field(init=False)
    logger: Logger = field(compare=False)
    request: _Request = field(compare=False)
    rate_limit: _RateLimit | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        """Freeze what the request sends, so two requests sending equal values compare equal."""
        object.__setattr__(self, "sends", _frozen(self.request))


def _frozen(value: object) -> Hashable:  # simplint: ignore[imprecise-annotation] # a request sends any JSON value
    """Return the value with each mapping and sequence in it made hashable, so equal values freeze alike."""
    if isinstance(value, Mapping):
        return frozenset((key, _frozen(item)) for key, item in value.items())
    if isinstance(value, list | tuple):
        return tuple(_frozen(item) for item in value)
    return cast("Hashable", value)


@cache
def _fetched_json[Body](sent: _SentRequest, *, body: type[Body]) -> LookedUp[Body]:
    """Return the JSON body of the sent request's response as the body type, or why the request failed."""
    return json_body(_looked_up(sent), sent.logger, body=body)


def json_body[Body](found: LookedUp[Response], logger: Logger, *, body: type[Body]) -> LookedUp[Body]:
    """Return the JSON body of the response the lookup found as the body type, or why there is none.

    A body that isn't JSON, or that lacks the shape the body type declares, is logged.
    """
    if (response := found.value) is None:
        return found.failure()
    try:
        value = response.json()
    except ValueError:  # The body isn't JSON
        return _unreadable(response, logger, parse_failure(FORMAT))
    if problem := shape_problem(value, body):
        return _unreadable(response, logger, _reason(problem))
    return LookedUp(value)


def _unreadable[Body](response: Response, logger: Logger, reason: str) -> LookedUp[Body]:
    """Log why the response's body cannot be read, and return that as the reason there is no body."""
    logger.invalid_response(response.url, reason)
    return LookedUp(None, reason)


def parse_failure(response_format: str) -> str:
    """Return why a response whose body does not parse as the format cannot be read."""
    return _reason(f"is not valid {response_format}")


def _reason(problem: str) -> str:
    """Return the problem of a response's body as the reason the response cannot be read."""
    return f"the response {problem}"


@cache
def _looked_up(sent: _SentRequest) -> LookedUp[Response]:
    """Return the sent request's OK response, or why the request failed, logged unless its status means absent.

    The request is not sent while the rate limit is used up, which the rate limit itself logs.
    """
    if sent.rate_limit is not None and sent.rate_limit.is_used_up():
        return LookedUp(None, "the rate limit is used up")
    response = fetch(sent.url, sent.logger, method=sent.method, **sent.request)
    if response is None:
        return LookedUp(None, failure_reason(None))
    if sent.rate_limit is not None:
        sent.rate_limit.read(response)
    if response.status_code in sent.statuses_meaning_absent:
        return LookedUp(None, failure_reason(response), absent=True)
    if not response.ok:
        sent.logger.request_failed(response.url, reason := failure_reason(response))
        return LookedUp(None, reason)
    return LookedUp(response)


def fetch(
    url: str,
    logger: Logger,
    *,
    method: str = "get",
    **request: Unpack[_Request],
) -> _Fetched:
    """Make an HTTP request and return the response, whatever its status, or None (logged) on a network error.

    The request is made once per process.
    """
    return _fetched(_SentRequest(url=url, method=method, logger=logger, request=request))


@cache
def _fetched(sent: _SentRequest) -> _Fetched:
    """Make the sent request and return the response, whatever its status, or None (logged) on a network error."""
    if not hasattr(_SESSIONS, "session"):
        _SESSIONS.session = requests.Session()
    try:
        response = getattr(_SESSIONS.session, sent.method)(sent.url, timeout=10, **sent.request)
    except requests.exceptions.RequestException as error:
        sent.logger.request_failed(sent.url, failure_reason(error))
        return None
    return response


def failure_reason(response: _Fetched | Exception) -> str:
    """Return why a request failed: a timeout, another error, or the status of its response and any message."""
    if isinstance(response, requests.exceptions.Timeout):
        return "the request timed out"
    if isinstance(response, Exception):
        return str(response)
    if response is None:
        return "the request failed"
    body = None
    with suppress(ValueError):  # A body that isn't JSON has no message to include
        body = response.json()
    message = body.get("message", "") if isinstance(body, dict) else ""
    return f"HTTP {response.status_code} {response.reason}{f', {message}' if message else ''}"


def look_up(
    url: str,
    logger: Logger,
    *,
    method: str = "get",
    statuses_meaning_absent: Collection[int] = (),
    rate_limit: _RateLimit | None = None,
    **request: Unpack[_Request],
) -> LookedUp[Response]:
    """Return the URL's OK response, or why the request failed, logged unless its status means absent.

    The response is looked up and logged once per process for each request.
    """
    absent = tuple(statuses_meaning_absent)
    sent = _SentRequest(
        url=url, method=method, statuses_meaning_absent=absent, logger=logger, request=request, rate_limit=rate_limit
    )
    return _looked_up(sent)


def readable_part[Part](value: JSON, url: str, logger: Logger, *, shape: type[Part], path: JSONPath) -> Part | None:
    """Return the part of the URL's response at the path as the shape, or None after warning where it lacks it."""
    if problem := shape_problem(value, shape, path):
        logger.invalid_response(url, _reason(problem))
        return None
    return cast("Part", value)  # The check has just shown the value to have the shape


def next_page_url(response: Response) -> str | None:
    """Return the next-page URL from a paginated response's `Link` header (RFC 5988), or None if there is none.

    `requests` parses the `Link` header into `response.links`; the next link may be relative (registries commonly
    return a bare path), so it is resolved against the response's own URL.
    """
    if next_link := response.links.get("next"):
        return urljoin(response.url, next_link["url"])
    return None
