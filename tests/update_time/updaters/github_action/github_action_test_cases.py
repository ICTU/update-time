"""The decorator, fixtures, and helpers the tests of the GitHub Actions updater share."""

from typing import Final
from unittest.mock import (
    Mock,
    _patch,  # simplint: ignore[private-import-path] # no public patcher type
    patch,
)
lazy from collections.abc import Sequence
lazy from contextlib import (
    ContextDecorator,
    _GeneratorContextManager,  # simplint: ignore[private-import-path] # no public type for it
)
lazy from datetime import datetime

from update_time.domain.reference import DriftedPin, DriftKind
from update_time.primitives.location import Location
from update_time.updaters.update_github_action import _update_github_actions
lazy from update_time.domain.github_repository import GitHubRepository
lazy from update_time.formats.json import JSON

from tests.file_mocks import mock_path
from tests.update_time.fixtures import COMMIT_SHA1, COMMIT_SHA2, COMMIT_SHA3, FRESH_DATE, PAST_COOLDOWN_DATE
from tests.update_time.sources.github_answers import (
    github_commits_json,
    github_release_json,
    github_tag_json,
    patch_github,
)
from tests.update_time.sources.osv_answers import no_vulnerabilities, osv_action_entry
from tests.update_time.updaters.fixtures import ADVISORY

# The directives the tests write in a marker, and expect named as what opted a reference in.
ALLOW_HASH_DRIFT: Final[str] = "allow[hash-drift]"
ALLOW_FLOATING_PIN: Final[str] = "allow[floating-pin]"

# As many tags as GitHub lists on its first page, naming neither a version nor a ref a test pins.
FULL_PAGE_OF_TAGS: Final[list[dict[str, JSON]]] = [
    github_tag_json(f"build-{index:03}", COMMIT_SHA3) for index in range(100)
]


# The scan root sits in a git repository without remotes, so no reference names the scanned repository.
_NO_REMOTES: Final[_patch[Mock]] = patch(
    "update_time.updaters.update_github_action.remote_repositories", Mock(return_value=frozenset())
)


def action_advisory(repository: str, *events: dict[str, str]) -> dict[str, JSON]:
    """Return an advisory naming the versions of the repository's actions that the range of the events covers."""
    return ADVISORY | {"affected": [osv_action_entry(repository, *events)]}


# An advisory naming every version of actions/checkout.
CHECKOUT_ADVISORY: Final[dict[str, JSON]] = action_advisory("actions/checkout", {"introduced": "0"})


def patch_github_with_release(
    tag: str, published_at: datetime | None = None, *, archived: bool = False
) -> ContextDecorator:
    """Patch GitHub to serve one release, tag nothing, and point every ref at commit `COMMIT_SHA2`."""
    release = github_release_json(tag, published_at=published_at)
    return patch_github(releases=[release], tags=[], commit=github_commits_json(COMMIT_SHA2), archived=archived)


def patch_github_with_moved_branch(
    tags: Sequence[dict[str, JSON]] = (), comparison_status: str | Mock = "ahead"
) -> _GeneratorContextManager[Mock]:
    """Patch GitHub to serve a branch at `COMMIT_SHA2` inside the cooldown, on top of `COMMIT_SHA3` past it."""
    head = github_commits_json(COMMIT_SHA2, date=FRESH_DATE, parents=[COMMIT_SHA3])
    return patch_github(
        releases=[],
        tags=list(tags),
        commit=head,
        listed_commits=[head, github_commits_json(COMMIT_SHA3, date=PAST_COOLDOWN_DATE)],
        comparison_status=comparison_status,
    )


def scanned_workflow(mock_glob: Mock, workflow: str, *, remotes: frozenset[GitHubRepository] = frozenset()) -> Mock:
    """Run the updater on a workflow file holding the given lines, in a repository with the remotes, and return it."""
    workflow_yml = mock_path(workflow)
    mock_glob.side_effect = [[workflow_yml], []]
    with patch("update_time.updaters.update_github_action.remote_repositories", return_value=remotes):
        _update_github_actions()
    return workflow_yml


def drifted_pin(
    workflow_yml: Mock,
    dependency: str = "actions/checkout",
    version: str = "main",
    new_sha: str = COMMIT_SHA2,
    kind: DriftKind = DriftKind.BRANCH,
) -> DriftedPin:
    """Return the drift of the workflow's first reference, pinned to the old commit, onto the new one by default."""
    return DriftedPin(dependency, version, Location(workflow_yml, 1), COMMIT_SHA1, kind=kind, new_sha=new_sha)


def patch_the_scan[T: type](test_case: T) -> T:
    """Patch each test to scan without remotes or advisories, and hand it a mock glob."""
    return _NO_REMOTES(no_vulnerabilities()(patch("pathlib.Path.glob")(test_case)))
