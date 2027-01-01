"""A project's quarantine."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Quarantine:
    """The quarantine of a project its source considers unsafe."""

    reason: str = ""  # The reason the source published, empty when it published none
