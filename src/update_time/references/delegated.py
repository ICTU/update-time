"""The checks a dependency gets when a package manager updates it rather than Update-time rewriting its line."""

lazy from collections.abc import Iterable, Sequence

from update_time.domain.dependency import DependencyVersion
from update_time.domain.reference import Reference, ResolvedReference
lazy from update_time.domain.project import ProjectGetter
lazy from update_time.domain.source import Source, YankGetter
lazy from update_time.io.log import Logger

from .resolve import report_project_checks, report_yank
from .vulnerability import warn_about_vulnerable_dependencies


def warn_about_delegated_checks(
    served: Sequence[Reference], log: Logger, source: Source, *, locked_references: Sequence[Reference] = ()
) -> None:
    """Run the project, yank, and vulnerability checks over the dependencies the source serves a release for.

    The yank and vulnerability checks run over the exact pins, and over the dependencies at the versions their lock
    records. The dependencies are walked by every check, so they are a sequence rather than a generator.
    """
    if source.project is not None:
        warn_about_projects(served, source.project, log)
    pinned = [reference for reference in served if reference.current_version]
    warn_about_pinned_versions([*pinned, *locked_references], log, source)


def warn_about_projects(declared: Iterable[Reference], get_project: ProjectGetter, log: Logger) -> None:
    """Ask the source about the project of each reference a check needs it for, and report what it answers."""
    for reference in declared:
        report_project_checks(reference, log, get_project)


def warn_about_pinned_versions(pinned: Sequence[Reference], log: Logger, source: Source) -> None:
    """Run the yank and vulnerability checks over the versions the dependencies are pinned to.

    A declaration can be pinned to several versions, one per version its lock records. Where one of them is yanked,
    its marker's yank directive is needed, so the versions that are not yanked do not report it as redundant.
    """
    if (get_yank := source.yank) is not None:
        resolved_pins = [_resolved_pin(pin, get_yank) for pin in pinned]
        declarations_with_a_yank = {pin.declaration for pin in resolved_pins if _is_yanked(pin)}
        for pin in resolved_pins:
            if _is_yanked(pin) or pin.declaration not in declarations_with_a_yank:
                report_yank(pin, log)
    warn_about_vulnerable_dependencies(pinned, source, log)


def _resolved_pin(pin: Reference, get_yank: YankGetter) -> ResolvedReference:
    """Return the pin carrying the release it names, with the yank state the source reports for it.

    The release is the version the file records rather than the newest the source offers, so it is the version the
    run leaves the pin on, whichever version the package manager settled the pin on.
    """
    yank = get_yank(pin.pinned)
    return ResolvedReference.from_reference(pin, version=DependencyVersion(pin.current_version, yank=yank))


def _is_yanked(pin: ResolvedReference) -> bool:
    """Return whether the source reports the pin's version as yanked."""
    return pin.version.yank is not None and pin.version.yank.yanked
