"""Unit tests for the GitHub repository module."""

import unittest

from mutation_time.mutation import kills
from update_time.domain.github_repository import GitHubRepository


class GitHubRepositoryTest(unittest.TestCase):
    """Unit tests for reading the GitHub repository a URL or a dependency names."""

    def test_the_repository_a_url_names(self):
        """Test which GitHub repository a URL names, if any."""
        update_time = GitHubRepository("ICTU", "update-time")
        cases = {
            "https://example.org": None,
            "git@gitlab.com:ICTU/update-time.git": None,
            "https://github.com/ICTU/quality-time": GitHubRepository("ICTU", "quality-time"),
            "https://github.com/ICTU": None,
            "https://github.com/ICTU/": None,
            "git+https://github.com/ICTU/update-time.git": update_time,
            "git+ssh://git@github.com/ICTU/update-time.git": update_time,
            "git@github.com:ICTU/update-time.git": update_time,
            "git@github.com:ICTU/update-time": update_time,
            "https://github.com/ICTU/update-time#readme": update_time,
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(GitHubRepository.from_url(url), expected)

    @kills.delete(
        GitHubRepository.from_url,
        " and path_parts[0] != _GITHUB_SPONSORS_PATH",
        "a GitHub sponsors page is read as the repository `sponsors/<owner>`, which GitHub is then asked about",
    )
    def test_github_sponsors_url(self):
        """Test that a GitHub sponsors URL does not name a repository."""
        self.assertIsNone(GitHubRepository.from_url("https://github.com/sponsors/ICTU"))

    @kills.replace(
        GitHubRepository.of,
        'dependency.split("/")',
        'dependency.split("/", 1)',
        "an action in a subdirectory is looked up as a repository named after its path, which GitHub does not serve",
    )
    def test_a_dependency_in_a_subdirectory_names_the_repository_holding_it(self):
        """Test that a dependency naming a path below a repository names that repository."""
        self.assertEqual(GitHubRepository.of("actions/checkout/sub-action"), GitHubRepository("actions", "checkout"))
