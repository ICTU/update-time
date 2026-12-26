"""The GitHub API: authenticated requests, the rate limit they spend, and the listings they fetch."""

import os
from datetime import UTC, datetime
from functools import cache
from typing import Final

from update_time.io.fetch import Response, fetch_json, look_up
from update_time.io.log import Logger, get_logger
lazy from update_time.domain.github_repository import GitHubRepository
lazy from update_time.primitives.lookup import LookedUp

_LOG: Final[Logger] = get_logger("github")

# The environment variable holding the token that authenticates the requests, which raises the rate limit.
TOKEN_VARIABLE: Final[str] = "GITHUB_TOKEN"  # noqa: S105 # nosec: B105

# The GitHub REST API's per-repository base URL: the repository's own endpoint, which the listings hang below.
GITHUB_API: Final[str] = "https://api.github.com/repos"
# GitHub's maximum page size.
PER_PAGE: Final[int] = 100


def listing[Item](
    repository: GitHubRepository, path: str, statuses_meaning_absent: tuple[int, ...] = (), *, body: type[list[Item]]
) -> tuple[Item, ...] | None:
    """Fetch a listing of items under the repository's API path: empty when it lists nothing, None when it failed."""
    if (items := github_json(f"{GITHUB_API}/{repository}/{path}", statuses_meaning_absent, body=body).value) is None:
        return None
    return tuple(items)


def github_json[Body](url: str, statuses_meaning_absent: tuple[int, ...] = (), *, body: type[Body]) -> LookedUp[Body]:
    """Return the JSON body GitHub answers the API URL with, as the body type, or why it can't be read."""
    headers, rate_limit = _authorization()
    return fetch_json(
        url, _LOG, body=body, statuses_meaning_absent=statuses_meaning_absent, rate_limit=rate_limit, headers=headers
    )


def _authorization() -> tuple[dict[str, str], _GitHubRateLimit]:
    """Return the headers authorizing a request where a token is set, and the rate limit the request spends.

    Omitting the authorization header spends rate limit rather than failing, which nothing but an exhausted run
    catches, so every API request takes these headers.
    """
    headers = {"Authorization": f"Bearer {github_token}"} if (github_token := os.environ.get(TOKEN_VARIABLE)) else {}
    return headers, _rate_limit(authenticated="Authorization" in headers)


@cache
def _rate_limit(*, authenticated: bool) -> _GitHubRateLimit:
    """Return the process's rate limit for requests with or without a token."""
    return _GitHubRateLimit(authenticated=authenticated)


class _GitHubRateLimit:
    """The limit GitHub puts on the API requests, reported once each time the run uses it up."""

    def __init__(self, *, authenticated: bool) -> None:
        """Start with requests remaining, for requests with or without a token."""
        self._authenticated = authenticated
        self._reset: datetime | None = None

    def is_used_up(self) -> bool:
        """Return whether GitHub refuses every request until a reset that is still to come."""
        return self._reset is not None and datetime.now(UTC) < self._reset

    def read(self, response: Response) -> None:
        """Read from the response whether the limit is used up, and report it where it is."""
        if response.headers.get("X-RateLimit-Remaining") != "0":
            return
        try:
            limit = int(response.headers["X-RateLimit-Limit"])
            reset = datetime.fromtimestamp(int(response.headers["X-RateLimit-Reset"]), UTC)
        except (KeyError, ValueError) as error:
            _LOG.unreadable_github_rate_limit(error)
            return
        if reset != self._reset:
            self._reset = reset
            _LOG.github_rate_limit_used_up(limit, reset, authenticated=self._authenticated)


def look_up_github(url: str, statuses_meaning_absent: tuple[int, ...] = ()) -> LookedUp[Response]:
    """Look up a GitHub API URL, authenticated where a token is set."""
    headers, rate_limit = _authorization()
    return look_up(url, _LOG, statuses_meaning_absent=statuses_meaning_absent, rate_limit=rate_limit, headers=headers)
