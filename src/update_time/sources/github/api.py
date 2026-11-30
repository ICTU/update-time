"""The GitHub API: authenticated, cached requests, the rate limit they spend, and the listings they fetch."""

import os
from datetime import UTC, datetime
from functools import cache, partial
from typing import TYPE_CHECKING, Final

from update_time.io.fetch import Response, json_body, look_up
from update_time.io.log import get_logger

if TYPE_CHECKING:
    from update_time.domain.github_repository import GitHubRepository
    from update_time.io.log import Logger
    from update_time.primitives.lookup import LookedUp

_LOG: Final[Logger] = get_logger("github")

# The environment variable holding the token that authenticates the requests, which raises the rate limit.
TOKEN_VARIABLE: Final[str] = "GITHUB_TOKEN"  # noqa: S105 # nosec: B105

# The GitHub REST API's per-repository base URL: the repository's own endpoint, which the listings hang below.
GITHUB_API: Final[str] = "https://api.github.com/repos"
# GitHub's maximum page size.
PER_PAGE: Final[int] = 100


def listing[Item](
    repository: GitHubRepository, path: str, statuses_meaning_absent: tuple[int, ...] = (), *, item: type[Item]
) -> tuple[Item, ...] | None:
    """Fetch a listing of items under the repository's API path: empty when it lists nothing, None when it failed.

    The contents endpoint answers a path naming a file with that file's object, which lists nothing. A type checker
    does not take a union as a body type, so the body type leaves that object out.
    """
    del item
    found = look_up_github(f"{GITHUB_API}/{repository}/{path}", statuses_meaning_absent)
    if (items := github_json(found, body=list[Item]).value) is None:
        return None
    return tuple(items) if isinstance(items, list) else ()


@cache
def look_up_github(url: str, statuses_meaning_absent: tuple[int, ...] = ()) -> LookedUp[Response]:
    """Look up a GitHub API URL once per run, authenticated where a token is set.

    Omitting the authorization header or the cache spends rate limit rather than failing, which nothing but an
    exhausted run catches, so every API request goes through here.
    """
    headers = {"Authorization": f"Bearer {github_token}"} if (github_token := os.environ.get(TOKEN_VARIABLE)) else {}
    on_response = partial(_report_used_up_rate_limit, authenticated="Authorization" in headers)
    return look_up(url, _LOG, statuses_meaning_absent=statuses_meaning_absent, on_response=on_response, headers=headers)


def _report_used_up_rate_limit(response: Response, *, authenticated: bool) -> None:
    """Report when the response says the rate limit of the GitHub API is used up."""
    if response.headers.get("X-RateLimit-Remaining") != "0":
        return
    try:
        limit = int(response.headers["X-RateLimit-Limit"])
        reset = datetime.fromtimestamp(int(response.headers["X-RateLimit-Reset"]), UTC)
    except (KeyError, ValueError) as error:
        _LOG.unreadable_github_rate_limit(error)
        return
    _log_used_up_rate_limit(limit, reset, authenticated=authenticated)


@cache
def _log_used_up_rate_limit(limit: int, reset: datetime, *, authenticated: bool) -> None:
    """Report that GitHub's API rate limit is used up until the reset, once per rate limit window in each process."""
    _LOG.github_rate_limit_used_up(limit, reset, authenticated=authenticated)


@cache
def github_json[Body](found: LookedUp[Response], *, body: type[Body]) -> LookedUp[Body]:
    """Return the JSON body of the response a GitHub lookup found, read once per lookup, so a bad body is logged once.

    `look_up_github` caches each lookup, so the callers of one URL pass the same lookup.
    """
    return json_body(found, _LOG, body=body)
