"""Log each version of a dependency that a package manager resolves or moves."""

from typing import TYPE_CHECKING

from update_time.domain.name import normalized_python_name
from update_time.domain.reference import Reference
from update_time.domain.version import PEP_440
from update_time.sources.pypi import SOURCE

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from update_time.domain.dependency import PinnedDependency
    from update_time.domain.name import DependencyName
    from update_time.domain.source import Source
    from update_time.domain.version import VersionScheme, VersionString
    from update_time.io.log import Logger
    from update_time.primitives.location import Location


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
    unpinned = by_package(declaration for declaration in declarations if not declaration.current_version)
    locations = {name: [declaration.location for declaration in group] for name, group in unpinned.items()}
    for name, new_version in moved_versions(versions_before, versions_after).items():
        if name not in locations:
            continue
        spelling = pins_after[name].name
        references = [Reference(spelling, versions_before[name], location) for location in locations[name]]
        log_moved_version(log, manager, references, new_version, scheme=PEP_440, source=SOURCE)


def by_package[ReferenceT: Reference](declarations: Iterable[ReferenceT]) -> dict[DependencyName, list[ReferenceT]]:
    """Return the declarations, each with its marker, grouped by the normalized name of their package.

    A name uv or PyPI reports finds every declaration of its package, whichever of the spellings that normalize to
    that name each declaration uses.
    """
    grouped: dict[DependencyName, list[ReferenceT]] = {}
    for declaration in declarations:
        grouped.setdefault(normalized_python_name(declaration.dependency), []).append(declaration)
    return grouped


def moved_versions[KeyT](
    before: dict[KeyT, VersionString], after: dict[KeyT, VersionString]
) -> dict[KeyT, VersionString]:
    """Return each version after that differs from the one before.

    A package without a version before did not move.
    """
    return {package: version for package, version in after.items() if before.get(package, version) != version}


def log_moved_version(  # noqa: PLR0913 — the version order and the source are the ecosystem's
    log: Logger,
    manager: str,
    references: Sequence[Reference],
    new_version: VersionString,
    *,
    scheme: VersionScheme,
    source: Source,
) -> None:
    """Report a version that moved down as moved back at each reference, and any other move as a new version.

    Each reference names the version it was on before the move. A new version's changelog is fetched once per
    dependency.
    """
    if not references:
        return
    if scheme.is_downgrade(references[0].current_version, new_version):
        for reference in references:
            log.version_moved_back(manager, reference, new_version)
        return
    versions = {name: source.dependency_version(name, new_version) for name in {each.dependency for each in references}}
    for reference in references:
        log.new_version(reference, versions[reference.dependency])


def log_new_version(
    log: Logger, package: DependencyName, version: VersionString, locations: Sequence[Location]
) -> None:
    """Log that a new version is available for the PyPI package, at each of the locations declaring it.

    The package is named as the package manager reports it, so one package is named one way however each line spells it.
    The changelog and publication date are fetched once, whichever locations the version is reported at.
    """
    dependency_version = SOURCE.dependency_version(package, version)
    for location in locations:
        # This message renders no version the reference is pinned to, so the reference names none.
        log.new_version(Reference(package, "", location), dependency_version)
