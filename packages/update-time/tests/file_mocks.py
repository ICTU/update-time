"""Mocks of the files a run reads and writes: a mock path, patches of `pathlib.Path`, and a full disk."""

import errno
from typing import Final, TypeVar, cast
from unittest.mock import Mock, patch
lazy from collections.abc import Callable
lazy from pathlib import Path

_Decorated = TypeVar("_Decorated", bound="Callable[..., object]")

# The error a write raises on a full disk.
FULL_DISK: Final[OSError] = OSError(errno.ENOSPC, "No space left on device")


def patch_pathlib_path(**methods_and_return_values: object) -> Callable[[_Decorated], _Decorated]:
    """Patch each named pathlib.Path method to return its value, as a decorator on a test method or class."""

    def decorate(target: _Decorated) -> _Decorated:
        decorated = target
        for method, return_value in methods_and_return_values.items():
            decorated = cast("_Decorated", patch(f"pathlib.Path.{method}", Mock(return_value=return_value))(decorated))
        return decorated

    return decorate


def mock_path(content: str, parent: Path | None = None, name: str = "f.py") -> Mock:
    """Return a mock Path with the given content and name, an optional parent, and a no-op relative_to()."""
    path = Mock(
        parts=(*(parent.parts if parent is not None else ()), name),
        relative_to=Mock(return_value=Mock(parts=[])),
        read_text=Mock(return_value=content),
        read_bytes=Mock(return_value=content.encode()),
        __str__=lambda _: name,
    )
    if parent is not None:
        path.parent = parent
    return path
