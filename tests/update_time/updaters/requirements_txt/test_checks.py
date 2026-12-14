"""Unit tests for the staleness, yank, and archival checks the requirements.txt updater runs."""

import contextlib
from typing import Final
from unittest.mock import ANY, Mock

from mutation_time.mutation import kills
from update_time.domain import redundancy
from update_time.domain.marker import Marker, Scope, Threshold
from update_time.domain.redundancy import Cause, CauseAndConsequence, Consequence
from update_time.io.log import (
    Logger,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _finding,
    _stale_threshold_reason,
)
from update_time.manifests import requirements_txt as requirements_txt_manifest
from update_time.primitives.location import Location
from update_time.primitives.timestamp import days_since
from update_time.updaters.update_requirements_txt import _update_requirements_txts

from tests.update_time.fixtures import FRESH_DATE
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.pypi_answers import pypi_index, pypi_release, yanked_file
from tests.update_time.updaters.fixtures import DJANGO_VULNERABILITY, PYPI_PAST_COOLDOWN_UPLOAD, PYPI_RECENT_UPLOAD

from .requirements_txt_test_cases import RequirementsTxtTestCase

# The distribution file of humanize 4.15.0, which its maintainer yanked.
_YANKED: Final[dict[str, str | bool]] = yanked_file("humanize-4.15.0.tar.gz", reason="broke Python 3.10")


