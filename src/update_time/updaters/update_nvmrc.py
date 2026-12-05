"""Nvmrc updater script updates the Node version in `.nvmrc` files to the latest Node release."""

from dataclasses import replace
from functools import cache, partial
from typing import TYPE_CHECKING, Final

from packaging.version import Version

from update_time.domain.bound import NO_BOUND
from update_time.domain.file_type import NVMRC
from update_time.io.filesystem import glob_for, nearest_path
from update_time.io.log import FileContent, get_logger
from update_time.manifests.npm_declaration import range_bound
from update_time.manifests.nvmrc import NODE, NVMRC_REFERENCE
from update_time.manifests.package_json import PackageJson
from update_time.references.file import update_file
from update_time.references.match import matched_references
from update_time.sources.oci import SOURCE, bounded_tag_getter

if TYPE_CHECKING:
    from pathlib import Path

    from update_time.domain.bound import VersionBound
    from update_time.domain.reference import Reference
    from update_time.io.log import Logger
    from update_time.primitives.line import Line

_LOG: Final[Logger] = get_logger("nvmrc")


def _update_nvmrcs() -> None:
    """Update the Node version in all `.nvmrc` files found recursively from the start directory."""
    for nvmrc in glob_for(NVMRC):
        node_engine = _node_engine(nvmrc.parent)
        bound = NO_BOUND if node_engine is None else range_bound(node_engine.current_version)
        source = replace(SOURCE, new_version=bounded_tag_getter(bound))
        lines = update_file(nvmrc, NVMRC_REFERENCE, source=source, logger=_LOG, dependency=NODE)
        if node_engine is not None:
            _report_node_engine(lines, node_engine, bound)


def _node_engine(directory: Path) -> Reference | None:
    """Return the Node engine range of the nearest package.json at or above the directory."""
    path = nearest_path(directory, "package.json")
    return None if path is None else _package_json_node_engine(path)


@cache
def _package_json_node_engine(path: Path) -> Reference | None:
    """Return the Node engine range of the package.json, warning where the file or the range cannot be read."""
    package_json = PackageJson.readable(path, partial(_LOG.unreadable_file, content=FileContent.NODE_ENGINE))
    if package_json is None or (engine_range := package_json.node_engine_range()) is None:
        return None
    node_engine = replace(package_json.node_engine(), current_version=engine_range)
    try:
        range_bound(engine_range)
    except ValueError:
        _LOG.invalid_node_engine(node_engine)
        return None
    return node_engine


def _report_node_engine(lines: list[Line], node_engine: Reference, bound: VersionBound) -> None:
    """Warn about each version the run leaves outside the Node engine range, and log each one the range holds back."""
    for reference in matched_references(lines, NVMRC_REFERENCE, NODE):
        version = reference.current_version
        if not bound.keeps(Version(version), version):
            _LOG.node_version_outside_node_engine(reference, node_engine)
        elif reference.is_held_back_by(bound):
            _LOG.held_back_by_node_engine(reference, node_engine)


if __name__ == "__main__":
    _update_nvmrcs()
