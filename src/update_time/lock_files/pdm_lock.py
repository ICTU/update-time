"""The lock PDM writes for a project or a workspace."""

from dataclasses import dataclass
from typing import ClassVar

from .flat_lock import FlatLock


@dataclass(frozen=True)
class PdmLock(FlatLock):
    """A lock PDM writes."""

    file_name: ClassVar[str] = "pdm.lock"
