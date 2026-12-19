"""The lock Poetry writes for a project."""

from dataclasses import dataclass
from typing import ClassVar

from .flat_lock import FlatLock


@dataclass(frozen=True)
class PoetryLock(FlatLock):
    """A lock Poetry writes."""

    file_name: ClassVar[str] = "poetry.lock"
