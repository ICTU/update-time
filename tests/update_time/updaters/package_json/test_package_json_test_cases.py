"""Unit tests for the helpers the tests of the package.json updater share."""

import json
import unittest

from .package_json_test_cases import package_lookup_responses


class PackageLookupResponsesTest(unittest.TestCase):
    """Unit tests for the registry and GitHub answers the tests that log a new version are given."""

    def test_each_lookup_gets_the_answer_for_the_url_it_names(self):
        """Test that each lookup gets the answer for its URL, whichever lookups a cache spared before it."""
        get = package_lookup_responses()
        urls = ["https://api.github.com/repos/package/1.1/releases", "https://registry.npmjs.org/package"]
        in_order = [get(url).json() for url in urls]
        self.assertEqual([get(url).json() for url in reversed(urls)], in_order[::-1])
        self.assertEqual(len({json.dumps(answer) for answer in in_order}), len(urls))

    def test_a_lookup_without_an_answer_fails_the_test(self):
        """Test that a request for a URL the lookups make none of fails, rather than getting another URL's answer."""
        with self.assertRaises(AssertionError):
            package_lookup_responses()("https://api.github.com/repos/package/1.1/commits")
