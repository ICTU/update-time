"""Log each version of a PyPI package that a Python package manager resolves or moves."""

lazy from collections.abc import Iterable, Sequence

from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.reference import Reference, by_python_package
from update_time.domain.version import PEP_440, VersionString
from update_time.package_managers.moved_versions import log_moved_version, moved_versions
from update_time.sources.pypi import SOURCE
lazy from update_time.domain.dependency import PinnedDependency
lazy from update_time.io.log import Logger
lazy from update_time.primitives.location import Location


def log_moved_versions(
    log: Logger,
    manager: str,
    before: Iterable[PinnedDependency],
    after: Iterable[PinnedDependency],
    declarations: Iterable[Reference],
) -> None:
    """Log each moved version, up or back, at each declaration of its package that does not pin an exact version."""
    versions_before = {normalized_python_name(pin.name): pin.version for pin in before}
    pins_after = {normalized_python_name(pin.name): pin for pin in after}
    versions_after = {name: pin.version for name, pin in pins_after.items()}
    unpinned = by_python_package(declaration for declaration in declarations if not declaration.current_version)
    locations = {name: [declaration.location for declaration in group] for name, group in unpinned.items()}
    for name, new_version in moved_versions(versions_before, versions_after).items():
        if name not in locations:
            continue
        spelling = pins_after[name].name
        references = [Reference(spelling, versions_before[name], location) for location in locations[name]]
        log_moved_version(log, manager, references, new_version, scheme=PEP_440, source=SOURCE)


def log_new_version(
    log: Logger, package: DependencyName, version: VersionString, locations: Sequence[Location]
) -> None:
    """Log that a new version is available for the PyPI package, at each of the locations declaring it.

    The package is named as the package manager reports it, so one package is named one way however each line spells it.
    The changelog and publication date are fetched once, whichever locations the version is reported at.
    """
    dependency_version = SOURCE.dependency_version(PinnedDependency(package, version))
    for location in locations:
        # This message renders no version the reference is pinned to, so the reference names none.
        log.new_version(Reference(package, "", location), dependency_version)
