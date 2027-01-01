"""What a source reports about the project behind a dependency, and how it gets that report."""

from dataclasses import dataclass
from typing import Final
lazy from collections.abc import Callable

from .staleness import is_stale
lazy from .archival import Archival
lazy from .dependency import PinnedDependency
lazy from .quarantine import Quarantine
lazy from .release import Release


@dataclass(frozen=True)
class Project:
    """What a source reports about the project behind a dependency, rather than about one of its versions."""

    newest: Release | None = None
    archival: Archival | None = None  # None where neither the source nor GitHub says whether the project is archived
    quarantine: Quarantine | None = None  # None where the source does not report one

    def stale_release(self, threshold: int) -> Release | None:
        """Return the newest release when it is old enough to warn about, or None when it is not."""
        newest = self.newest
        return newest if newest is not None and is_stale(newest.published, threshold) else None


# The project of a reference the source reports nothing about.
NO_PROJECT: Final[Project] = Project()


def every_project(_pinned: PinnedDependency) -> bool:
    """Return whether the archival of the dependency's project may be reported, which it may for every one."""
    return True


@dataclass(frozen=True)
class ProjectGetter:
    """How a source gets the project behind a dependency, and for which dependencies it can tell the archival.

    A source that does not declare archival itself can tell it where GitHub declares it for the dependency's repository.
    """

    get: Callable[[PinnedDependency], Project]
    may_report_archival: Callable[[PinnedDependency], bool]

    def __call__(self, pinned: PinnedDependency, /) -> Project:
        """Return what the source reports about the dependency's project."""
        return self.get(pinned)
