"""What a source reports about the project behind a dependency, and how it gets that report."""

from dataclasses import dataclass
from typing import Final
lazy from collections.abc import Callable

from .staleness import is_stale
lazy from .archival import Archival
lazy from .name import DependencyName
lazy from .release import Release


@dataclass(frozen=True)
class Project:
    """What a source reports about the project behind a dependency, rather than about one of its versions."""

    newest: Release | None = None
    archival: Archival | None = None  # None where the source does not say whether it archived the project

    def stale_release(self, threshold: int) -> Release | None:
        """Return the newest release when it is old enough to warn about, or None when it is not."""
        newest = self.newest
        return newest if newest is not None and is_stale(newest.published, threshold) else None


# The project of a reference the source reports nothing about.
NO_PROJECT: Final[Project] = Project()


def every_project(_dependency: DependencyName) -> bool:
    """Return whether the source declares the archival of the dependency's project, which it does for every one."""
    return True


def _no_project(_dependency: DependencyName) -> bool:
    """Return whether the source declares the archival of the dependency's project, which it does for none."""
    return False


@dataclass(frozen=True)
class ProjectGetter:
    """How a source gets the project behind a dependency, and for which dependencies the source declares archival."""

    get: Callable[[DependencyName], Project]
    declares_archival: Callable[[DependencyName], bool] = _no_project

    def __call__(self, dependency: DependencyName, /) -> Project:
        """Return what the source reports about the dependency's project."""
        return self.get(dependency)
