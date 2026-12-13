"""The patches that set what a run is configured with, as its command-line options do."""

lazy from unittest.mock import _patch_dict  # simplint: ignore[private-import-path] # no public patcher type

from update_time.domain.bound import MAX_UPDATE_LEVEL, UpdateLevel
from update_time.domain.staleness import STALE_AFTER

from tests.environment import patch_environ


def staleness_disabled() -> _patch_dict:
    """Return a patch that switches the staleness check off, as `--stale-after 0` does."""
    return patch_environ({STALE_AFTER.name: "0"})


def max_update_level(level: UpdateLevel) -> _patch_dict:
    """Return a patch that holds back the updates above the level, as `--max-update-level` does."""
    return patch_environ({MAX_UPDATE_LEVEL.name: str(level)})
