"""Unit tests for the vulnerability check the requirements.txt updater runs."""

lazy from unittest.mock import Mock

from mutation_time.mutation import kills
from update_time.domain.marker import Scope
from update_time.domain.vulnerability import IGNORE_VULNERABILITIES, VULNERABILITY_LEVEL
from update_time.io.log import Logger, _finding
from update_time.primitives.location import Location
from update_time.references.vulnerability import _report
from update_time.updaters.update_requirements_txt import _update_requirements_txts

from tests.environment import patch_environ
from tests.update_time.sources.osv_answers import assert_osv_asked_about, osv, osv_advisory, unreachable_osv
from tests.update_time.sources.pypi_answers import PYPI_OLD_UPLOAD, pypi_index
from tests.update_time.updaters.fixtures import (
    DJANGO_ADVISORY,
    DJANGO_VULNERABILITY,
    OTHER_DJANGO_ADVISORY,
    OTHER_DJANGO_VULNERABILITY,
    PYPI_RECENT_UPLOAD,
)

from .requirements_txt_test_cases import RequirementsTxtTestCase


class VulnerabilityTest(RequirementsTxtTestCase):
    """Unit tests for warning about a vulnerable pin, and for the risk levels and advisories that silence it."""

    def test_vulnerable_dependency_warned(self):
        """Test that a pin left on a version OSV reports an advisory for is warned about, without being changed."""
        requirements_txt = self.django_pin()  # No newer version; the pin's release is vulnerable.
        with osv(DJANGO_ADVISORY):
            _update_requirements_txts()
        requirements_txt.write_text.assert_not_called()
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, Location(requirements_txt, 1))

    def django_pin(self, marker: str = "") -> Mock:
        """Return the discovered file pinning `django==3.2.0` with the marker, PyPI listing that version as newest."""
        comment = f"  # update-time: {marker}" if marker else ""
        requirements_txt = self.discovered_requirements_txt(f"django==3.2.0{comment}\n")
        self.mock_get.side_effect = self.pypi("3.2.0")
        return requirements_txt

    def test_vulnerability_below_the_risk_level_in_force(self):
        """Test that of the advisories affecting a pin, only those at or above the level in force are warned about."""
        requirements_txt = self.django_pin()
        with osv(DJANGO_ADVISORY, OTHER_DJANGO_ADVISORY), patch_environ({VULNERABILITY_LEVEL.name: "high"}):
            _update_requirements_txts()
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, Location(requirements_txt, 1))

    def test_the_markers_risk_level_decides_what_is_warned_about(self):
        """Test that a pin carrying its own risk level is judged by that one, not by the level in force run-wide."""
        directive = "set[vulnerability-level=high]"
        requirements_txt = self.discovered_requirements_txt(f"django==3.2.0  # update-time: {directive}\n")
        self.mock_get.side_effect = self.pypi("3.2.0", "3.3.0", bump=True)
        with osv(DJANGO_ADVISORY, OTHER_DJANGO_ADVISORY):
            _update_requirements_txts()
        requirements_txt.write_text.assert_called_once_with(f"django==3.3.0  # update-time: {directive}\n")
        location = Location(requirements_txt, 1)
        self.assert_vulnerable_dependency_logged("django", "3.3.0", DJANGO_VULNERABILITY, location)
        self.assert_ignored_vulnerability_logged("django", location, OTHER_DJANGO_VULNERABILITY.advisory, directive)

    def test_a_higher_risk_level_reporting_what_the_run_does_is_redundant(self):
        """Test that a level above the run's is redundant where every vulnerability is at or above both."""
        directive = "set[vulnerability-level=high]"
        requirements_txt = self.django_pin(directive)
        with osv(DJANGO_ADVISORY):
            _update_requirements_txts()
        self.assert_redundant_vulnerable_level_logged(
            "django", "3.2.0", "high", Location(requirements_txt, 1), directive
        )
        self.assert_vulnerable_dependency_logged(
            "django", "3.2.0", DJANGO_VULNERABILITY, Location(requirements_txt, 1), among_others=True
        )

    def test_a_risk_level_judging_the_vulnerabilities_as_the_run_does_is_redundant(self):
        """Test that a risk level is redundant where it and the run's level report the same vulnerabilities."""
        cases = {
            "the run's own level": ("high", "high", (DJANGO_ADVISORY, OTHER_DJANGO_ADVISORY), True),
            "none where the run reports nothing either": ("none", "high", (OTHER_DJANGO_ADVISORY,), True),
            "a lower level reporting what the run does not": ("low", "high", (OTHER_DJANGO_ADVISORY,), False),
        }
        for case, (level, run_level, advisories, redundant) in cases.items():
            with self.subTest(case=case):
                directive = f"set[vulnerability-level={level}]"
                requirements_txt = self.django_pin(directive)
                with osv(*advisories), patch_environ({VULNERABILITY_LEVEL.name: run_level}):
                    _update_requirements_txts()
                if redundant:
                    location = Location(requirements_txt, 1)
                    self.assert_redundant_vulnerable_level_logged(
                        "django", "3.2.0", level, location, directive, run_level=run_level
                    )
                    self.assert_no_ignored_vulnerability_logged()
                else:
                    self.assert_no_redundant_suppression_logged()

    def test_clean_pins_cost_one_osv_request(self):
        """Test that the pins of one file are looked up in a single batch, which answers for a clean file on its own."""
        self.discovered_requirements_txt("django==3.2.0\nflask==1.0\n")
        self.mock_get.side_effect = [pypi_index("3.2.0"), pypi_index("1.0")]
        with osv() as mock_post:
            _update_requirements_txts()
        assert_osv_asked_about(mock_post, ("django", "3.2.0"), ("flask", "1.0"))
        self.assert_no_warnings_logged()

    def test_a_requirement_pinning_a_range_queries_no_vulnerabilities(self):
        """Test that a requirement pinning a range is looked up at PyPI but not at OSV, which matches a version."""
        self.discovered_requirements_txt("django==3.2.*\n")
        self.mock_get.side_effect = self.stale_pypi("3.2.0", upload_time=PYPI_RECENT_UPLOAD)
        with osv(DJANGO_ADVISORY) as mock_post:
            _update_requirements_txts()
        mock_post.assert_not_called()
        self.assertEqual(self.queried_packages(), ["django"])
        self.assert_no_warnings_logged()

    def test_no_suppression_is_reported_when_osv_cannot_be_reached(self):
        """Test that an unreachable OSV leaves every form of suppression unjudged, rather than reported as dead."""
        for case, directive in {
            "the scope": "set[vulnerability-level=none]",
            "a named advisory": f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]",
            "a risk level": "set[vulnerability-level=high]",
        }.items():
            with self.subTest(case=case):
                self.django_pin(directive)
                with unreachable_osv() as mock_post:
                    _update_requirements_txts()
                mock_post.assert_called()  # Without this, a run that never asked OSV would pass the assertion below.
                self.assert_no_redundant_suppression_logged()

    def test_vulnerability_level_none_marker_silences_the_warning(self):
        """Test that a `set[vulnerability-level=none]` marker silences the vulnerability warning and nothing else."""
        contents = "django==3.2.0  # update-time: set[stale-after=0] set[vulnerability-level=none]\n"
        requirements_txt = self.discovered_requirements_txt(contents)
        self.mock_get.side_effect = self.pypi("3.2.0", "3.3.0", bump=True, upload_time=PYPI_OLD_UPLOAD)
        with osv(DJANGO_ADVISORY) as mock_post:
            _update_requirements_txts()
        requirements_txt.write_text.assert_called_once_with(
            "django==3.3.0  # update-time: set[stale-after=0] set[vulnerability-level=none]\n"
        )
        mock_post.assert_called()
        self.assert_no_warnings_logged()
        self.assert_ignored_vulnerability_logged(
            "django", Location(requirements_txt, 1), DJANGO_VULNERABILITY.advisory, "set[vulnerability-level=none]"
        )

    def test_switching_the_check_off_silences_a_vulnerability_of_unknown_severity(self):
        """Test that `set[vulnerability-level=none]` silences a vulnerability whose risk level cannot be read."""
        directive = "set[vulnerability-level=none]"
        requirements_txt = self.django_pin(directive)
        with osv(osv_advisory("PYSEC-2021-98", DJANGO_VULNERABILITY.summary)):
            _update_requirements_txts()
        self.assert_no_warnings_logged()
        self.assert_ignored_vulnerability_logged("django", Location(requirements_txt, 1), "PYSEC-2021-98", directive)

    def test_ignore_vulnerable_advisory_marker_silences_that_advisory(self):
        """Test that an `ignore[vulnerable=ID]` marker silences the warning about the advisory it names."""
        advisory = DJANGO_VULNERABILITY.advisory
        directive = f"ignore[vulnerable={advisory}]"
        requirements_txt = self.discovered_requirements_txt(f"django==3.2.0  # update-time: {directive}\n")
        self.mock_get.side_effect = self.pypi("3.2.0", "3.3.0", bump=True)
        with osv(DJANGO_ADVISORY):
            _update_requirements_txts()
        requirements_txt.write_text.assert_called_once_with(f"django==3.3.0  # update-time: {directive}\n")
        self.assert_no_warnings_logged()
        self.assert_ignored_vulnerability_logged("django", Location(requirements_txt, 1), advisory, directive)

    def test_ignore_vulnerable_advisory_marker_accepts_any_identifier_of_the_vulnerability(self):
        """Test that the marker silences the warning when it names any identifier the vulnerability is known by.

        The line names the identifier OSV answered under, whichever identifier the marker spelled.
        """
        cve, pysec, bit = "CVE-2021-1111", "PYSEC-2021-109", "BIT-django-2021-1111"
        far_cve = "CVE-2021-4444"  # Named by the tied-in advisory alone, so the merge brings it to the vulnerability
        reported = DJANGO_ADVISORY | {"aliases": [cve]}
        other_record = osv_advisory(pysec, DJANGO_VULNERABILITY.summary, aliases=[cve])
        tied_in = osv_advisory(bit, DJANGO_VULNERABILITY.summary, aliases=[far_cve])
        tying_record = osv_advisory(pysec, DJANGO_VULNERABILITY.summary, aliases=[cve, bit])
        cases = {
            "an alias of the reported record": (cve, (reported, other_record)),
            "another record's own id": (pysec, (reported, other_record)),
            "an alias tied in only through a third record": (far_cve, (reported, tied_in, tying_record)),
        }
        for case, (identifier, records) in cases.items():
            with self.subTest(case=case):
                directive = f"ignore[vulnerable={identifier}]"
                location = Location(self.django_pin(directive), 1)
                with osv(*records):
                    _update_requirements_txts()
                self.assert_no_warnings_logged()
                self.assert_ignored_vulnerability_logged("django", location, DJANGO_VULNERABILITY.advisory, directive)

    def test_ignore_vulnerable_advisory_marker_still_warns_about_another_advisory(self):
        """Test that a marker naming one advisory leaves the pin's other advisories warned about."""
        directive = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        requirements_txt = self.django_pin(directive)
        with osv(DJANGO_ADVISORY, OTHER_DJANGO_ADVISORY):
            _update_requirements_txts()
        location = Location(requirements_txt, 1)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", OTHER_DJANGO_VULNERABILITY, location)
        self.assert_ignored_vulnerability_logged("django", location, DJANGO_VULNERABILITY.advisory, directive)

    def test_a_silenced_vulnerability_names_the_directive_that_silenced_it(self):
        """Test that the line for a silenced vulnerability names the advisory or the level that silenced it, alone."""
        advisory = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        level = "set[vulnerability-level=high]"
        requirements_txt = self.django_pin(f"{advisory} {level}")
        with osv(
            DJANGO_ADVISORY, OTHER_DJANGO_ADVISORY
        ):  # A critical vulnerability the advisory names, and a moderate one.
            _update_requirements_txts()
        location = Location(requirements_txt, 1)
        self.assert_ignored_vulnerability_logged("django", location, DJANGO_VULNERABILITY.advisory, advisory)
        self.assert_ignored_vulnerability_logged("django", location, OTHER_DJANGO_VULNERABILITY.advisory, level)

    def test_two_silenced_vulnerabilities_are_reported_one_line_per_advisory(self):
        """Test that a pin whose marker silences two vulnerabilities gets a line naming each of their advisories."""
        directive = "set[vulnerability-level=none]"
        requirements_txt = self.django_pin(directive)
        with osv(DJANGO_ADVISORY, OTHER_DJANGO_ADVISORY):
            _update_requirements_txts()
        location = Location(requirements_txt, 1)
        self.assert_no_warnings_logged()
        self.assert_ignored_vulnerability_logged("django", location, DJANGO_VULNERABILITY.advisory, directive)
        self.assert_ignored_vulnerability_logged("django", location, OTHER_DJANGO_VULNERABILITY.advisory, directive)

    def test_a_redundant_advisory_names_its_own_item_alone(self):
        """Test that a dead advisory item is reported without naming a risk level beside it that is still live."""
        advisory = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        requirements_txt = self.django_pin(f"{advisory} set[vulnerability-level=high]")
        with osv(OTHER_DJANGO_ADVISORY):  # A moderate vulnerability the advisory item does not name.
            _update_requirements_txts()
        self.assert_redundant_vulnerable_advisory_logged("django", "3.2.0", Location(requirements_txt, 1), advisory)
        # The level silences the moderate vulnerability, so it is not reported as silencing nothing itself.
        self.assert_no_redundant_vulnerable_level_logged()

    def test_every_dead_vulnerable_form_names_itself(self):
        """Test that a version with no vulnerability at all reports each `vulnerable` form under its own directive."""
        advisory = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        requirements_txt = self.django_pin(f"set[vulnerability-level=none] {advisory}")
        with osv():  # No vulnerability, so both forms silence nothing.
            _update_requirements_txts()
        location = Location(requirements_txt, 1)
        self.assert_redundant_vulnerable_level_logged(
            "django", "3.2.0", "none", location, "set[vulnerability-level=none]"
        )
        self.assert_redundant_vulnerable_advisory_logged("django", "3.2.0", location, advisory)
        self.assert_no_ignored_vulnerability_logged()

    def test_a_redundant_level_names_its_own_item_alone(self):
        """Test that a dead risk level is reported without naming an advisory beside it that is still live."""
        advisory = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        requirements_txt = self.django_pin(f"{advisory} set[vulnerability-level=high]")
        with osv(DJANGO_ADVISORY):  # A critical vulnerability, so nothing falls below the level.
            _update_requirements_txts()
        self.assert_redundant_vulnerable_level_logged(
            "django", "3.2.0", "high", Location(requirements_txt, 1), "set[vulnerability-level=high]"
        )
        # The advisory silences that vulnerability, so it is not reported as silencing nothing itself.
        self.assert_none_logged(
            Logger.redundant_directive, "a redundant advisory", reason=_finding(Scope.VULNERABLE, "3.2.0")
        )

    def test_ignore_vulnerable_advisory_marker_is_redundant_when_no_vulnerability_answers_to_it(self):
        """Test that a marker naming an advisory none of the version's vulnerabilities answers to is redundant."""
        directive = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        requirements_txt = self.django_pin(directive)
        with osv(OTHER_DJANGO_ADVISORY):
            _update_requirements_txts()
        location = Location(requirements_txt, 1)
        self.assert_redundant_vulnerable_advisory_logged("django", "3.2.0", location, directive)
        self.assert_vulnerable_dependency_logged(
            "django", "3.2.0", OTHER_DJANGO_VULNERABILITY, location, among_others=True
        )

    def test_globally_ignored_advisory_silences_the_warning(self):
        """Test that an advisory ignored run-wide is not warned about, and that the silencing names the option."""
        requirements_txt = self.django_pin()
        with osv(DJANGO_ADVISORY), patch_environ({IGNORE_VULNERABILITIES.name: DJANGO_VULNERABILITY.advisory}):
            _update_requirements_txts()
        self.assert_no_warnings_logged()
        location = Location(requirements_txt, 1)
        self.assert_globally_ignored_vulnerability_logged(
            "django", location, DJANGO_VULNERABILITY.advisory, DJANGO_VULNERABILITY.advisory
        )

    @kills.replace(
        _report,
        "logger.globally_ignored_vulnerability(reference, vulnerability, silenced_by)",
        "logger.globally_ignored_vulnerability(reference, vulnerability, frozenset({vulnerability.advisory}))",
    )
    def test_the_option_line_names_the_advisory_and_what_was_passed(self):
        """Test that the option's line names the advisory OSV answered under, and quotes the identifier passed."""
        requirements_txt = self.django_pin()
        cve = "CVE-2021-1111"
        with osv(DJANGO_ADVISORY | {"aliases": [cve]}), patch_environ({IGNORE_VULNERABILITIES.name: cve}):
            _update_requirements_txts()
        self.assert_no_warnings_logged()
        self.assert_globally_ignored_vulnerability_logged(
            "django", Location(requirements_txt, 1), DJANGO_VULNERABILITY.advisory, cve
        )

    def test_a_marker_is_reported_where_the_option_names_the_same_advisory(self):
        """Test that where the marker and the option both name the advisory, the marker's silencing is reported."""
        directive = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        requirements_txt = self.django_pin(directive)
        with osv(DJANGO_ADVISORY), patch_environ({IGNORE_VULNERABILITIES.name: DJANGO_VULNERABILITY.advisory}):
            _update_requirements_txts()
        self.assert_no_warnings_logged()
        location = Location(requirements_txt, 1)
        self.assert_ignored_vulnerability_logged("django", location, DJANGO_VULNERABILITY.advisory, directive)
        self.assert_no_globally_ignored_vulnerability_logged()
