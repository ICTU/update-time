"""Unit tests for the GitHub API module."""

from datetime import UTC, datetime, timedelta
from logging import ERROR, WARNING
from typing import TypedDict
lazy from collections.abc import Mapping
lazy from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.github_repository import GitHubRepository
from update_time.io.log import Logger
from update_time.primitives.lookup import LookedUp
from update_time.primitives.timestamp import utc_date_and_time
from update_time.sources.github.api import (
    GITHUB_API,
    _GitHubRateLimit,
    _rate_limit,
    listing,
    look_up_github,
)

from tests.environment import patch_environ
from tests.http_mocks import error_response, mock_response, patch_get, patch_get_response
from tests.update_time.base_test_cases import CacheClearingTestCase, LoggingTestCase


class GitHubHeadersTest(CacheClearingTestCase):
    """Unit tests for the headers the GitHub API requests carry."""

    @patch_environ({"GITHUB_TOKEN": "pat123"})  # nosec
    @patch_get()
    def test_authorization_header_when_a_token_is_set(self, mock_get: Mock):
        """Test that a request carries a bearer authorization header when GITHUB_TOKEN is set."""
        self.assert_request_headers(mock_get, {"Authorization": "Bearer pat123"})

    def assert_request_headers(self, mock_get: Mock, expected: dict[str, str]) -> None:
        """Assert that a GitHub request carries the expected headers."""
        mock_get.return_value = mock_response({})
        look_up_github(f"{GITHUB_API}/owner/repository")
        self.assertEqual(mock_get.call_args.kwargs["headers"], expected)

    @patch_environ()
    @patch_get()
    def test_no_authorization_header_without_a_token(self, mock_get: Mock):
        """Test that a request carries no authorization header when GITHUB_TOKEN is not set."""
        self.assert_request_headers(mock_get, {})


class GitHubRateLimitTest(LoggingTestCase):
    """Unit tests for warning that GitHub's API rate limit is used up."""

    RESET = datetime(2026, 10, 17, 15, 42, tzinfo=UTC)
    ADVICE = "; set GITHUB_TOKEN to raise it"

    @patch_get()
    def test_a_used_up_rate_limit_is_reported_as_an_error(self, mock_get: Mock):
        """Test that a response saying the rate limit is used up is reported as an error, in the token's form."""
        mock_get.return_value = self.refused_response()
        for case, environment, holder, advice in (
            ("anonymous", {}, "", self.ADVICE),
            ("with a token", {"GITHUB_TOKEN": "a-token"}, " for GITHUB_TOKEN", ""),  # nosec B105
        ):
            with self.subTest(case), patch_environ(environment, clear=True):
                look_up_github(f"{GITHUB_API}/owner/repository")
                self.assert_used_up_rate_limit_logged(holder, advice)

    def refused_response(self, overrides: Mapping[str, str | None] | None = None) -> Mock:
        """Return the 403 GitHub sends, with headers saying the limit of 60 requests is used up until `RESET`.

        An override replaces a header, or leaves it out where its value is None.
        """
        defaults: dict[str, str | None] = {
            "X-RateLimit-Limit": "60",
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(int(self.RESET.timestamp())),
        }
        merged = {**defaults, **(overrides or {})}
        headers = {name: value for name, value in merged.items() if value is not None}
        return error_response(403, {"message": "API rate limit exceeded"}, headers=headers)

    def assert_used_up_rate_limit_logged(self, holder: str = "", advice: str = ADVICE, reset: datetime = RESET) -> None:
        """Assert that the run reported the limit of 60 requests as used up until the reset."""
        self.assert_error_logged(
            Logger.github_rate_limit_used_up,
            limit=60,
            reset=utc_date_and_time(reset),
            holder=holder,
            advice=advice,
        )

    @kills.replace(_GitHubRateLimit.read, "if reset != self._reset:", "if True:")
    @patch_environ()
    @patch_get()
    def test_a_used_up_rate_limit_is_reported_once(self, mock_get: Mock):
        """Test that a process reports the used-up rate limit once, however many responses say so."""
        mock_get.return_value = self.refused_response()
        for name in ("first", "second"):
            look_up_github(f"{GITHUB_API}/owner/{name}")
        self.assertEqual(mock_get.call_count, 2)
        self.assert_used_up_rate_limit_logged()

    @kills.uncache(_rate_limit)
    @patch_environ()
    @patch_get()
    def test_a_used_up_rate_limit_stops_the_requests_until_its_reset(self, mock_get: Mock):
        """Test that Update-time asks GitHub nothing between a response saying the limit is used up and the reset."""
        reset = datetime.now(UTC) + timedelta(hours=1)
        mock_get.return_value = self.refused_response({"X-RateLimit-Reset": str(int(reset.timestamp()))})
        look_up_github(f"{GITHUB_API}/owner/first")
        self.assertEqual(look_up_github(f"{GITHUB_API}/owner/second"), LookedUp(None, "the rate limit is used up"))
        self.assertEqual(mock_get.call_count, 1)
        self.assert_used_up_rate_limit_logged(reset=reset)
        self.assertEqual(len(self.records(WARNING)), 1)  # The first request alone

    @kills.replace(_GitHubRateLimit.read, 'if response.headers.get("X-RateLimit-Remaining") != "0":', "if response.ok:")
    @patch_environ()
    @patch_get()
    def test_a_rate_limit_that_is_not_used_up_is_not_reported(self, mock_get: Mock):
        """Test that a failed response is not reported as a used-up rate limit while requests remain."""
        mock_get.return_value = self.refused_response({"X-RateLimit-Remaining": "59"})
        look_up_github(f"{GITHUB_API}/owner/repository")
        mock_get.assert_called_once()
        self.assertEqual(self.records(ERROR), [])

    @patch_environ()
    @patch_get()
    def test_an_unreadable_rate_limit_header_is_logged_at_debug(self, mock_get: Mock):
        """Test that a rate-limit header that is missing or not a whole number is logged at debug level."""
        for case, overrides, error in (
            ("limit", {"X-RateLimit-Limit": "sixty"}, "invalid literal for int() with base 10: 'sixty'"),
            ("reset", {"X-RateLimit-Reset": "soon"}, "invalid literal for int() with base 10: 'soon'"),
            ("missing limit", {"X-RateLimit-Limit": None}, "'X-RateLimit-Limit'"),
        ):
            with self.subTest(case):
                mock_get.return_value = self.refused_response(overrides)
                look_up_github(f"{GITHUB_API}/owner/repository")
                self.assert_logged(Logger.unreadable_github_rate_limit, error=error)


class ListingTest(LoggingTestCase):
    """Unit tests for the listings the GitHub API serves."""

    @kills.replace(listing, "body=body", "body=list")
    @patch_get_response([{"name": "v1"}, {}], url=f"{GITHUB_API}/owner/repo/tags")
    def test_a_listing_with_an_item_of_another_shape_is_warned_about_and_lists_nothing(self):
        """Test that a listing holding an item of another shape than the item type is warned about, listing nothing."""
        self.assertIsNone(listing(GitHubRepository("owner", "repo"), "tags", body=list[_Item]))
        self.assert_invalid_response_logged(
            f"{GITHUB_API}/owner/repo/tags", 'the response lacks a value at [1]["name"]'
        )


class _Item(TypedDict):
    """An item of a listing, with the key it requires."""

    name: str
