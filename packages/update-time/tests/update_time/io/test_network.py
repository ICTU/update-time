"""Unit tests for the network settings a run inherits."""

import unittest
from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.io import network
from update_time.io.network import _redacted_url, report_network_settings

from tests.environment import patch_environ


class ReportNetworkSettingsTest(unittest.TestCase):
    """Unit tests for logging the network settings."""

    @kills.replace(_redacted_url, "_REDACTED", "part", case="user and password")
    @kills.replace(_redacted_url, "if part is not None", "if parts.password is not None", case="user only")
    @kills.replace(_redacted_url, "{parts.scheme}", "http", case="another scheme")
    @kills.delete(_redacted_url, ' if "://" in url else f"http://{url}"', case="no scheme")
    @kills.replace(
        _redacted_url,
        'address = parts.netloc.rpartition("@")[2]',
        'address = f"{parts.hostname}:{parts.port}"',
        raises="ValueError: Port could not be cast to integer value as 'abc'",
        case="port that is not a number",
    )
    @kills.replace(_redacted_url, "return _UNREADABLE", "return url", case="URL that does not split")
    def test_a_proxy_is_logged_with_its_user_and_password_redacted(self):
        """Test that a proxy is logged as its URL with a user and a password each redacted, or as unreadable."""
        for case, url, logged in (
            (
                "user and password",
                "http://joe:s3cret@proxy.acme.com:3128",
                "http://<redacted>:<redacted>@proxy.acme.com:3128",
            ),
            ("user only", "http://joe@proxy.acme.com:3128", "http://<redacted>@proxy.acme.com:3128"),
            ("another scheme", "socks5://proxy.acme.com:1080", "socks5://proxy.acme.com:1080"),
            ("no scheme", "proxy.acme.com:3128", "http://proxy.acme.com:3128"),
            ("port that is not a number", "http://proxy.acme.com:abc", "http://proxy.acme.com:abc"),
            ("URL that does not split", "http://joe:s3cret@[::1", "<unreadable>"),
        ):
            with self.subTest(case), patch_environ({"HTTPS_PROXY": url}, clear=True):
                logger = Mock()
                report_network_settings(logger)
                logger.network_settings.assert_called_once_with({"https": logged}, "", "")

    @kills.delete(network.report_network_settings, ' os.environ.get("CURL_CA_BUNDLE") or', case="curl only")
    @kills.swap(
        network.report_network_settings, "REQUESTS_CA_BUNDLE", '") or os.environ.get("', "CURL_CA_BUNDLE", case="both"
    )
    def test_the_ca_bundle_is_read_from_requests_ca_bundle_first_and_curl_ca_bundle_second(self):
        """Test that REQUESTS_CA_BUNDLE wins over CURL_CA_BUNDLE, and that CURL_CA_BUNDLE is read without it."""
        for case, environment, ca_bundle in (
            (
                "both",
                {"REQUESTS_CA_BUNDLE": "/etc/ssl/acme.pem", "CURL_CA_BUNDLE": "/etc/ssl/curl.pem"},
                "/etc/ssl/acme.pem",
            ),
            ("curl only", {"CURL_CA_BUNDLE": "/etc/ssl/curl.pem"}, "/etc/ssl/curl.pem"),
        ):
            with self.subTest(case), patch_environ(environment, clear=True):
                logger = Mock()
                report_network_settings(logger)
                self.assertEqual(logger.network_settings.call_args.args[2], ca_bundle)

    def test_nothing_is_logged_below_debug(self):
        """Test that the network settings are not logged when the log does not show debug messages."""
        logger = Mock()
        logger.logs_debug.return_value = False
        with patch_environ({"HTTPS_PROXY": "http://proxy.acme.com:3128"}, clear=True):
            report_network_settings(logger)
        logger.network_settings.assert_not_called()
