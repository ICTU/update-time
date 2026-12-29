"""Find `.nvmrc` files and update their Node version, within the Node engine range of the nearest package.json."""

from dataclasses import replace
from functools import cache, partial
from typing import Final
lazy from pathlib import Path

from update_time.domain.bound import npm_range_bound
from update_time.domain.file_type import NVMRC
from update_time.io.filesystem import glob_for, nearest_path
from update_time.io.log import NODE_ENGINE, FileContent, Logger, get_logger
from update_time.manifests.nvmrc import NODE, NVMRC_REFERENCE
from update_time.manifests.package_json import PackageJson
from update_time.updaters.runtime_version_files import RuntimeVersionFiles
lazy from update_time.domain.reference import Reference

_LOG: Final[Logger] = get_logger("nvmrc")

_NVMRCS: Final[RuntimeVersionFiles] = RuntimeVersionFiles(
    regexp=NVMRC_REFERENCE, runtime=NODE, version_range=NODE_ENGINE, bound=npm_range_bound, log=_LOG
)


def _update_nvmrcs() -> None:
    """Update the Node version in all `.nvmrc` files found recursively from the start directory."""
    for nvmrc in glob_for(NVMRC):
        node_engine = _node_engine(nvmrc.parent)
        _NVMRCS.update(nvmrc, [] if node_engine is None else [node_engine])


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
    return _NVMRCS.readable(replace(package_json.node_engine(), current_version=engine_range))


if __name__ == "__main__":
    _update_nvmrcs()
