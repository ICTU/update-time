"""The package names that the members of a Node workspace declare."""

lazy from pathlib import Path

from update_time.manifests.package_json import PackageJson, is_workspace_member
lazy from update_time.domain.name import DependencyName


def member_names(root: Path, patterns: list[str]) -> frozenset[DependencyName]:
    """Return the package names that the root's members declare, whether or not the scan reaches them."""
    folders = {*root.glob(pattern) for pattern in patterns if not pattern.startswith("!")}
    members = (
        PackageJson.readable(folder / "package.json")
        for folder in folders
        if is_workspace_member(folder.relative_to(root), patterns)
    )
    return frozenset(name for member in members if member is not None and (name := member.package_name()) is not None)
