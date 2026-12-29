"""Filtering and grouping the values an iterable yields."""

lazy from collections.abc import Callable, Hashable, Iterable


def unique[T: Hashable](items: Iterable[T]) -> list[T]:
    """Return the items without repeats, in the order each first appears."""
    return list(dict.fromkeys(items))


def all_or_none[T](values: Iterable[T | None]) -> tuple[T, ...] | None:
    """Return the values, or None where one of them is None."""
    every = tuple(values)
    present = tuple(value for value in every if value is not None)
    return present if len(present) == len(every) else None


def by_key[Key: Hashable, T](items: Iterable[T], key: Callable[[T], Key]) -> dict[Key, list[T]]:
    """Return the items grouped by their key, wherever they sit, with the groups and their items in the order given."""
    groups: dict[Key, list[T]] = {}
    for item in items:
        groups.setdefault(key(item), []).append(item)
    return groups
