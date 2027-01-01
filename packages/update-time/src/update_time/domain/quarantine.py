"""A project's quarantine, and the measure its source took."""

from dataclasses import dataclass
from enum import StrEnum


class QuarantineMeasure(StrEnum):
    """What a source did about a project it considers unsafe."""

    FILES_WITHHELD = "PyPI considers the project unsafe and stopped offering its files"
    PLACEHOLDER = "npm replaced the package with a placeholder because it contained malicious code"


@dataclass(frozen=True)
class Quarantine:
    """The quarantine of a project its source considers unsafe."""

    measure: QuarantineMeasure
    reason: str = ""  # The reason the source published, empty when it published none
