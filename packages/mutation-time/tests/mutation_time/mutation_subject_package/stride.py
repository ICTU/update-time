"""Hold a stride computed from the step of the counter in this package, in a module other than the step's own."""

from typing import Final

from .step import STEP

STRIDE: Final[int] = STEP * 2
