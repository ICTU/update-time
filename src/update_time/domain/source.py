"""What a source of releases reports about a dependency, gathered in one record, and why it is not asked."""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from update_time.primitives.lookup import LookedUp

from .changelog import NO_CHANGES
from .dependency import DependencyVersion

if TYPE_CHECKING:
    from collections.abc import Callable

    from .bound import NewVersionGetter
    from .changelog import ChangesGetter
    from .dependency import (
        PinnedDependency,
        PublicationDateGetter,
    )
    from .name import DependencyName
    from .project import ProjectGetter
    from .version import VersionString
    from .vulnerability import Ecosystem
    from .yank import YankGetter


def every_dependency(_pinned: PinnedDependency) -> bool:
    """Return whether the source dates the versions of the dependency, which it does whichever dependency it is."""
    return True


def _no_dependency(_pinned: PinnedDependency) -> bool:
    """Return whether the source dates the versions of the dependency, which it does for none."""
    return False


def every_dependency_looked_up(_pinned: PinnedDependency) -> NotLookedUp | None:
    """Return why the source is not asked about the dependency, which it is for every dependency."""
    return None


@dataclass(frozen=True)
class Source:
    """A source's getters of what it reports about a dependency, and the ecosystem of its advisories.

    Each getter is None where the source does not offer it. `dates_versions_of` tells the dependencies whose versions
    the source dates from the rest, and `why_not_looked_up` says why the source is not asked about a dependency.
    `adopts_hash_drift` is False for a source whose drifted hashes Update-time never adopts.
    """

    project: ProjectGetter | None = None
    yank: YankGetter | None = None
    changes: ChangesGetter | None = None
    publication_date: PublicationDateGetter | None = None
    ecosystem: Ecosystem | None = None
    new_version: NewVersionGetter | None = None
    dates_versions_of: Callable[[PinnedDependency], bool] = _no_dependency
    why_not_looked_up: Callable[[PinnedDependency], NotLookedUp | None] = every_dependency_looked_up
    adopts_hash_drift: bool = True

    def reports_yanks(self, _pinned: PinnedDependency) -> bool:
        """Return whether the source reports the dependency's yanks, which it does where it has a yank getter."""
        return self.yank is not None

    def reports_archival(self, pinned: PinnedDependency) -> bool:
        """Return whether the source declares the dependency's archival, where it is asked about the dependency."""
        return (
            self.project is not None
            and self.project.declares_archival(pinned.name)
            and self.why_not_looked_up(pinned) is None
        )

    def reports_vulnerabilities(self, pinned: PinnedDependency) -> bool:
        """Return whether OSV holds advisories for the dependency, where the source has an ecosystem and is asked."""
        return self.ecosystem is not None and self.why_not_looked_up(pinned) is None

    def reports_publication_dates(self, pinned: PinnedDependency) -> bool:
        """Return whether the source dates the dependency's versions, where it is asked about the dependency."""
        return self.dates_versions_of(pinned) and self.why_not_looked_up(pinned) is None

    def why_never_updated(self, pinned: PinnedDependency) -> NotLookedUp | None:
        """Return why the source never updates the dependency whatever its marker says, or None where it may.

        A build argument shared with a `FROM` line that carries another marker is left alone because of the markers.
        """
        why = self.why_not_looked_up(pinned)
        return None if why is NotLookedUp.ARGUMENT_SHARED_WITH_ANOTHER_FROM_LINE else why

    def dependency_version(self, dependency: DependencyName, version: VersionString) -> DependencyVersion:
        """Return the version, with the changes and the publication date the source reports for it."""
        changes = NO_CHANGES if self.changes is None else self.changes(dependency, version)
        published = None if self.publication_date is None else self.publication_date(dependency, version)
        return DependencyVersion(version, changes, publication=LookedUp(published))


class NotLookedUp(StrEnum):
    """Why Update-time does not ask a source about the dependency a reference names."""

    BUILT_IMAGE = "the Compose file builds this image"
    MACHINE_EXECUTOR_IMAGE = "it names a CircleCI machine executor rather than an image a registry serves"
    EMPTY_BASE_IMAGE = "it names the empty base image Docker builds from, which no registry serves"
    BUILD_STAGE = "it names one of the Dockerfile's own build stages"
    THROUGH_A_VARIABLE = "it names its image or tag through a variable or a template"
    VERSION_ACROSS_LINES = "it writes its version across more than one line of the Dockerfile"
    DIGEST_OVERRULES_BUILD_ARGUMENTS = "its digest overrules the build arguments it names"
    ARGUMENT_SHARED_WITH_ANOTHER_FROM_LINE = (
        "it shares its build argument with a FROM line that names another image or tag, or carries another marker"
    )
    SCANNED_REPOSITORY = "it names a workflow or action of the scanned repository"
