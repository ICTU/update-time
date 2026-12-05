"""What a mock was called with."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from unittest.mock import Mock


def first_arguments(mock: Mock) -> list:
    """Return the first argument of each call the mock received, in the order of the calls."""
    return [call.args[0] for call in mock.call_args_list]
