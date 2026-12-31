"""When a release is still too fresh to adopt."""

from datetime import UTC, datetime
from typing import Final
lazy from collections.abc import Callable

from update_time.primitives.environment import EnvVar
from update_time.primitives.timestamp import days_after
lazy from update_time.primitives.lookup import Lookup

# Private channel that passes --cooldown from the CLI to the updater subprocesses.
COOLDOWN: Final[EnvVar[int]] = EnvVar("_UPDATE_TIME_COOLDOWN_DAYS", default=7, parse=int)


def past_cooldown(cooldown_days: int, publication: Lookup[datetime], report_undated: Callable[[str], None]) -> bool:
    """Return whether what was published is older than the cooldown, reading its date only where a cooldown applies.

    Where a cooldown applies, it holds back what the source failed to date, and `report_undated` names the reason.
    The cooldown holds back nothing a source does not date at all.
    """
    if cooldown_days == 0:
        return True
    if publication.reason:
        report_undated(publication.reason)
        return False
    return not within_cooldown(publication.value, cooldown_days)


def within_cooldown(timestamp: datetime | None, cooldown_days: int) -> bool:
    """Return whether the timestamp falls within a cooldown period of the given number of days.

    A zero-day cooldown holds nothing back, not even a timestamp in the future.
    """
    if timestamp is None or cooldown_days == 0:
        return False
    return datetime.now(UTC) < cooldown_end(timestamp, cooldown_days)


def cooldown_end(published: datetime, cooldown_days: int) -> datetime:
    """Return when the cooldown ends for what was published.

    A cooldown reaching further ahead than a date can express is clamped to the latest instant there is. Such a
    cooldown holds the release back for good anyway, so clamping keeps the meaning.
    """
    return days_after(published, cooldown_days)


def cooldown_cutoff(cooldown_days: int) -> str:
    """Return the cooldown as an RFC 3339 cutoff timestamp: releases published after it are still too fresh to adopt.

    A cooldown reaching further back than a date can express is clamped to the earliest instant there is. Such a
    cooldown excludes every release anyway, so clamping keeps the meaning.
    """
    return days_after(datetime.now(UTC), -cooldown_days).isoformat()
