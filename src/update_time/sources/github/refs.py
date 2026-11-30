"""What GitHub says about a ref: the commit it points at, whether it names a tag, and whether a branch moved on."""

from http import HTTPStatus
from typing import TYPE_CHECKING, Final, TypedDict
from urllib.parse import urlencode

from update_time.domain.cooldown import within_cooldown
from update_time.domain.dependency import DependencyVersion
from update_time.domain.github_repository import GitHubRepository
from update_time.io.fetch import next_page_url
from update_time.primitives.lookup import LookedUp

from .api import GITHUB_API, PER_PAGE, github_json, look_up_github
from .commits import CommitJSON, GitRef, committer_date, get_commit
from .tags import highest_version_at, list_tags

if TYPE_CHECKING:
    from update_time.domain.name import DependencyName

# How many pages of a branch's commits are listed at most, and why the branch is left as it is when its newest commit
# older than the cooldown lies deeper.
_MAX_COMMIT_LISTING_PAGES: Final[int] = 5
_BEYOND_THE_COMMITS_EXAMINED: Final[str] = (
    "the branch's newest commit older than the cooldown is not among the "
    f"{_MAX_COMMIT_LISTING_PAGES * PER_PAGE} newest commits examined"
)
# The statuses GitHub's compare endpoint gives a commit that descends from the base, or that diverged from it.
_MOVED_ON: Final[frozenset[str]] = frozenset({"ahead", "diverged"})


def pinned_ref(dependency: DependencyName, ref: GitRef) -> LookedUp[DependencyVersion]:
    """Return the commit the ref points at, named by the highest version tag at it, or else by the ref."""
    repository = GitHubRepository.of(dependency)
    found = get_commit(repository, ref)
    if (commit := found.value) is None:
        return found.failure()
    return LookedUp(_named_commit(repository, ref, commit))


def _named_commit(repository: GitHubRepository, ref: GitRef, commit: CommitJSON) -> DependencyVersion:
    """Return the commit with its committer date, named by the highest version tag at it, or else by the ref."""
    sha, committed = commit["sha"], committer_date(commit)
    if (tagged := highest_version_at(repository, sha)) is None:
        return DependencyVersion(ref, sha=sha, publication=committed)
    return DependencyVersion(tagged.version_string, sha=sha, publication=committed, tag_name=tagged.tag_name)


def newest_commit_past_cooldown(
    dependency: DependencyName, ref: GitRef, cooldown_days: int
) -> LookedUp[DependencyVersion]:
    """Return the newest commit on the ref's own line older than the cooldown, named by its version tag or by the ref.

    The ref's own line runs from its head through the first parent of each commit. So it leaves out the commits of a
    merged branch, however their committers dated them.
    """
    repository = GitHubRepository.of(dependency)
    # Without a cooldown the head is the newest commit, so the listing needs to hold the head alone.
    query = urlencode({"sha": ref, "per_page": PER_PAGE if cooldown_days > 0 else 1})
    url = f"{GITHUB_API}/{repository}/commits?{query}"
    commits: list[CommitJSON] = []
    for _page in range(_MAX_COMMIT_LISTING_PAGES):
        # GitHub answers 404 for a ref, or a repository, that does not exist.
        found = look_up_github(url, (HTTPStatus.NOT_FOUND,))
        if (response := found.value) is None:
            return found.failure()
        if (page := github_json(found, body=list[CommitJSON])).value is None:
            return LookedUp(None, page.reason)
        commits.extend(page.value)
        if (newest := _newest_on_the_line(commits, cooldown_days)) is not None:
            return LookedUp(_named_commit(repository, ref, newest))
        if (next_url := next_page_url(response)) is None:
            return LookedUp(None)
        url = next_url
    return LookedUp(None, _BEYOND_THE_COMMITS_EXAMINED)


def _newest_on_the_line(commits: list[CommitJSON], cooldown_days: int) -> CommitJSON | None:
    """Return the newest commit older than the cooldown on the line from the listing's head, or None if none is listed.

    Without a cooldown the head is the newest commit, whatever date its committer gave it.
    """
    listed = {commit["sha"]: commit for commit in commits}
    commit = commits[0] if commits else None
    while commit is not None and within_cooldown(committer_date(commit).value, cooldown_days):
        parents = commit["parents"]
        commit = listed.get(parents[0]["sha"]) if parents else None
    return commit


def moved_on(dependency: DependencyName, pinned: str, commit: str) -> LookedUp[bool]:
    """Return whether a branch moved on from the pinned commit to the commit, or why GitHub can't compare them.

    A branch moves on by adding commits to its history, or by a force-push that rewrites it.
    """
    repository = GitHubRepository.of(dependency)
    # A comparison lists the commits between the two, which the answer needs none of.
    found = github_json(
        look_up_github(f"{GITHUB_API}/{repository}/compare/{pinned}...{commit}?per_page=1"), body=_ComparisonJSON
    )
    if (comparison := found.value) is None:
        return LookedUp(None, found.reason)
    return LookedUp(comparison["status"] in _MOVED_ON)


class _ComparisonJSON(TypedDict):
    """A comparison of two commits from the GitHub compare endpoint."""

    status: str  # How the head relates to the base: `ahead`, `behind`, `diverged`, or `identical`


def full_sha(dependency: DependencyName, ref: GitRef) -> str | None:
    """Return the full SHA of the commit the ref names, or None when the commit can't be fetched."""
    commit = get_commit(GitHubRepository.of(dependency), ref).value
    return None if commit is None else commit["sha"]


def is_tag(dependency: DependencyName, ref: GitRef) -> bool | None:
    """Return whether the repository has a tag of the ref's name, or None when GitHub refuses to say.

    The listing holds the first page of tags alone, so a ref a full page leaves out is looked up by name.
    """
    repository = GitHubRepository.of(dependency)
    if (tags := list_tags(repository)) is None:
        return None
    if any(tag["name"] == ref for tag in tags):
        return True
    if len(tags) < PER_PAGE:  # A page with room to spare lists every tag
        return False
    return _looked_up_tag(repository, ref)


def _looked_up_tag(repository: GitHubRepository, ref: GitRef) -> bool | None:
    """Return whether GitHub finds a tag of the ref's name once per run, or None when it refuses to say."""
    found = look_up_github(f"{GITHUB_API}/{repository}/git/ref/tags/{ref}", (HTTPStatus.NOT_FOUND,))
    if found.absent:
        return False
    return None if found.value is None else True
