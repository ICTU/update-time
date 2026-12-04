"""Unit tests for reading the git repository the scan root sits in."""

from contextlib import contextmanager
from typing import TYPE_CHECKING, Final
from unittest.mock import patch

from mutation_time.mutation import kills
from update_time.domain.github_repository import GitHubRepository
from update_time.io.git import remote_repositories
from update_time.primitives.command import Command, Result

from tests.update_time.base_test_cases import CacheClearingTestCase

if TYPE_CHECKING:
    from collections.abc import Generator
    from unittest.mock import Mock


def _remote(name: str, url: str) -> str:
    """Return the lines `git remote -v` prints for the remote: its URL to fetch from and its URL to push to."""
    return f"{name}\t{url} (fetch)\n{name}\t{url} (push)\n"


# What `git remote -v` prints for a repository whose one remote names react/react.
_REACT_REMOTE: Final[str] = _remote("origin", "https://github.com/react/react.git")


class RemoteRepositoriesTest(CacheClearingTestCase):
    """Unit tests for the GitHub repositories the remotes name."""

    @kills.replace(
        remote_repositories,
        "line.split()[1]",
        "line.split()[0]",
        "the remote's name is read as its URL, so the repository its URL names is not found",
    )
    @kills.replace(
        remote_repositories,
        "for line in lines)",
        "for line in lines[:1])",
        "the first remote alone names the scanned repository, so a fork's upstream is pinned",
    )
    @kills.replace(
        remote_repositories,
        "filter(None, (GitHubRepository.from_url(line.split()[1]) for line in lines))",
        "(GitHubRepository.from_url(line.split()[1]) for line in lines)",
        "a remote off GitHub is read as a repository of None",
    )
    def test_each_remote_on_github_names_its_repository(self) -> None:
        """Test that every remote on GitHub names its repository, and that a remote elsewhere names none."""
        remotes = (
            f"{_REACT_REMOTE}{_remote('upstream', 'git@github.com:facebook/react')}"
            f"{_remote('mirror', 'https://gitlab.com/react/react.git')}"
        )
        with _git_printing(remotes) as mock_run:
            repositories = remote_repositories()
        self.assertEqual(
            repositories, frozenset({GitHubRepository("react", "react"), GitHubRepository("facebook", "react")})
        )
        mock_run.assert_called_once_with(Command("git", "remote", "-v"))

    @kills.uncache(remote_repositories, "git is run again for every reference that asks for the remotes")
    def test_remotes_are_read_once(self) -> None:
        """Test that git is run once, however many references ask which repositories the remotes name."""
        with _git_printing(_REACT_REMOTE) as mock_run:
            remote_repositories()
            remote_repositories()
        mock_run.assert_called_once()

    @kills.replace(
        remote_repositories,
        "not inside_git_repository()",
        "False",
        "git is run outside a git repository, which it reports as a warning",
    )
    def test_scan_root_outside_a_git_repository_has_no_remotes(self) -> None:
        """Test that a scan root outside a git repository has empty remotes, and that git is not run."""
        with (
            _git_printing(_REACT_REMOTE) as mock_run,
            patch("update_time.io.git.inside_git_repository", return_value=False),
        ):
            self.assertEqual(remote_repositories(), frozenset())
        mock_run.assert_not_called()


@contextmanager
def _git_printing(remotes: str) -> Generator[Mock]:
    """Patch the scan root inside a git repository, whose `git remote -v` prints the remotes, and yield the runner."""
    with (
        patch("update_time.io.git.inside_git_repository", return_value=True),
        patch("update_time.io.git.run", return_value=Result(remotes, "", succeeded=True)) as mock_run,
    ):
        yield mock_run
