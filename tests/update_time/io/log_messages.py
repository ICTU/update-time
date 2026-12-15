"""The log messages a test expects, looked up on the logger's methods, and the extra a log call carries."""

from dataclasses import asdict
from typing import cast
from unittest.mock import ANY
lazy from collections.abc import Mapping

from update_time.io.console import MESSAGE_NAME
from update_time.io.log import (
    Logger,
    _EffectivePomProblem,  # simplint: ignore[private-import-path] # annotates with it
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _FieldValue,  # simplint: ignore[private-import-path] # annotates with it
    _HoldsMessage,  # simplint: ignore[private-import-path] # annotates with it
    _Inquiry,  # simplint: ignore[private-import-path] # annotates with it
    _LogMessage,  # simplint: ignore[private-import-path] # annotates with it
    _LogMethod,  # simplint: ignore[private-import-path] # annotates with it
    _range_cause,
    _VersionRange,  # simplint: ignore[private-import-path] # annotates with it
)
lazy from update_time.domain.reference import DriftedPin, Reference
lazy from update_time.primitives.location import Location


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
