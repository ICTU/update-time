"""Filtering the values an iterable yields."""

lazy from collections.abc import Hashable, Iterable


def unique[T: Hashable](items: Iterable[T]) -> list[T]:
    """Return the items without repeats, in the order each first appears."""
    return list(dict.fromkeys(items))


def all_or_none[T](values: Iterable[T | None]) -> tuple[T, ...] | None:
    """Return the values, or None where one of them is None."""
    every = tuple(values)
    present = tuple(value for value in every if value is not None)
    return present if len(present) == len(every) else None
