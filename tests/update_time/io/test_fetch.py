"""Unit tests for the shared HTTP helpers."""

import unittest
from http import HTTPStatus
from typing import Final
from unittest.mock import Mock, patch

import requests

from mutation_time.mutation import kills
from update_time.io.fetch import (
    _failure_reason,
    _fetched_json,
    _frozen,
    _looked_up,
    _SentRequest,
    fetch,
    fetch_json,
    look_up,
    next_page_url,
)
from update_time.io.log import Logger, get_logger
from update_time.primitives.lookup import LookedUp
lazy from update_time.formats.json import JSON

from tests.http_mocks import error_response, mock_response, patch_get, patch_get_response, unparsable_response
from tests.update_time.base_test_cases import LoggingTestCase

_LOG: Final[Logger] = get_logger("fetch")

# A request as the tests send it: its method, its headers, and its JSON payload.
type _Request = tuple[str, dict[str, str], JSON]


class FetchTest(LoggingTestCase):
    """Unit tests for the fetch function."""

    @patch_get()
    def test_ok_response_is_returned(self, mock_get: Mock):
        """Test that an OK response is returned and the timeout is applied."""
        response = mock_response({"key": "value"}, ok=True)
        mock_get.return_value = response
        self.assertIs(response, fetch("https://example.org", _LOG))
        mock_get.assert_called_once_with("https://example.org", timeout=10)

    @patch_get()
    def test_a_second_fetch_of_the_same_request_sends_no_request(self, mock_get: Mock):
        """Test that fetching the same request twice sends one request, and gives its response both times."""
        response = mock_response({}, ok=True)
        mock_get.return_value = response
        self.assertEqual([fetch("https://example.org", _LOG) for _ in range(2)], [response] * 2)
        mock_get.assert_called_once()

    @patch("requests.Session.head")
    def test_method_and_kwargs_are_forwarded(self, mock_head: Mock):
        """Test that the method selects the session method and extra kwargs are forwarded verbatim."""
        response = mock_response({}, ok=True)
        mock_head.return_value = response
        self.assertIs(response, fetch("https://example.org", _LOG, method="head", headers={"A": "b"}))
        mock_head.assert_called_once_with("https://example.org", timeout=10, headers={"A": "b"})

    @patch_get()
    def test_non_ok_response_is_returned_unlogged(self, mock_get: Mock):
        """Test that a non-OK response is returned unlogged, for the caller to inspect its status."""
        response = mock_response({}, ok=False)
        mock_get.return_value = response
        self.assertIs(response, fetch("https://example.org", _LOG))
        self.mock_log.assert_not_called()

    @patch_get()
    def test_timeout_is_logged_and_dropped(self, mock_get: Mock):
        """Test that a timeout is logged and reported as None rather than raised."""
        mock_get.side_effect = requests.exceptions.Timeout
        self.assertIsNone(fetch("https://example.org", _LOG))
        self.assert_timeout_logged("https://example.org")

    @patch_get()
    def test_network_error_is_logged_and_dropped(self, mock_get: Mock):
        """Test that a connection error (or any other network error) is logged and reported as None."""
        error = requests.exceptions.ConnectionError("connection refused")
        mock_get.side_effect = error
        self.assertIsNone(fetch("https://example.org", _LOG))
        self.assert_logged(Logger.request_failed, url="https://example.org", failure=str(error))


