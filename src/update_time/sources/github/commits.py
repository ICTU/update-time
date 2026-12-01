"""A GitHub repository's commits, looked up by the refs that point at them, and their committer dates."""

from http import HTTPStatus
from typing import TYPE_CHECKING, Final, NotRequired, TypedDict

from update_time.primitives.lookup import LookedUp
from update_time.primitives.timestamp import parse_timestamp

from .api import GITHUB_API, github_json, look_up_github

if TYPE_CHECKING:
    from datetime import datetime

    from update_time.domain.github_repository import GitHubRepository

# The GitHub commits endpoint fetches a commit by a tag, a branch, or a commit SHA, which this type names.
type GitRef = str

# GitHub's commits endpoint answers with this status when a ref does not name a commit in the repository.
_NO_COMMIT_BY_THAT_NAME: Final[HTTPStatus] = HTTPStatus.UNPROCESSABLE_ENTITY


class _Committer(TypedDict):
    """The committer of the git commit in a GitHub commits endpoint result."""

    date: NotRequired[str]


class _GitCommit(TypedDict):
    """The git commit inside a GitHub commits endpoint result."""

    committer: _Committer | None


class _ParentJSON(TypedDict):
    """A parent of a commit, in a GitHub commits endpoint result."""

    sha: str


def commit_date(repository: GitHubRepository, ref: GitRef) -> LookedUp[datetime]:
    """Return the committer date of the commit the ref points to."""
    found = get_commit(repository, ref)
    if (commit := found.value) is None:
        return LookedUp(None, found.reason)
    return committer_date(commit)


def get_commit(repository: GitHubRepository, ref: GitRef) -> LookedUp[CommitJSON]:
    """Fetch the commit a tag, branch, or commit SHA names."""
    found = look_up_github(f"{GITHUB_API}/{repository}/commits/{ref}", (_NO_COMMIT_BY_THAT_NAME,))
    return github_json(found, body=CommitJSON)


class CommitJSON(TypedDict):
    """A commit from the GitHub commits endpoint."""

    sha: str
    commit: _GitCommit
    parents: list[_ParentJSON]  # The first is the commit the branch was on when the commit was made or merged


def committer_date(commit: CommitJSON) -> LookedUp[datetime]:
    """Return the commit's committer date."""
    committer = commit["commit"]["committer"]
    if not committer or (committed := parse_timestamp(committer.get("date"))) is None:
        return LookedUp(None, "the commit has no committer date")
    return LookedUp(committed)
