"""A version its source published, and the date it was published on."""

from dataclasses import dataclass
from functools import total_ordering
from typing import TYPE_CHECKING

from packaging.version import Version

from .version import LOWEST_VERSION, is_valid

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from .version import VersionString


@total_ordering
@dataclass(frozen=True)
class Release:
    """A version a dependency's source published, and the date it was published on."""

    version: VersionString
    published: datetime

    def __lt__(self, other: Release) -> bool:
        """Order releases by publication date, and by version where two were published at the same moment.

        The tie-breaker keeps the order the same on every run, whatever order the source listed the releases in.
        """
        return (self.published, self._sortable_version) < (other.published, other._sortable_version)

    @property
    def _sortable_version(self) -> Version:
        """Return the version parsed, or the lowest there is when the source spells it as no version at all."""
        return Version(self.version) if is_valid(self.version) else LOWEST_VERSION

    @staticmethod
    def newest(releases: Iterable[Release]) -> Release | None:
        """Return the release published most recently, or None when the source published none."""
        return max(releases, default=None)