class FetchJsonTest(LoggingTestCase):
    """Unit tests for the fetch_json function."""

    @patch_get_response({"key": "value"}, ok=True)
    def test_ok_response_gives_its_json_body(self):
        """Test that an OK response gives its parsed JSON body, and logs nothing."""
        self.assertEqual(fetch_json("https://example.org", _LOG, body=dict[str, str]), LookedUp({"key": "value"}))
        self.mock_log.assert_not_called()

    @kills.append(
        _SentRequest,
        "method: str",
        " = field(compare=False)",
        "a HEAD request is answered with the response to a GET of the same URL",
        case="another method",
    )
    @kills.append(
        _SentRequest,
        "sends: Hashable = field(init=False",
        ", compare=False",
        "a request is answered with the response to one that sent other headers, params, credentials, or payload",
        case="other headers",
    )
    @kills.force_false(
        _frozen,
        "isinstance(value, list | tuple)",
        "a request sending a list, such as OSV's batch of queries, ends the run",
        raises="TypeError: cannot use 'tuple' as a set element (unhashable type: 'list')",
        case="another payload",
    )
    def test_requests_that_differ_each_go_out(self):
        """Test that a second request differing from the first in its method or what it sends is sent, not answered."""
        get: _Request = ("get", {}, None)
        cases: dict[str, tuple[_Request, _Request]] = {
            "another method": (get, ("head", {}, None)),
            "other headers": (get, ("get", {"Accept": "application/json"}, None)),
            "another payload": (("post", {}, {"queries": [1]}), ("post", {}, {"queries": [2]})),
        }
        for case, requests_sent in cases.items():
            with self.subTest(case=case):
                requests_mock = Mock(return_value=mock_response({}, ok=True))
                with (
                    patch("requests.Session.get", requests_mock),
                    patch("requests.Session.head", requests_mock),
                    patch("requests.Session.post", requests_mock),
                ):
                    for method, headers, payload in requests_sent:
                        fetch_json(
                            "https://example.org",
                            _LOG,
                            body=dict[str, str],
                            method=method,
                            headers=headers,
                            json=payload,
                        )
                self.assertEqual(requests_mock.call_count, 2)

    @kills.replace(
        _SentRequest,
        "statuses_meaning_absent: tuple[int, ...] = ()",
        "statuses_meaning_absent: tuple[int, ...] = field(default=(), compare=False)",
        "a status that one caller reads as absent is reported as a failure, or the other way round",
    )
    @patch_get()
    def test_a_response_read_another_way_shares_its_request_and_gives_the_other_reading(self, mock_get: Mock):
        """Test that reading a response raw, as another body type, or with other absent statuses sends nothing."""
        mock_get.return_value = mock_response(["value"], ok=True, url="https://example.org")
        as_list = fetch_json("https://example.org", _LOG, body=list[str])
        as_object = fetch_json("https://example.org", _LOG, body=dict[str, str])
        self.assertEqual(
            (as_list, as_object), (LookedUp(["value"]), LookedUp(None, "the response is of the wrong type"))
        )
        mock_get.return_value = error_response(404, url="https://example.com")
        refused = fetch_json("https://example.com", _LOG, body=dict[str, str])
        absent = fetch_json("https://example.com", _LOG, body=dict[str, str], statuses_meaning_absent=(404,))
        self.assertEqual((refused, absent), (LookedUp(None, "HTTP 404"), LookedUp(None, "HTTP 404", absent=True)))
        self.assertEqual(fetch("https://example.com", _LOG), mock_get.return_value)
        self.assertEqual(mock_get.call_count, 2)

    @patch_get()
    def test_the_headers_are_sent_with_the_request(self, mock_get: Mock):
        """Test that the headers are sent with the request."""
        mock_get.return_value = mock_response({}, ok=True)
        fetch_json("https://example.org", _LOG, body=dict[str, str], headers={"Authorization": "Bearer token"})
        mock_get.assert_called_once_with("https://example.org", timeout=10, headers={"Authorization": "Bearer token"})

    @patch_get(Mock(side_effect=requests.exceptions.Timeout))
    def test_a_failed_request_gives_its_reason_and_is_logged_once(self):
        """Test that a request failing at the transport level gives the reason it failed, and logs one warning."""
        self.assertEqual(
            fetch_json("https://example.org", _LOG, body=dict[str, str]), LookedUp(None, "the request failed")
        )
        self.assert_timeout_logged("https://example.org")

    @patch_get(Mock(return_value=error_response(503, url="https://example.org")))
    def test_a_refused_request_gives_its_status_and_is_logged_once(self):
        """Test that a refusal with a status other than one meaning absent gives the status, and logs one warning."""
        self.assertEqual(
            fetch_json(
                "https://example.org", _LOG, body=dict[str, str], statuses_meaning_absent=(HTTPStatus.NOT_FOUND,)
            ),
            LookedUp(None, "HTTP 503"),
        )
        self.assert_logged(Logger.request_failed, url="https://example.org", failure="HTTP 503 Service Unavailable")

    @patch_get_response(ok=False, status_code=404)
    def test_a_status_meaning_absent_gives_an_absent_lookup_and_logs_nothing(self):
        """Test that a refusal with a status the caller says means absent gives an absent lookup, and logs nothing."""
        self.assertEqual(
            fetch_json(
                "https://example.org", _LOG, body=dict[str, str], statuses_meaning_absent=(HTTPStatus.NOT_FOUND,)
            ),
            LookedUp(None, "HTTP 404", absent=True),
        )
        self.mock_log.assert_not_called()

    @kills.uncache(_fetched_json, "each caller of the same JSON request reads its body, and warns about it, again")
    @patch_get(Mock(return_value=unparsable_response(ok=True, url="https://example.org")))
    def test_a_body_that_is_not_json_gives_its_reason_and_is_logged_once(self):
        """Test that a body that is not JSON gives the reason rather than raising, and one warning for two reads."""
        results = [fetch_json("https://example.org", _LOG, body=dict[str, str]) for _ in range(2)]
        self.assertEqual(results, [LookedUp(None, "the response is not valid JSON")] * 2)
        self.assert_invalid_json_logged("https://example.org")

    @patch_get_response(["value"], ok=True, url="https://example.org")
    def test_a_body_of_another_shape_than_its_body_type_gives_its_reason_and_is_logged_once(self):
        """Test that a JSON body of another shape than its body type declares gives the reason, and logs a warning."""
        reason = "the response is of the wrong type"
        self.assertEqual(fetch_json("https://example.org", _LOG, body=dict[str, str]), LookedUp(None, reason))
        self.assert_invalid_response_logged("https://example.org", reason)


