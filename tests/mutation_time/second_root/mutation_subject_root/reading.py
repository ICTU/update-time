"""Read the gauge, holding a binding to the gauge that a mutation of the gauge's module does not reach."""

from .gauge import Gauge


def reading() -> int:
    """Return the value the gauge shows."""
    return Gauge.value
