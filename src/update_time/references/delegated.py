"""The checks a dependency gets when a package manager updates it rather than Update-time rewriting its line."""

from typing import TYPE_CHECKING

from update_time.domain.dependency import DependencyVersion
from update_time.domain.reference import Reference, ResolvedReference

from .resolve import report_project_checks, report_yank
from .vulnerability import warn_about_vulnerable_dependencies

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from update_time.domain.project import ProjectGetter
    from update_time.domain.source import Source
    from update_time.domain.yank import YankGetter
    from update_time.io.log import Logger


def warn_about_delegated_checks(served: Sequence[Reference], log: Logger, source: Source) -> None:
    """Run the project, yank, and vulnerability checks over the dependencies the source serves a release for.

    The dependencies are walked by every check, so they are a sequence rather than a generator.
    """
    if source.project is not None:
        warn_about_projects(served, source.project, log)
    warn_about_pinned_versions([reference for reference in served if reference.current_version], log, source)


def warn_about_projects(declared: Iterable[Reference], get_project: ProjectGetter, log: Logger) -> None:
    """Ask the source about the project of each reference a check needs it for, and report what it answers."""
    for reference in declared:
        report_project_checks(reference, log, get_project)


def warn_about_pinned_versions(pinned: Sequence[Reference], log: Logger, source: Source) -> None:
    """Run the yank and vulnerability checks over the versions the dependencies are pinned to."""
    if (get_yank := source.yank) is not None:
        for pin in pinned:
            report_yank(_resolved_pin(pin, get_yank), log)
    warn_about_vulnerable_dependencies(pinned, source, log)


def _resolved_pin(pin: Reference, get_yank: YankGetter) -> ResolvedReference:
    """Return the pin carrying the release it names, with the yank state the source reports for it.

    The release is the version the file records rather than the newest the source offers, so it is the version the
    run leaves the pin on, whichever version the package manager settled the pin on.
    """
    yank = get_yank(pin.dependency, pin.current_version)
    return ResolvedReference.from_reference(pin, version=DependencyVersion(pin.current_version, yank=yank))
