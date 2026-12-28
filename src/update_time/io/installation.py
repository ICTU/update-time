"""What the metadata of the installed Update-time says about it."""

from importlib.metadata import version
from typing import Final

VERSION: Final[str] = version("update-time")
