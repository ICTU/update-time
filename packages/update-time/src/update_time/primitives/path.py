"""File system paths, read as text without asking the file system about them."""

import os
from pathlib import Path


def normalized_path(path: str | os.PathLike[str]) -> Path:
    """Return the path with each `..` folded into the folder before it, and each `.` and doubled separator dropped."""
    return Path(os.path.normpath(path))
