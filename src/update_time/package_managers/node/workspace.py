"""The members that a Node workspace's patterns name, and the workspace root that a package.json declares."""

import re
from typing import Final
lazy from pathlib import Path

from update_time.manifests.package_json import PackageJson
lazy from update_time.domain.name import DependencyName

# The innermost braces of a workspace pattern, and the choices between them.
_BRACES: Final[re.Pattern[str]] = re.compile(r"\{(?P<choices>[^{}]*)\}")


def member_names(root: Path, patterns: list[str]) -> frozenset[DependencyName]:
    """Return the package names that the root's members declare, whether or not the scan reaches them."""
    folders = {*root.glob(pattern) for pattern in patterns if not pattern.startswith("!")}
    members = (
        PackageJson.readable(folder / "package.json")
        for folder in folders
        if _matches(folder.relative_to(root), patterns)
    )
    return frozenset(name for member in members if member is not None and (name := member.package_name()) is not None)


def _matches(member: Path, workspace_patterns: list[str]) -> bool:
    """Return whether the workspace's patterns name the folder, relative to the workspace root, as a member.

    A pattern that starts with `!` takes out the directories it matches, wherever it sits among the patterns. A pattern
    with braces, such as `packages/{a,b}`, stands for each of the choices between them.
    """
    patterns = [*_without_braces(pattern) for pattern in workspace_patterns]
    excluded = any(member.full_match(pattern.removeprefix("!")) for pattern in patterns if pattern.startswith("!"))
    return not excluded and any(member.full_match(pattern) for pattern in patterns if not pattern.startswith("!"))


def _without_braces(pattern: str) -> list[str]:
    """Return the patterns the braces in the pattern stand for, such as `a` and `b` for `{a,b}`, or else the pattern."""
    if (braces := _BRACES.search(pattern)) is None:
        return [pattern]
    head, tail = pattern[: braces.start()], pattern[braces.end() :]
    return [*_without_braces(head + choice + tail) for choice in braces["choices"].split(",")]


def package_json_workspace_root(directory: Path) -> Path:
    """Return the nearest ancestor whose package.json declares the directory a workspace member, else the directory."""
    return next((ancestor for ancestor in directory.parents if _declares_member(ancestor, directory)), directory)


def _declares_member(root: Path, directory: Path) -> bool:
    """Return whether the package.json in the root declares the directory a member of its workspace."""
    if (readable := PackageJson.readable(root / "package.json")) is None:
        return False
    return _matches(directory.relative_to(root), readable.workspace_patterns())
