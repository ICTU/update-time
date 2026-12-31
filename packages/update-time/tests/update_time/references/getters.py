"""Getters that stand in for the sources, for the tests to hand a decision about a reference."""

from unittest.mock import Mock

from update_time.domain.dependency import DependencyVersion
from update_time.domain.project import NO_PROJECT, Project
lazy from update_time.domain.source import NewVersionGetter
lazy from update_time.domain.version import VersionString


def new_version_getter(version: VersionString, sha: str = "") -> NewVersionGetter:
    """Return a new-version-getter answering with the version and its hash."""
    return lambda *_args, **_kwargs: DependencyVersion(version=version, sha=sha)


def mock_new_version_getter(release: DependencyVersion) -> Mock:
    """Return a mock new-version-getter answering with the release."""
    return Mock(return_value=release)


def mock_project_getter(project: Project = NO_PROJECT) -> Mock:
    """Return a mock project getter answering with the project, whose archival it may report where it has one."""
    return Mock(return_value=project, may_report_archival=Mock(return_value=project.archival is not None))
