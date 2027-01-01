"""What PyPI answers: a package's Index API listing and a version's release metadata."""

from datetime import datetime, timedelta
from typing import Final
lazy from collections.abc import Mapping, Sequence
lazy from unittest.mock import Mock

from packaging.version import Version

lazy from update_time.formats.json import JSON

from tests.http_mocks import mock_response
from tests.update_time.domain_objects import days_ago

PYPI_OLD_UPLOAD: Final[str] = "2020-01-01T00:00:00.000000Z"  # A distribution upload time far older than the cooldown.

# The project status PyPI serves for an archived project.
ARCHIVED: Final[Mapping[str, JSON]] = frozendict({"status": "archived"})
# The project status PyPI serves for a quarantined project.
QUARANTINED: Final[Mapping[str, JSON]] = frozendict({"status": "quarantined"})


def yanked_file(filename: str, *, reason: str | bool = True) -> dict[str, str | bool]:
    """Return a mock Index API distribution file entry marked as yanked (a reason string, or True for none)."""
    return {"filename": filename, "yanked": reason}


_NO_PROJECT_URLS: Final[dict[str, str]] = {}  # The default for a release fixture no test asks project URLs of.


def pypi_release(*, description: str = "", project_urls: dict[str, str] | None = _NO_PROJECT_URLS) -> Mock:
    """Return a mock PyPI per-version metadata response with the given description.

    Passing None for the project URLs models the null PyPI answers for a package that declares none.
    """
    return mock_response(release_metadata({"description": description, "project_urls": project_urls}))


def release_metadata(info: Mapping[str, JSON]) -> dict[str, JSON]:
    """Return the metadata PyPI serves for a release with the info."""
    return {"info": dict(info)}


# Two upload times of a moved version in the uv updater tests: one for a release with a changelog, one for one without.
UPLOAD_TIME_WITH_CHANGELOG: Final[str] = "2026-05-30T12:07:03.123456Z"
UPLOAD_TIME_WITHOUT_CHANGELOG: Final[str] = "2026-05-30T12:08:53.123321Z"


# When `young_pypi_answer` has PyPI publish each version: inside the default cooldown, a part of a second past a second.
_YOUNG_PUBLICATION: Final[datetime] = days_ago(2).replace(microsecond=250_000)
# The cutoff that admits a version published then: the first whole second after it.
YOUNG_CUTOFF: Final[str] = f"{_YOUNG_PUBLICATION + timedelta(seconds=1):%Y-%m-%dT%H:%M:%SZ}"


def young_pypi_answer(url: str, *_arguments: object, **_options: object) -> Mock:
    """Answer a request to PyPI as `pypi_answer` does, with each version published inside the default cooldown."""
    return pypi_answer(url, dated=_YOUNG_PUBLICATION.isoformat())


def pypi_answer(url: str, *_arguments: object, dated: str = UPLOAD_TIME_WITHOUT_CHANGELOG, **_options: object) -> Mock:
    """Answer a request to PyPI: the Index API dates versions 1.0 to 1.2, and the JSON API lists an empty URL set."""
    if "/simple/" not in url:
        return mock_response({"info": {"description": "Package", "project_urls": {}}})
    files = [{"filename": f"package-{version}.tar.gz", "upload-time": dated} for version in ("1.0", "1.1", "1.2")]
    return pypi_index("1.0", files=files)


def pypi_index(
    *versions: str,
    files: Sequence[Mapping[str, str | bool]] | None = None,
    project_status: Mapping[str, JSON] | None = None,
) -> Mock:
    """Return a mock PyPI Index API response listing the versions, distribution files, and project status."""
    body: dict[str, JSON] = {"versions": list(versions)}
    if files is not None:
        newest = str(max(Version(version) for version in versions))
        body["files"] = [{"filename": f"package-{newest}.tar.gz", **file} for file in files]
    if project_status is not None:
        body["project-status"] = dict(project_status)
    return mock_response(body)


def dated_pypi_index(
    *versions: str, upload_time: str = PYPI_OLD_UPLOAD, project_status: Mapping[str, JSON] | None = None
) -> Mock:
    """Return a mock Index API response listing the versions, the newest dated by one distribution file."""
    return pypi_index(*versions, files=[{"upload-time": upload_time}], project_status=project_status)
