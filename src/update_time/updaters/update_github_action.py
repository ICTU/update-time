"""Pin each GitHub Action `uses:` of another repository to a commit, bump it, and warn about a vulnerable version."""

from functools import partial
from typing import Final

from update_time.domain.file_type import GITHUB_WORKFLOWS
from update_time.domain.github_repository import GitHubRepository
from update_time.domain.source import NotLookedUp
from update_time.domain.vulnerability import Ecosystem
from update_time.io.file import rewrite_file
from update_time.io.filesystem import glob_for
from update_time.io.git import remote_repositories
from update_time.io.log import Logger, get_logger
from update_time.manifests.github_workflow import ACTION_REFERENCE, spell_action
from update_time.references.git_ref import PinUpdater
from update_time.references.rewrite import updated_lines
lazy from update_time.domain.dependency import PinnedDependency

_LOG: Final[Logger] = get_logger("github action")


def _scanned_repository_not_looked_up(pinned: PinnedDependency) -> NotLookedUp | None:
    """Return why GitHub is not asked about a workflow or action of the repository a remote names, or None."""
    remotes = {remote.casefold() for remote in remote_repositories()}
    return NotLookedUp.SCANNED_REPOSITORY if GitHubRepository.of(pinned.name).casefold() in remotes else None


_ACTION: Final[PinUpdater] = PinUpdater(
    spell_action, _LOG, ecosystem=Ecosystem.GITHUB_ACTIONS, why_not_looked_up=_scanned_repository_not_looked_up
)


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
        _ACTION.warn_about_vulnerable_references(rewrite_file(yaml_file, pin_the_references, _LOG), ACTION_REFERENCE)


if __name__ == "__main__":
    _update_github_actions()
