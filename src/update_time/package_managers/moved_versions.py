"""Log each version of a dependency that a package manager moves, whatever its ecosystem."""

lazy from collections.abc import Sequence

from update_time.domain.dependency import PinnedDependency
lazy from update_time.domain.reference import Reference
lazy from update_time.domain.source import Source
lazy from update_time.domain.version import VersionScheme, VersionString
lazy from update_time.io.log import Logger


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

    Each reference names the version it was on before the move.
    """
    if not references:
        return
    if scheme.is_downgrade(references[0].current_version, new_version):
        for reference in references:
            log.version_moved_back(manager, reference, new_version)
        return
    log_new_version(log, references, new_version, source)


def log_new_version(log: Logger, references: Sequence[Reference], new_version: VersionString, source: Source) -> None:
    """Log that a new version is available at each reference, fetching its changelog once per dependency."""
    names = {each.dependency for each in references}
    versions = {name: source.dependency_version(PinnedDependency(name, new_version)) for name in names}
    for reference in references:
        log.new_version(reference, versions[reference.dependency])