class LookUpTest(LoggingTestCase):
    """Unit tests for the look_up function."""

    @kills.uncache(_looked_up, "each caller of the same request sends it again, and warns about its failure again")
    @patch_get()
    def test_a_second_look_up_of_the_same_request_sends_no_request_and_logs_its_failure_once(self, mock_get: Mock):
        """Test that looking up a refused request twice sends one request, and logs the refusal once."""
        mock_get.return_value = error_response(503, url="https://example.org")
        self.assertEqual([look_up("https://example.org", _LOG) for _ in range(2)], [LookedUp(None, "HTTP 503")] * 2)
        mock_get.assert_called_once()
        self.assert_logged(Logger.request_failed, url="https://example.org", failure="HTTP 503 Service Unavailable")

    @kills.replace(
        _SentRequest,
        "default=None, compare=False",
        "default=None",
        "each GitHub lookup of one URL sends it again, since every lookup passes a callback of its own",
    )
    @patch_get()
    def test_look_ups_with_other_response_callbacks_share_one_request(self, mock_get: Mock):
        """Test that two look-ups differing only in their response callback share one request and its callback."""
        response = mock_response({}, ok=True, status_code=200)
        mock_get.return_value = response
        first, second = Mock(), Mock()
        for on_response in (first, second):
            look_up("https://example.org", _LOG, on_response=on_response)
        mock_get.assert_called_once()
        first.assert_called_once_with(response)
        second.assert_not_called()


class FailureReasonTest(unittest.TestCase):
    """Unit tests for the reason a failed request is reported with."""

    @kills.replace(
        _failure_reason,
        'message = body.get("message", "") if isinstance(body, dict) else ""',
        'message = (body or {}).get("message", "")',
        "an error body that is a JSON list or string ends the run",
        raises="AttributeError: 'list' object has no attribute 'get'",
    )
    def test_a_json_body_other_than_an_object_gives_the_status_alone(self):
        """Test that a JSON body that is a list rather than an object gives the status code alone."""
        self.assertEqual(_failure_reason(error_response(429, ["x"])), "HTTP 429")

    @kills.delete(
        _failure_reason,
        "ValueError",
        "an error body that is not JSON ends the run",
        raises="requests.exceptions.JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
    )
    def test_a_body_that_is_not_json_gives_the_status_alone(self):
        """Test that a body that is not JSON, such as plain text, gives the status code alone."""
        self.assertEqual(_failure_reason(unparsable_response(ok=False, status_code=429)), "HTTP 429")


class NextPageUrlTest(unittest.TestCase):
    """Unit tests for reading the next-page URL from a paginated response's Link header."""

    def test_no_link_header(self):
        """Test that a response without a Link header has no next page."""
        self.assertIsNone(next_page_url(self._response("https://reg.example/v2/lib/tags/list?n=1000")))

    @staticmethod
    def _response(url: str, link: str = "") -> requests.Response:
        """Return a real requests Response with the given URL and (optional) Link header."""
        response = requests.Response()
        response.url = url
        if link:
            response.headers["Link"] = link
        return response

    def test_relative_next_link_is_resolved_against_the_response_url(self):
        """Test that a relative next link (as registries return) is resolved to an absolute URL."""
        response = self._response(
            "https://reg.example/v2/lib/tags/list?n=1000", '</v2/lib/tags/list?last=x>; rel="next"'
        )
        self.assertEqual(next_page_url(response), "https://reg.example/v2/lib/tags/list?last=x")

    def test_only_the_next_relation_is_followed(self):
        """Test that a Link header without a `next` relation (e.g. only `last`) yields no next page."""
        response = self._response("https://reg.example/v2/lib/tags/list", '</v2/lib/tags/list?last=z>; rel="last"')
        self.assertIsNone(next_page_url(response))
