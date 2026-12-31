"""Which version a reference may update to, given its bound and its cooldown."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
lazy from collections.abc import Callable, Iterable
lazy from datetime import datetime

lazy from update_time.primitives.lookup import Lookup

from .cooldown import past_cooldown, within_cooldown
from .dependency import DependencyVersion
from .release import Release
lazy from .version import VersionString

if TYPE_CHECKING:  # simplint: ignore[up-type-checking-lazy-import] # _typeshed exists for the type checker alone
    from _typeshed import SupportsRichComparison


def first_eligible[Candidate: SupportsRichComparison](  # noqa: PLR0913 — each source judges its own kind of candidate
    candidates: Iterable[Candidate],
    resolve: Callable[[Candidate, CooldownWalk], DependencyVersion | None],
    current_version: VersionString,
    cooldown_days: int,
    *,
    keeps: Callable[[Candidate], bool],
    is_offered: Callable[[Candidate], bool] = lambda _: True,
    is_current: Callable[[Candidate], bool] = lambda _: False,
) -> DependencyVersion:
    """Return the highest candidate that resolves to an eligible version, or the current version unchanged.

    The candidates are comparable, so they are walked newest-first. `resolve` fetches what deciding a candidate takes,
    and asks the walk whether the cooldown holds the candidate back. It answers with the version, or with None to try
    the next candidate. The walk passes over a candidate that the source does not offer, such as a yanked one, and
    over one that the bound does not keep. Once `resolve` stops the walk, it passes over every candidate but the
    current version. The version returned carries the newest candidate the cooldown held back, and the newest one the
    bound excludes.
    """
    walk = CooldownWalk(cooldown_days)
    latest = None
    excluded_version = ""
    for candidate in sorted(candidates, reverse=True):
        walk.at_current = is_current(candidate)
        if walk.stopped and not walk.at_current:
            continue
        excluded = not walk.at_current and not keeps(candidate)
        if (excluded and excluded_version) or not is_offered(candidate):
            continue
        if excluded:
            excluded_version = str(candidate)
            continue
        if (latest := resolve(candidate, walk)) is not None:
            break
    return replace(
        latest or DependencyVersion(current_version),
        fresh_release=walk.fresh_release,
        excluded_version=excluded_version,
    )


@dataclass
class CooldownWalk:
    """The cooldown applied while walking candidate versions, newest first.

    The walk remembers the newest candidate the cooldown holds back. It stops at a candidate the source fails to date
    while a cooldown applies. The failure, such as a rate limit, would hold for every candidate after it too.
    """

    days: int
    stopped: bool = False
    at_current: bool = False  # Whether the candidate is the current version, which the cooldown never holds back
    fresh_release: Release | None = None  # The newest candidate inside the cooldown

    def past(
        self, version: VersionString, publication: Lookup[datetime], report_undated: Callable[[str], None]
    ) -> bool:
        """Return whether the candidate is older than the cooldown, stopping the walk when the source can't date it.

        The current version passes, since the reference uses it already.
        """
        if self.at_current:
            return True

        def stop_undated(reason: str) -> None:
            """Stop the walk at the candidate the source failed to date, and report why."""
            self.stopped = True
            report_undated(reason)

        if past_cooldown(self.days, publication, stop_undated):
            return True
        if publication.value is not None:
            self._remember(Release(version, publication.value))
        return False

    def _remember(self, release: Release) -> None:
        """Remember the release as the newest one inside the cooldown, unless the walk passed a newer one."""
        if self.fresh_release is None:
            self.fresh_release = release

    def holds_back(self, release: Release) -> bool:
        """Return whether the cooldown holds back the release."""
        if not within_cooldown(release.published, self.days):
            return False
        self._remember(release)
        return True
