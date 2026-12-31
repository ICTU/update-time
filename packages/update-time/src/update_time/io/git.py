"""The git repository the scan root sits in."""

from functools import cache

from update_time.domain.github_repository import GitHubRepository
from update_time.primitives.command import Command

from .filesystem import inside_git_repository
from .process import run


@cache
def remote_repositories() -> frozenset[GitHubRepository]:
    """Return the GitHub repositories that the remotes of the scan root's git repository name."""
    if not inside_git_repository():
        return frozenset()
    lines = run(Command("git", "remote", "-v")).stdout.splitlines()
    return frozenset(filter(None, (GitHubRepository.from_url(line.split()[1]) for line in lines)))