class CheckTest(RequirementsTxtTestCase):
    """Unit tests for the staleness, yank, and archival checks, on exact pins and on requirements without one."""

    def test_stale_dependency_warned(self):
        """Test that a requirement whose newest release is old is warned about and left unchanged, however spelled.

        The cases pin an exact version, name a range with another PEP 440 operator or a `==`, or omit the version.
        The index lists the releases out of order, so the warning names the newest rather than the last.
        """
        specifiers = (">=4", ">4", "<=5", "<5", "!=4.14.0", "~=4.15", "===4.15.0", "==4.15.*")
        for case, requirement in {
            "an exact pin": "humanize==4.15.0",
            **{specifier: f"humanize{specifier}" for specifier in specifiers},
            "no specifier": "humanize",
            "extras": "humanize[fast]",
            "an environment marker": 'humanize ; python_version < "3.12"',
            "a comment": "humanize  # keep",
        }.items():
            with self.subTest(case=case):
                requirements_txt = self.updated(f"{requirement}\n", self.stale_pypi("4.15.0", "4.14.0"))
                requirements_txt.write_text.assert_not_called()
                self.assert_stale_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    @kills.delete(requirements_txt_manifest, r"(?!\s*,)")
    def test_a_requirement_combining_specifiers_is_not_updated(self):
        """Test that a requirement combining `==` with another specifier past a space is checked, never rewritten."""
        requirements_txt = self.updated(
            "humanize==4.15.0 ,!=4.15.1\n",
            [*self.stale_pypi("4.15.0", "4.16.0"), pypi_release()],
        )
        requirements_txt.write_text.assert_not_called()
        self.assert_stale_dependency_logged("humanize", "4.16.0", Location(requirements_txt, 1))

    def test_two_spellings_of_one_package_cost_one_request(self):
        """Test that a package a file spells two ways is fetched once, under the name PyPI spells it.

        Both lines are checked and reported under the name their own line carries.
        """
        requirements_txt = self.discovered_requirements_txt("typing_extensions==4.0.0\nTyping-Extensions>=4\n")
        # Answer any package, so a second fetch is caught by the assertion below rather than by running out.
        self.mock_get.return_value = self.stale_pypi("4.0.0")[0]
        _update_requirements_txts()
        self.assertEqual(self.queried_packages(), ["typing-extensions"])
        stale: _Fields = {"version": "4.0.0", "days": ANY, "threshold": ANY}
        self.assert_logged_among_others(
            Logger.stale_dependency,
            dependency="typing_extensions",
            location=Location(requirements_txt, 1),
            **stale,
        )
        self.assert_logged_among_others(
            Logger.stale_dependency,
            dependency="Typing-Extensions",
            location=Location(requirements_txt, 2),
            **stale,
        )

    def test_a_requirement_whose_newest_release_is_recent_is_not_warned(self):
        """Test that a requirement whose newest release is recent is not warned about, however it is spelled."""
        for case, requirement in {"an exact pin": "humanize==4.15.0", "a range": "humanize>=4"}.items():
            with self.subTest(case=case):
                self.mock_get.reset_mock()
                self.discovered_requirements_txt(f"{requirement}\n")
                self.mock_get.side_effect = self.stale_pypi("4.15.0", upload_time=PYPI_RECENT_UPLOAD)
                _update_requirements_txts()
                self.assertEqual(self.queried_packages(), ["humanize"])
                self.assert_no_warnings_logged()

    def test_staleness_disabled_still_looks_up_a_loose_requirement(self):
        """Test that a loose requirement is still looked up when the staleness check is switched off."""
        requirements_txt = self.loose_requirement()
        self.mock_get.side_effect = self.stale_pypi("4.15.0", archived=True)
        with staleness_disabled():
            _update_requirements_txts()
        self.assert_archived_dependency_logged("humanize", Location(requirements_txt, 1))

    def loose_requirement(self, marker: str = "") -> Mock:
        """Return the discovered file declaring `humanize>=4` with the marker, a requirement naming a range."""
        return self.discovered_requirements_txt(_loose(marker))

    def test_a_stale_and_archived_requirement_is_reported_as_both(self):
        """Test that a requirement whose project is archived and whose newest release is old gets both warnings."""
        location = Location(self.updated(_loose(), self.stale_pypi("4.15.0", archived=True)), 1)
        self.assert_stale_dependency_logged("humanize", "4.15.0", location, among_others=True)
        self.assert_archived_dependency_logged("humanize", location, among_others=True)

    def test_the_markers_threshold_survives_the_check_being_switched_off(self):
        """Test that a loose requirement with a threshold of its own is warned about although the check is switched off.

        The newest release is 100 days old, so it is stale against the marker's 90, which the `--stale-after 0` in
        force run-wide does not override.
        """
        requirements_txt = self.loose_requirement("set[stale-after=90]")
        self.mock_get.side_effect = self.stale_pypi("4.15.0", upload_time=PYPI_PAST_COOLDOWN_UPLOAD)
        with staleness_disabled():
            _update_requirements_txts()
        self.assert_stale_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    def test_archived_loose_requirement_warned(self):
        """Test that a requirement pinning no exact version is warned about when PyPI declares its project archived."""
        requirements_txt = self.updated(_loose(), [pypi_index("4.15.0", archived=True)])
        requirements_txt.write_text.assert_not_called()
        self.assert_archived_dependency_logged("humanize", Location(requirements_txt, 1))

    def test_a_directive_needing_a_version_is_redundant_on_a_loose_requirement(self):
        """Test that a directive needing a version to check, update, or hash-pin is reported as redundant.

        A marker carrying both an `ignore[update]` and a bound is reported under the `ignore[update]`, which holds
        back the more.
        """
        vulnerable = Cause.NO_VERSION_TO_CHECK_FOR_A_VULNERABILITY
        for marker, reason in {
            "ignore[yanked]": Cause.NO_VERSION_TO_CHECK_FOR_A_YANK,
            "set[vulnerability-level=none]": vulnerable,
            f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]": vulnerable,
            "set[vulnerability-level=high]": vulnerable,
            "set[cooldown=30]": Cause.NO_VERSION_TO_UPDATE,
            "ignore[update]": Cause.NO_VERSION_TO_UPDATE,
            "allow[update<5]": Cause.NO_VERSION_TO_UPDATE,
            "set[max-update-level=minor]": Cause.NO_VERSION_TO_UPDATE,
            "ignore[update] allow[update<5]": Cause.NO_VERSION_TO_UPDATE,
            "allow[hash-drift]": Cause.NO_HASH_PIN,
        }.items():
            with self.subTest(marker=marker):
                # Undated, so the staleness warning is not given.
                requirements_txt = self.updated(_loose(marker), self.pypi("4.15.0"))
                directive = marker.split()[0]
                self.assert_redundant_directive_logged(reason, "humanize", Location(requirements_txt, 1), directive)

    def test_a_marker_on_a_loose_requirement_is_logged_as_recognised(self):
        """Test that a marker on a loose requirement is reported as recognised, whatever it holds back."""
        for directive, marker in {
            "set[stale-after=0]": Marker(stale=Threshold(value=0)),
            "ignore[update]": Marker(ignored_scopes=Scope.UPDATE),
        }.items():
            with self.subTest(directive=directive):
                requirements_txt = self.updated(_loose(directive), self.stale_pypi("4.15.0"))
                self.assert_recognised_marker_logged("humanize", Location(requirements_txt, 1), marker)

    def test_hash_drift_opt_in_beside_an_ignore_update_that_holds_nothing_back(self):
        """Test that an `allow[hash-drift]` on a range keeps its own reason beside an `ignore[update]`."""
        # Undated, so the staleness warning is not given.
        location = Location(self.updated(_loose("ignore[update] allow[hash-drift]"), self.pypi("4.15.0")), 1)
        redundant = Logger.redundant_directive
        fields: _Fields = {"dependency": "humanize", "location": location}
        self.assert_logged_among_others(redundant, directive="allow[hash-drift]", reason=Cause.NO_HASH_PIN, **fields)
        self.assert_logged_among_others(
            redundant, directive="ignore[update]", reason=Cause.NO_VERSION_TO_UPDATE, **fields
        )
        self.assert_none_logged(
            redundant,
            "update held back",
            reason=CauseAndConsequence(Cause.UPDATE_HELD_BACK, Consequence.DRIFT_NEVER_ADOPTED),
        )

    def test_floating_pin_opt_in_on_a_loose_requirement_is_reported_as_redundant(self):
        """Test that an `allow[floating-pin]` on a range is reported, with or without an `ignore[update]` beside it."""
        reason = Cause.RANGE_NEVER_PINNED
        for marker in ("allow[floating-pin]", "ignore[update] allow[floating-pin]"):
            with self.subTest(marker=marker):
                # Undated, so the staleness warning is not given.
                requirements_txt = self.updated(_loose(marker), self.pypi("4.15.0"))
                redundant = Logger.redundant_directive
                fields: _Fields = {"dependency": "humanize", "location": Location(requirements_txt, 1)}
                self.assert_logged_among_others(redundant, directive="allow[floating-pin]", reason=reason, **fields)
                self.assertEqual(len(self.records_of(redundant, directive="allow[floating-pin]")), 1)

    def test_a_loose_requirement_the_index_lists_no_version_for_is_not_warned(self):
        """Test that a requirement whose package the index lists no version for is not warned about.

        That is what PyPI answers for a name it does not know, a misspelled one included.
        """
        self.loose_requirement()
        self.mock_get.side_effect = [pypi_index()]
        _update_requirements_txts()
        self.assertEqual(self.queried_packages(), ["humanize"])
        self.assert_no_warnings_logged()

    def test_indented_requirements_are_recognised(self):
        """Test that a requirement indented with a space or a tab is read as one, its indentation kept."""
        requirements_txt = self.updated(
            "  flask==1.0\n\thumanize>=4\n",
            [*self.pypi("1.0", "1.1", bump=True), *self.stale_pypi("4.15.0")],
        )
        requirements_txt.write_text.assert_called_once_with("  flask==1.1\n\thumanize>=4\n")
        self.assert_stale_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 2))

    def test_a_loose_requirement_on_a_prerelease_is_warned_about(self):
        """Test that a requirement whose package published prereleases only is warned about, naming the newest."""
        requirements_txt = self.updated(_loose(), self.stale_pypi("5.0.0rc1"))
        self.assert_stale_dependency_logged("humanize", "5.0.0rc1", Location(requirements_txt, 1))

    def test_a_threshold_keeping_quiet_about_an_old_release_is_logged_as_silencing_it(self):
        """Test that a threshold keeping quiet about a release the run warns about is logged as silencing it."""
        for threshold in (0, 5000):
            directive = f"set[stale-after={threshold}]"
            with self.subTest(directive=directive):
                # The package's newest release is from 2020.
                requirements_txt = self.updated(_loose(directive), self.stale_pypi("4.15.0"))
                self.assert_no_warnings_logged()
                self.assert_ignored_warning_logged(Scope.STALE, "humanize", Location(requirements_txt, 1), directive)

    @kills.append(
        redundancy,
        "cause=Cause.NO_ARCHIVAL_SIGNAL,",
        "\n        without_a_version=Cause.NO_VERSION_TO_CHECK_FOR_A_YANK,",
    )
    def test_ignore_archived_marker_silences_a_loose_requirement(self):
        """Test that an `ignore[archived]` marker on a loose requirement's line silences its archival warning."""
        requirements_txt = self.updated(_loose("ignore[archived]"), [pypi_index("4.15.0", archived=True)])
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(
            Scope.ARCHIVED, "humanize", Location(requirements_txt, 1), "ignore[archived]"
        )

    def test_a_threshold_judging_a_recent_release_as_the_run_does_is_redundant(self):
        """Test that a threshold judging a recent release as the run does is redundant, a threshold of 0 included."""
        runs: dict[str, tuple[contextlib.AbstractContextManager[None], int]] = {
            "the default run": (contextlib.nullcontext(), 365),
            "a run switching the check off": (staleness_disabled(), 0),
        }
        for threshold in (90, 0):
            directive = f"set[stale-after={threshold}]"
            requirements_txt = self.loose_requirement(directive)
            for case, (run, run_threshold) in runs.items():
                with self.subTest(threshold=threshold, case=case):
                    self.mock_get.side_effect = self.stale_pypi("4.15.0", upload_time=PYPI_RECENT_UPLOAD)
                    with run:
                        _update_requirements_txts()
                    reason = _stale_threshold_reason("4.15.0", days_since(FRESH_DATE), threshold, run_threshold)
                    self.assert_redundant_directive_logged(reason, "humanize", Location(requirements_txt, 1), directive)
                    self.assert_no_ignored_staleness_logged()

    def test_an_invalid_item_on_a_loose_requirement_is_reported(self):
        """Test that an unreadable item on a requirement without an exact pin is reported, and the check still runs."""
        location = Location(self.updated(_loose("ignore[stlae]"), self.stale_pypi("4.15.0")), 1)
        self.assert_invalid_bracket_item_logged("humanize", location, "stlae", among_others=True)
        self.assert_stale_dependency_logged("humanize", "4.15.0", location, among_others=True)

    def test_a_readable_item_beside_an_unreadable_one_still_acts(self):
        """Test that a `set[stale-after=0]` sharing a bracket with an unreadable item still silences the warning."""
        requirements_txt = self.updated(_loose("set[stale-after=0, stlae]"), self.stale_pypi("4.15.0"))
        # The unreadable item is the run's only warning, so the staleness warning was silenced:
        self.assert_invalid_bracket_item_logged("humanize", Location(requirements_txt, 1), "stlae")
        self.assert_no_staleness_warning_logged("humanize", Location(requirements_txt, 1))

    def test_a_default_beside_an_unreadable_item_is_reported_as_redundant(self):
        """Test that an `ignore[hash-drift]` sharing a bracket with an unreadable item is reported as redundant."""
        location = Location(self.updated("flask==1.0  # update-time: ignore[hash-drift, stlae]\n", self.pypi("1.0")), 1)
        self.assert_invalid_bracket_item_logged("flask", location, "stlae", among_others=True)
        self.assert_redundant_directive_logged(
            Cause.ASKS_FOR_THE_DEFAULT, "flask", location, "ignore[hash-drift]", among_others=True
        )

    def test_yanked_dependency_warned(self):
        """Test that a pin left on a yanked version is warned about, without being changed."""
        # No newer version; the pin's own release is yanked.
        requirements_txt = self.updated("humanize==4.15.0\n", [pypi_index("4.15.0", files=[_YANKED])])
        requirements_txt.write_text.assert_not_called()
        self.assert_yanked_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    def test_ignore_update_marker_still_warns_about_a_yank(self):
        """Test that a pin `ignore[update]` keeps on a yanked version is still warned about."""
        answers = [pypi_index("4.15.0", "4.16.0", files=[_YANKED]), pypi_release()]
        requirements_txt = self.updated("humanize==4.15.0  # update-time: ignore[update]\n", answers)
        requirements_txt.write_text.assert_not_called()  # the marker keeps the pin on the yanked version
        self.assert_yanked_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    def test_ignore_update_marker_still_warns_about_an_archived_project(self):
        """Test that a pin `ignore[update]` holds back is still warned about when its project is archived."""
        contents = "humanize==4.15.0  # update-time: ignore[update]\n"
        requirements_txt = self.updated(contents, [pypi_index("4.15.0", "4.16.0", archived=True)])
        requirements_txt.write_text.assert_not_called()  # the marker keeps the pin where it is
        self.assert_archived_dependency_logged("humanize", Location(requirements_txt, 1))

    def test_ignore_yanked_marker_silences_the_warning(self):
        """Test that an `ignore[yanked]` marker on the pin's line silences the yank warning."""
        answers = [pypi_index("4.15.0", files=[_YANKED])]
        requirements_txt = self.updated("humanize==4.15.0  # update-time: ignore[yanked]\n", answers)
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(Scope.YANKED, "humanize", Location(requirements_txt, 1), "ignore[yanked]")

    def test_ignore_yanked_marker_on_a_pin_moved_off_its_yanked_release_is_redundant(self):
        """Test that an `ignore[yanked]` on a pin the run moves off its yanked release is reported as redundant."""
        released = {"filename": "humanize-4.16.0.tar.gz", "upload-time": PYPI_PAST_COOLDOWN_UPLOAD}
        answers = [pypi_index("4.15.0", "4.16.0", files=[_YANKED, released]), pypi_release()]
        requirements_txt = self.updated("humanize==4.15.0  # update-time: ignore[yanked]\n", answers)
        requirements_txt.write_text.assert_called_once_with("humanize==4.16.0  # update-time: ignore[yanked]\n")
        reason = _finding(Scope.YANKED, "4.16.0")
        self.assert_redundant_directive_logged(reason, "humanize", Location(requirements_txt, 1), "ignore[yanked]")

    def test_ignore_archived_marker_silences_the_warning(self):
        """Test that an `ignore[archived]` marker on the pin's line silences the archival warning."""
        contents = "humanize==4.15.0  # update-time: ignore[archived]\n"
        requirements_txt = self.updated(contents, [pypi_index("4.15.0", archived=True)])
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(
            Scope.ARCHIVED, "humanize", Location(requirements_txt, 1), "ignore[archived]"
        )

    def test_archived_dependency_warned(self):
        """Test that a pin on a project PyPI declares archived is warned about, and updated all the same."""
        requirements_txt = self.updated(
            "humanize==4.14.0\n",
            self.pypi("4.14.0", "4.15.0", bump=True, archived="superseded by humanize2"),
        )
        requirements_txt.write_text.assert_called_once_with("humanize==4.15.0\n")
        reason = ' ("superseded by humanize2")'
        self.assert_archived_dependency_logged("humanize", Location(requirements_txt, 1), reason)

    def test_staleness_disabled(self):
        """Test that no staleness warning is emitted when the check is disabled with --stale-after 0."""
        self.discovered_requirements_txt("humanize==4.15.0\n")
        self.mock_get.side_effect = self.stale_pypi("4.15.0")
        with staleness_disabled():
            _update_requirements_txts()
        self.assert_no_warnings_logged()


def _loose(marker: str = "") -> str:
    """Return a requirements file declaring `humanize>=4`, a requirement naming a range, with the marker."""
    comment = f"  # update-time: {marker}" if marker else ""
    return f"humanize>=4{comment}\n"
