"""What the npm registry and jsDelivr answer about npm packages."""

from typing import Final
lazy from collections.abc import Mapping
lazy from unittest.mock import Mock

from tests.http_mocks import mock_response

# When npm published the placeholder of a package, by the placeholder's version.
_PLACEHOLDER_PUBLISHED: Final[Mapping[str, str]] = frozendict({"0.0.1-security": "2018-11-29T00:00:00Z"})


def jsdelivr_versions(*version_strings: str) -> Mock:
    """Return a mock jsDelivr package API response listing the given versions (newest first)."""
    return mock_response({"versions": [{"version": version} for version in version_strings]})


def npm_registry(published: dict[str, str], deprecated: dict[str, str] | None = None) -> Mock:
    """Return a mock npm registry response mapping versions to publish times and optional deprecation messages."""
    versions = {version: {"deprecated": reason} for version, reason in (deprecated or {}).items()}
    return mock_response({"time": published, "versions": versions})


def npm_package(repository: str, published: Mapping[str, str] = _PLACEHOLDER_PUBLISHED) -> Mock:
    """Return an answer that serves as the package's document, and as GitHub's about the repository it names."""
    return mock_response(
        {
            "repository": {"url": f"git+https://github.com/{repository}.git"},
            "time": dict(published),
            "archived": False,
        }
    )
