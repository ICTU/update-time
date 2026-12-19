"""Build the fields a log message carries: a location, and a dependency or a location wrapped in its delimiter."""

from datetime import datetime
from pathlib import Path

from update_time.domain.dependency import DependencyVersion
from update_time.io.console import delimit_dependency, delimit_location
from update_time.io.log import (
    NotRunCause,
    ToolFailure,
    ToolTask,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _not_run_reason,
)
from update_time.primitives.location import Location
from update_time.primitives.lookup import LookedUp


def create_location(filename: str, line_number: int | None) -> Location:
    """Create a location in the current working directory."""
    return Location(Path.cwd() / filename, line_number)


def not_run(manager: str, cause: NotRunCause, file: Path | None = None) -> dict[str, str]:
    """Return the fields of the line saying the package manager does not run for a file, for the cause."""
    return {"manager": manager, "reason": _not_run_reason(cause, manager, file)}


def dependencies_not_updated(path: Path, tool: str, failure: ToolFailure = ToolFailure.FAILED) -> _Fields:
    """Return the fields of the error saying the file's dependencies were not updated, for the tool's failure."""
    return {"location": Location(path), "task": ToolTask.UPDATE, "tool": tool, "failure": failure}


def manager_too_old(path: Path, manager: str, version: str, minimum: str) -> _Fields:
    """Return the fields of the error saying the manager running beside the file is older than the minimum."""
    return {
        "location": Location(path),
        "manager": manager,
        "directory": Location(path.parent),
        "version": version,
        "minimum": minimum,
    }


def dependency(name: str) -> str:
    """Return the dependency name wrapped in its delimiter, as a log message carries it for the highlighter."""
    return delimit_dependency(name)


def at(path_and_line: str) -> str:
    """Return the location wrapped in its delimiter, as a log message carries it for the highlighter."""
    return delimit_location(path_and_line)


def published_version(version: str, published: str | datetime) -> str:
    """Return how the log renders the version published at the timestamp, given as a datetime or in ISO 8601."""
    timestamp = published if isinstance(published, datetime) else datetime.fromisoformat(published)
    return str(DependencyVersion(version, publication=LookedUp(timestamp)))
