"""The log messages a test expects, looked up on the logger's methods, and the extra a log call carries."""

from dataclasses import asdict
from typing import cast
from unittest.mock import ANY
lazy from collections.abc import Mapping
lazy from pathlib import Path

from update_time.io.console import MESSAGE_NAME
from update_time.io.log import (
    Logger,
    _AdvisoryPart,  # simplint: ignore[private-import-path] # annotates with it
    _EffectivePomProblem,  # simplint: ignore[private-import-path] # annotates with it
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _FieldValue,  # simplint: ignore[private-import-path] # annotates with it
    _HoldsMessage,  # simplint: ignore[private-import-path] # annotates with it
    _Inquiry,  # simplint: ignore[private-import-path] # annotates with it
    _LogMessage,  # simplint: ignore[private-import-path] # annotates with it
    _LogMethod,  # simplint: ignore[private-import-path] # annotates with it
    _manager_not_on_path_reason,
    _manager_too_old_reason,
    _range_cause,
    _VersionRange,  # simplint: ignore[private-import-path] # annotates with it
)
lazy from update_time.domain.reference import DriftedPin, Reference
lazy from update_time.primitives.location import Location


def manager_not_on_path(path: Path, manager: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that the manager is not on the path, so it does not run for the file."""
    return _manager_unavailable(path, manager, _manager_not_on_path_reason(manager))


def _manager_unavailable(path: Path, manager: str, reason: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that the manager cannot be used for the file, and its fields."""
    return Logger._manager_unavailable, {"location": Location(path), "manager": manager, "reason": reason}


def manager_too_old(
    path: Path, manager: str, version: str, minimum: str, directory: Path | None = None
) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that the manager running in the directory is too old for the file."""
    directory = path.parent if directory is None else directory
    return _manager_unavailable(path, manager, _manager_too_old_reason(manager, directory, version, minimum))


def drift_warning(drifted: DriftedPin) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method warning about the drift, and the fields it carries."""
    return Logger.drift, Logger._drift_warning_fields(drifted)


def commit_not_fetched(inquiry: _Inquiry, reason: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that Update-time could not learn a commit from GitHub, and its fields."""
    return Logger._commit_not_fetched, Logger._inquiry_fields(reason, inquiry)


def cooldown_not_verified(inquiry: _Inquiry, reason: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that a source did not date what the cooldown judges, and its fields."""
    return Logger._cooldown_not_verified, Logger._inquiry_fields(reason, inquiry)


def effective_pom_unused(problem: _EffectivePomProblem) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method warning that the effective pom cannot be used, and the fields it carries."""
    return Logger._effective_pom_unused, asdict(problem)


def advisory_unreadable(advisory: str, part: _AdvisoryPart) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method warning that the part of the advisory cannot be read, and its fields for any error."""
    return Logger._advisory_unreadable, {"advisory": advisory, "error": ANY, **asdict(part)}


def compiled_file_skipped(path: Path, reason: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that the compiled file is left as it is, and its fields."""
    return Logger._compiled_file_skipped, {"location": Location(path), "reason": reason}


def compiled_source_unusable(path: Path, reason: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method warning that a source of the compiled file cannot be used, and its fields."""
    return Logger._compiled_source_unusable, {"location": Location(path), "reason": reason}


def pom_changes_unknown(path: Path, reason: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that Update-time cannot tell what changed in the pom, and its fields."""
    return Logger._pom_changes_unknown, {"location": Location(path), "reason": reason}


def url_not_served(url: str, reason: str, content: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that the source does not serve the URL, and its fields."""
    return Logger._url_not_served, {"url": url, "reason": reason, "content": content}


def version_range_ignored(version_range: _VersionRange, location: Location) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method warning that the range declared at the location is ignored, and its fields."""
    return Logger._version_range_ignored, Logger._ignored_range_fields(location, version_range)


def held_back_by_range(
    version_range: _VersionRange, declared_range: str, declared_in: Location, **fields: _FieldValue
) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method saying that the range the project declares holds versions back, and its fields."""
    cause = _range_cause(declared_range, declared_in, version_range)
    return Logger._held_back, {**fields, "versions": "the versions", "cause": cause}


def incompatible_runtime_version(
    reference: Reference, declaration: Reference, version_range: _VersionRange
) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method warning that a runtime version falls outside the declared range, and its fields."""
    return Logger._incompatible_runtime_version, Logger._incompatible_version_fields(
        reference, declaration, version_range
    )


def message_of(log_method: _LogMethod[...]) -> _LogMessage:
    """Return the message the log method logs."""
    return cast("_HoldsMessage", log_method).message


def adopted_drift_report(drifted: DriftedPin, directive: str) -> tuple[_LogMethod[...], _Fields]:
    """Return the log method reporting that the drift was adopted, and the fields it carries."""
    fields = Logger._adopted_drift_fields(drifted, directive)
    return Logger.adopted_drift, {**fields, "marker": ANY} if directive is ANY else fields


def logged_extra(log_kwargs: Mapping[str, _Fields]) -> _Fields:
    """Return the extra a log call passed beside the fields, without the name of its message, which the message has."""
    return {name: value for name, value in log_kwargs.get("extra", {}).items() if name != MESSAGE_NAME}
