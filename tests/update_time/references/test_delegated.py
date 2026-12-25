"""Unit tests for the checks a delegated dependency gets."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mutation_time.mutation import kills

from update_time.domain.archival import Archival
from update_time.domain.dependency import PinnedDependency
from update_time.domain.marker_parser import parse_directives
from update_time.domain.project import Project
from update_time.domain.reference import Reference
from update_time.domain.release import Release
from update_time.domain.source import Source
from update_time.domain.staleness import STALE_AFTER
from update_time.domain.vulnerability import Ecosystem
from update_time.domain.yank import Yank
from update_time.primitives.location import Location
from update_time.references import delegated
from update_time.references import vulnerability as vulnerability_module
from update_time.references.delegated import (
    warn_about_delegated_checks,
    warn_about_pinned_versions,
    warn_about_projects,
)

from tests.update_time.domain_objects import resolved_reference, vulnerability
from tests.update_time.fixtures import STALE_DATE

from .getters import mock_project_getter


class WarnAboutProjectsTest(unittest.TestCase):
    """Unit tests for the project pass the delegating updaters share."""

    def setUp(self):
        """Create one file's references and a mock logger to share."""
        self.location = Location(Path("pyproject.toml"), 4)
        self.declared = [Reference("humanize", "", self.location)]
        self.log = Mock()

    def test_reports_each_resolved_reference(self):
        """Test that each resolved reference gets both project checks, with a marker holding nothing back."""
        archival, newest = Archival(archived=True), Release("4.15.0", STALE_DATE)
        project = Project(newest=newest, archival=archival)
        get_project = mock_project_getter(project)
        warn_about_projects(self.declared, get_project, self.log)
        get_project.assert_called_once_with(PinnedDependency("humanize", ""))
        resolved = resolved_reference("humanize", self.location, project=project)
        self.log.stale_dependency.assert_called_once_with(resolved, newest, STALE_AFTER.default)
        self.log.archived_dependency.assert_called_once_with(resolved, archival)


class WarnAboutDelegatedChecksTest(unittest.TestCase):
    """Unit tests for the checks the delegating updaters run over the dependencies a source serves."""

    @kills.force_true(
        delegated.warn_about_delegated_checks,
        "source.project is not None",
        raises="TypeError: 'NoneType' object is not callable",
    )
    def test_a_source_without_a_project_getter_is_asked_about_the_pins_alone(self):
        """Test that a source without a project getter skips the project checks, and still checks the pins' yanks."""
        log = Mock()
        get_yank = Mock(return_value=None)
        pinned = Reference("humanize", "1.0.0", Location(Path("pyproject.toml"), 4))
        warn_about_delegated_checks([pinned], log, Source(yank=get_yank))
        get_yank.assert_called_once_with(PinnedDependency("humanize", "1.0.0"))
        self.assertEqual(log.method_calls, [])


class WarnAboutPinnedVersionsTest(unittest.TestCase):
    """Unit tests for the yank and vulnerability checks over the versions the dependencies are pinned to."""

    @kills.replace(Reference.declaration, "return self.location, self.dependency", 'return self.location, ""')
    def test_a_yank_directive_is_judged_per_declaration_where_two_share_a_line(self):
        """Test that a yanked version of one declaration leaves the yank directive of another on its line judged."""
        location = Location(Path("pyproject.toml"), 2)
        marker = parse_directives("ignore[yanked]")
        yanks = {"a": Yank(yanked=True), "b": Yank(yanked=False)}
        log = Mock()
        pins = [Reference(name, "1.0", location, marker=marker) for name in yanks]
        warn_about_pinned_versions(pins, log, Source(yank=lambda pin: yanks[pin.name]))
        log.redundant_ignore.assert_called_once()
        (resolved, *_), _options = log.redundant_ignore.call_args
        self.assertEqual(resolved.dependency, "b")

    @kills.replace(
        vulnerability_module._warn_about_vulnerable_versions,
        "reference.declaration not in declarations_silencing_an_advisory",
        "not _silences_an_advisory(reference, vulnerabilities)",
    )
    def test_an_advisory_directive_is_judged_per_declaration_where_it_has_several_versions(self):
        """Test that an advisory directive that silences one locked version is not redundant on the other."""
        marker = parse_directives("ignore[vulnerable=GHSA-1]")
        pins = [Reference("django", version, Location(Path("pyproject.toml"), 2), marker=marker) for version in "12"]
        answers = {"1": [vulnerability("GHSA-1", "SQL injection", "high")], "2": []}
        log = Mock()
        with patch.object(vulnerability_module, "get_vulnerabilities") as get_vulnerabilities:
            get_vulnerabilities.side_effect = lambda references, _ecosystem: [
                answers[reference.current_version] for reference in references
            ]
            warn_about_pinned_versions(pins, log, Source(ecosystem=Ecosystem.PYPI))
        log.ignored_warning.assert_called_once()
        log.redundant_ignore.assert_not_called()
