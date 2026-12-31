"""The cutoffs that let a package manager find an exact pin whose release is younger than the cooldown."""

from dataclasses import dataclass
from datetime import UTC, timedelta
lazy from collections.abc import Callable, Iterable

from update_time.domain.cooldown import COOLDOWN, within_cooldown
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.reference import Reference, by_python_package, combined_marker
from update_time.manifests.python_dependency_toml import Declaration, names_a_release
from update_time.sources.pypi import first_publication_date, publication_date


def package_cutoffs(
    declarations: Iterable[Reference], duration: Callable[[int], str], *, run_cooldown_applies: bool
) -> _PackageCutoffs:
    """Return the cutoff of each package that the run's cooldown does not suit, as the tool reads a cutoff.

    A package gets the cooldown its markers set, the longest where its declarations differ. A declaration without a
    cooldown of its own counts with the run's. Where the package has a cutoff for a young pin, it gets that instead.
    """
    cutoffs = _PackageCutoffs(young_pins={}, cooldowns={})
    for name, group in by_python_package(declarations).items():
        days = combined_marker(group, "").cooldown.value
        if days is None and not run_cooldown_applies:
            continue
        if cutoff := _young_pin_cutoff(group, COOLDOWN.get() if days is None else days):
            cutoffs.young_pins[name] = cutoff
        elif days is not None:
            cutoffs.cooldowns[name] = duration(days)
    return cutoffs


@dataclass(frozen=True, slots=True, kw_only=True)
class _PackageCutoffs:
    """The cutoffs of packages by where they come from: the date of a young pin, or the cooldown that markers set."""

    young_pins: dict[DependencyName, str]
    cooldowns: dict[DependencyName, str]

    @property
    def by_package(self) -> dict[DependencyName, str]:
        """Return each cutoff by its package."""
        return self.young_pins | self.cooldowns


def _young_pin_cutoff(declarations: Iterable[Reference], cooldown_days: int) -> str | None:
    """Return the publication date of the newest release within the cooldown that the exact pins name, or None.

    With that date as its cutoff, a package manager finds the pinned version, but nothing published later. The date is
    rounded up to a whole second, since a cutoff leaves out what was published after it. A release is as old as its
    first file, since a manager finds the files older than the cooldown.
    """
    pinned = [pin.pinned for pin in declarations if _names_a_pypi_release(pin)]
    young = [
        version
        for version in pinned
        if (first := first_publication_date(version)) and within_cooldown(first, cooldown_days)
    ]
    if (newest := max(filter(None, map(publication_date, young)), default=None)) is None:
        return None
    return f"{newest.astimezone(UTC) + timedelta(seconds=1):%Y-%m-%dT%H:%M:%SZ}"


def _names_a_pypi_release(reference: Reference) -> bool:
    """Return whether the reference pins an exact version that PyPI serves, rather than a source of its own."""
    return bool(reference.current_version) and names_a_release(reference)


def packages_pinned_young(declarations: Iterable[Declaration]) -> list[DependencyName]:
    """Return each package that has a pin younger than the run's cooldown, and that its pins hold on their versions.

    A pin without an environment marker holds the package everywhere. Pins with one hold it where no other requirement
    leaves the version open.
    """
    declarations = list(declarations)
    young = young_pin_cutoffs(declarations)
    return [
        name
        for name, group in by_python_package(declarations).items()
        if name in young
        and (
            all(map(_names_a_pypi_release, group))
            or any(_names_a_pypi_release(pin) and not pin.has_environment_marker for pin in group)
        )
    ]


def young_pin_cutoffs(declarations: Iterable[Reference]) -> dict[DependencyName, str]:
    """Return the cutoff of each package that has an exact pin younger than the run's cooldown."""
    cutoffs = {
        name: _young_pin_cutoff(group, COOLDOWN.get()) for name, group in by_python_package(declarations).items()
    }
    return {name: cutoff for name, cutoff in cutoffs.items() if cutoff}


def packages_pinned_undated(declarations: Iterable[Reference]) -> set[DependencyName]:
    """Return each package that has an exact pin whose publication date cannot be read."""
    return {
        normalized_python_name(pin.dependency)
        for pin in declarations
        if _names_a_pypi_release(pin) and first_publication_date(pin.pinned) is None
    }
