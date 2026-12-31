"""A dependency's archival state, and what its source archives."""

from dataclasses import dataclass
from enum import StrEnum, auto


class ArchivedSubject(StrEnum):
    """What a source archives: PyPI archives a project, GitHub a repository."""

    PROJECT = auto()
    REPOSITORY = auto()


@dataclass(frozen=True)
class Archival:
    """A dependency's archival state, as its source declares it."""

    archived: bool = False
    reason: str = ""  # The reason the source published, empty when it published none
    subject: ArchivedSubject = ArchivedSubject.PROJECT
