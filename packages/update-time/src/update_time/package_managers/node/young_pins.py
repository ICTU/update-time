"""The exact pins younger than the cooldown, and the options that exempt them from it."""

from dataclasses import dataclass
lazy from collections.abc import Iterable
lazy from pathlib import Path

from update_time.domain.cooldown import COOLDOWN, within_cooldown
from update_time.sources.npmjs import get_publication_datetime
lazy from update_time.domain.dependency import PinnedDependency
lazy from update_time.io.log import Logger
lazy from update_time.manifests.npm_declaration import Declaration
lazy from update_time.package_managers.manager_settings import ExemptionsKey


@dataclass(frozen=True, slots=True, kw_only=True)
class Exemption:
    """How a Node package manager takes an exemption from the cooldown, and where the user sets their own."""

    option: str
    takes_a_version: bool  # Otherwise, the option exempts every version of a package
    configured: ExemptionsKey

    def options(self, declarations: list[Declaration], path: Path, manager: str, log: Logger) -> list[str]:
        """Return the options that exempt the young pins and what the settings exempt, or none without a young pin."""
        if not (young := self._exempt_pins(declarations)):
            return []
        return [f"{self.option}={each}" for each in self.configured.exemptions(young, path, manager, log)]

    def _exempt_pins(self, declarations: list[Declaration]) -> list[str]:
        """Return the version of each young pin, or its package where the option does not take a version.

        A package that another declaration gives a range is left out, since exempting it would let the manager move that
        range to a version younger than the cooldown.
        """
        young = _young_pins(declarations)
        if self.takes_a_version:
            return [f"{pin.name}@{pin.version}" for pin in young]
        ranged = {each.dependency for each in declarations if each.names_a_release and not each.current_version}
        return [pin.name for pin in young if pin.name not in ranged]


def _young_pins(declarations: Iterable[Declaration]) -> list[PinnedDependency]:
    """Return each exact pin on a version younger than the run's cooldown."""
    days = COOLDOWN.get()
    pins = [declaration.pinned for declaration in declarations if declaration.current_version]
    return [pin for pin in pins if days and within_cooldown(get_publication_datetime(pin), days)]
