"""Pin each GitHub Action `uses:` of another repository to a commit, bump it, and warn about a vulnerable version."""

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from packaging.version import Version

from update_time.domain.file_type import GITHUB_WORKFLOWS
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.source import NotLookedUp
from update_time.domain.vulnerability import Ecosystem
from update_time.io.file import rewrite_file
from update_time.io.filesystem import glob_for
from update_time.io.git import remote_repositories
from update_time.io.log import get_logger
from update_time.manifests.github_workflow import ACTION_REFERENCE, spell_action
from update_time.references.git_ref import PinUpdater, names_a_version
from update_time.references.match import matched_references
from update_time.references.rewrite import updated_lines
from update_time.references.vulnerability import warn_about_vulnerable_dependencies

if TYPE_CHECKING:
    from update_time.domain.dependency import PinnedDependency
    from update_time.domain.reference import Reference
    from update_time.io.log import Logger
    from update_time.primitives.line import Line

_LOG: Final[Logger] = get_logger("github action")


def _scanned_repository_not_looked_up(pinned: PinnedDependency) -> NotLookedUp | None:
    """Return why GitHub is not asked about a workflow or action of the repository a remote names, or None."""
    remotes = {remote.casefold() for remote in remote_repositories()}
    return NotLookedUp.SCANNED_REPOSITORY if GitHubRepository.of(pinned.name).casefold() in remotes else None


_ACTION: Final[PinUpdater] = PinUpdater(
    spell_action, _LOG, ecosystem=Ecosystem.GITHUB_ACTIONS, why_not_looked_up=_scanned_repository_not_looked_up
)


def _versioned_actions(lines: list[Line]) -> list[Reference]:
    """Return each action that names a version, read at that version as the GitHub source spells it.

    So `uses: tj-actions/changed-files@<sha> # v45.0.0` is read at `45.0.0`, and so is the unpinned
    `uses: tj-actions/changed-files@v45.0.0` whose marker holds the update back.
    """
    return [
        replace(reference, current_version=str(Version(reference.current_version)))
        for reference in matched_references(lines, ACTION_REFERENCE)
        if names_a_version(reference)
    ]


def _update_github_actions() -> None:
    """Update the GitHub Actions in all YAML files under the GitHub directory, including composite actions.

    The vulnerability check runs on the lines the rewrite produced, so it checks the version the run settled on.
    """
    pin_the_references = partial(
        updated_lines,
        regexp=ACTION_REFERENCE,
        update_line=_ACTION.update_line,
        logger=_LOG,
        steers_the_update=_ACTION.steers_the_update,
    )
    for yaml_file in glob_for(GITHUB_WORKFLOWS):
        lines = rewrite_file(yaml_file, pin_the_references, _LOG)
        warn_about_vulnerable_dependencies(_versioned_actions(lines), _ACTION.source, _LOG)


if __name__ == "__main__":
    _update_github_actions()
