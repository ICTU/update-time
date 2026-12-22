"""When a dependency's newest release is old enough to warn about."""

from typing import Final
lazy from datetime import datetime

from update_time.primitives.environment import EnvVar
from update_time.primitives.timestamp import days_since

# Private channel that passes --stale-after from the CLI to the updater subprocesses.
STALE_AFTER: Final[EnvVar[int]] = EnvVar("_UPDATE_TIME_STALE_AFTER_DAYS", default=365, parse=int)


def is_stale(published: datetime, threshold: int) -> bool:
    """Return whether a version published on the given date is stale (older than the threshold in days).

    A threshold that switches the check off makes nothing stale. Whole days are compared (via `days_since`), so a
    fractional day over the threshold is not stale yet.
    """
    if not staleness_is_checked(threshold):
        return False
    return days_since(published) > threshold


def staleness_is_checked(threshold: int) -> bool:
    """Return whether the run checks staleness at the threshold."""
    # The threshold to ask for to hear about no stale dependency at all, which switches the check off rather than
    # setting a day count. It is no number of days, so nothing is ever older than it.
    return threshold != 0
