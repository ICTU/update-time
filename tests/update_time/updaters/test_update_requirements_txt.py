"""Unit tests for the requirements.txt update script."""

import contextlib
import unittest
from pathlib import Path
from typing import Final, override
from unittest.mock import ANY, Mock, patch
lazy from collections.abc import Iterable, Mapping

from mutation_time.mutation import kills
from update_time.domain import file_type, redundancy
from update_time.domain.marker import Marker, Scope, Threshold
from update_time.domain.redundancy import Cause, CauseAndConsequence, Consequence
from update_time.domain.vulnerability import IGNORE_VULNERABILITIES, VULNERABILITY_LEVEL
from update_time.io.filesystem import _EXCLUDE_PATHS
from update_time.io.log import (
    FileContent,
    Logger,
    WriteFailureConsequence,
    _Fields,  # simplint: ignore[private-import-path] # annotates with it
    _finding,
    _stale_threshold_reason,
)
from update_time.lock_files.compiled_requirements_txt import CompiledRequirementsTxt, Unrecompilable
from update_time.manifests import requirements_txt as requirements_txt_manifest
from update_time.manifests.requirements_txt_source import declarations
from update_time.markers.parser import parse_directives
from update_time.package_managers.requirements_compiler import RequirementsCompiler
from update_time.package_managers.requirements_txt_files import _is_updated_pin, _sources, requirements_txt_files
from update_time.package_managers.uv.manager_choice import names_no_manager, unscanned_uv_workspace_root
from update_time.primitives.location import Location
from update_time.primitives.timestamp import days_since
from update_time.references.vulnerability import _report
from update_time.updaters.update_requirements_txt import (
    _check_loose_requirements,
    _check_pinned_versions,
    _pins_by_source,
    _update_pyproject_toml_pins,
    _update_requirements_txts,
)

from tests.environment import patch_environ
from tests.file_mocks import FULL_DISK, FakeFiles
from tests.http_mocks import patch_get, requested_urls
from tests.update_time.base_test_cases import LoggingTestCase
from tests.update_time.fixtures import FRESH_DATE
from tests.update_time.io.log_fields import published_version
from tests.update_time.lock_files.lock_file_contents import (
    COMPILED_FILE,
    SOURCE_FILE,
    WORKING_DIRECTORY,
    compiled_by_uv_from,
    requirements_compiled_by_pip_compile,
    requirements_compiled_by_uv,
)
from tests.update_time.manifests.manifest_contents import pyproject, requirements_file, uv_path_source
from tests.update_time.run_settings import staleness_disabled
from tests.update_time.sources.osv_answers import (
    assert_osv_asked_about,
    no_vulnerabilities,
    osv,
    osv_advisory,
    unreachable_osv,
)
from tests.update_time.sources.pypi_answers import (
    PYPI_OLD_UPLOAD,
    dated_pypi_index,
    pypi_index,
    pypi_release,
    yanked_file,
)

from .fixtures import (
    DJANGO_ADVISORY,
    DJANGO_VULNERABILITY,
    OTHER_DJANGO_ADVISORY,
    OTHER_DJANGO_VULNERABILITY,
    PYPI_PAST_COOLDOWN_UPLOAD,
    PYPI_RECENT_UPLOAD,
)
from .scanning import ScanTestCase, scanned_files

_PUBLISHED: Final[str] = published_version("1.1", PYPI_PAST_COOLDOWN_UPLOAD)
# A pyproject.toml in the working directory, and a requirements file that uv compiled from it, pinning `flask==1.0`.
_PYPROJECT_TOML: Final[Path] = WORKING_DIRECTORY / "pyproject.toml"
_COMPILED_FROM_PYPROJECT: Final[str] = requirements_compiled_by_uv("pyproject.toml")


@no_vulnerabilities()
class UpdateRequirementsTxtTest(ScanTestCase, LoggingTestCase):
    """Unit tests for the update requirements.txt function."""

    working_directory = WORKING_DIRECTORY

    @override
    def setUp(self) -> None:
        """Patch PyPI, and stub out the recompile, so a compiled file's run is asked for without starting a compiler."""
        super().setUp()
        self.mock_get = self.enterContext(patch_get())
        self.mock_recompile = self.enterContext(patch.object(RequirementsCompiler, "recompile", autospec=True))

    def test_no_change(self):
        """Test that a pin already on the latest version is left unchanged."""
        self.assert_file_left_as_it_is(self.updated("flask==1.0\n", self.pypi("1.0")))

    def updated(self, contents: str, answers: list[Mock]) -> Mock:
        """Return the requirements file holding the contents, once the run updated it against the PyPI answers."""
        requirements_txt = self.discovered_requirements_txt(contents)
        self.mock_get.side_effect = answers
        _update_requirements_txts()
        return requirements_txt

    def discovered_requirements_txt(self, contents: str) -> Mock:
        """Return the single requirements file the scan discovers, holding the contents."""
        requirements_txt = requirements_file(contents)
        self.mock_glob.return_value = [requirements_txt]
        return requirements_txt

    def pypi(
        self, *versions: str, bump: bool = False, upload_time: str = PYPI_PAST_COOLDOWN_UPLOAD, archived: str = ""
    ) -> list:
        """Return mock PyPI responses: the Index API versions, plus the newest's date and metadata for a bump."""
        if not bump:
            return [pypi_index(*versions, archived=archived)]
        return [dated_pypi_index(*versions, upload_time=upload_time, archived=archived), pypi_release()]

    def test_a_pin_whose_metadata_reports_no_project_urls(self):
        """Test that a pin whose metadata reports the project URLs as null is updated, and so is the pin beside it."""
        requirements_txt = self.discovered_requirements_txt("flask==1.0\nhumanize==4.14.0\n")
        self.mock_get.side_effect = [
            dated_pypi_index("1.0", "1.1", upload_time=PYPI_PAST_COOLDOWN_UPLOAD),
            pypi_release(project_urls=None),
            *self.pypi("4.14.0", "4.15.0", bump=True),
        ]
        _update_requirements_txts()
        requirements_txt.write_text.assert_called_once_with("flask==1.1\nhumanize==4.15.0\n")

    def test_cooldown_marker_is_not_reported_as_redundant(self):
        """Test that a `cooldown` marker on a pin holds something back, since PyPI dates its versions."""
        self.updated("flask==1.0  # update-time: set[cooldown=30]\n", self.pypi("1.0")).write_text.assert_not_called()
        self.assert_no_warnings_logged()

    def test_a_directive_asking_for_the_default_is_reported_as_redundant(self):
        """Test that a bare `allow[update]`, which asks for the default, is reported as redundant."""
        requirements_txt = self.updated("flask==1.0  # update-time: allow[update]\n", self.pypi("1.0"))
        self.assert_redundant_directive_logged(
            Cause.ASKS_FOR_THE_DEFAULT, "flask", Location(requirements_txt, 1), "allow[update]"
        )

    def test_hash_drift_opt_in_is_reported_as_redundant(self):
        """Test that an `allow[hash-drift]` on a pin is reported for its own reason, whether or not it is held back."""
        for marker in ("allow[hash-drift]", "ignore[update] allow[hash-drift]"):
            with self.subTest(marker=marker):
                requirements_txt = self.updated(f"flask==1.0  # update-time: {marker}\n", self.pypi("1.0"))
                requirements_txt.write_text.assert_not_called()
                self.assert_redundant_directive_logged(
                    Cause.NO_HASH_PIN, "flask", Location(requirements_txt, 1), "allow[hash-drift]"
                )

    def test_stale_dependency_warned(self):
        """Test that a pin whose newest release is old is warned about, without being changed."""
        # No newer version; newest release is old.
        requirements_txt = self.updated("humanize==4.15.0\n", self.stale_pypi("4.15.0"))
        requirements_txt.write_text.assert_not_called()
        self.assert_stale_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    def stale_pypi(self, *versions: str, upload_time: str = PYPI_OLD_UPLOAD, archived: bool = False) -> list[Mock]:
        """Return a mock Index API response listing the versions and a distribution file with the given upload time."""
        return [dated_pypi_index(*versions, upload_time=upload_time, archived=archived)]

    def test_stale_loose_requirement_warned(self):
        """Test that a requirement declared without an exact pin is warned about when its newest release is old.

        Each case declares the same package with a specifier that pins no exact version: another of the PEP 440
        operators, or a `==` naming a range. The index lists the releases out of order, so the warning names the
        newest rather than the last.
        """
        for specifier in (">=4", ">4", "<=5", "<5", "!=4.14.0", "~=4.15", "===4.15.0", "==4.15.*"):
            with self.subTest(specifier=specifier):
                # The package's newest release is old.
                requirements_txt = self.updated(f"humanize{specifier}\n", self.stale_pypi("4.15.0", "4.14.0"))
                requirements_txt.write_text.assert_not_called()
                self.assert_stale_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    @kills.delete(
        requirements_txt_manifest,
        r"(?!\s*,)",
        "a version a space and a comma follow still ends its specifier, so a requirement combining two of them "
        "is rewritten into one no version satisfies",
    )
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

    def queried_packages(self) -> list[str]:
        """Return the packages whose PyPI index was fetched, in the order they were fetched."""
        pypi_index_url = "https://pypi.org/simple/"
        urls = [url for url in requested_urls(self.mock_get) if url.startswith(pypi_index_url)]
        return [url.removeprefix(pypi_index_url).removesuffix("/") for url in urls]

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

    def test_stale_requirement_without_a_specifier_warned(self):
        """Test that a requirement declaring no version at all is warned about when its newest release is old."""
        for case, requirement in {
            "no specifier": "humanize",
            "extras": "humanize[fast]",
            "an environment marker": 'humanize ; python_version < "3.12"',
            "a comment": "humanize  # keep",
        }.items():
            with self.subTest(case=case):
                requirements_txt = self.updated(f"{requirement}\n", self.stale_pypi("4.15.0"))
                requirements_txt.write_text.assert_not_called()
                self.assert_stale_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    def test_archived_loose_requirement_warned(self):
        """Test that a requirement pinning no exact version is warned about when PyPI declares its project archived."""
        requirements_txt = self.updated(_loose(), [pypi_index("4.15.0", archived=True)])
        requirements_txt.write_text.assert_not_called()
        self.assert_archived_dependency_logged("humanize", Location(requirements_txt, 1))

    def test_a_scope_needing_a_version_is_redundant_on_a_loose_requirement(self):
        """Test that a scope whose check needs a version reports that the requirement pins no version."""
        vulnerable = Cause.NO_VERSION_TO_CHECK_FOR_A_VULNERABILITY
        for directive, reason in {
            "ignore[yanked]": Cause.NO_VERSION_TO_CHECK_FOR_A_YANK,
            "set[vulnerability-level=none]": vulnerable,
            f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]": vulnerable,
            "set[vulnerability-level=high]": vulnerable,
        }.items():
            with self.subTest(directive=directive):
                # Undated, so the staleness warning is not given.
                requirements_txt = self.updated(_loose(directive), self.pypi("4.15.0"))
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

    def test_a_directive_steering_the_update_is_redundant_on_a_loose_requirement(self):
        """Test that a cooldown or a bound on a requirement naming a range is reported.

        A reference carrying both an `ignore[update]` and a bound is reported under the `ignore[update]`, which
        holds back the more.
        """
        markers = {
            "set[cooldown=30]": "set[cooldown=30]",
            "ignore[update]": "ignore[update]",
            "allow[update<5]": "allow[update<5]",
            "set[max-update-level=minor]": "set[max-update-level=minor]",
            "ignore[update] allow[update<5]": "ignore[update]",
        }
        for marker, directive in markers.items():
            with self.subTest(marker=marker):
                # Undated, so the staleness warning is not given.
                requirements_txt = self.updated(_loose(marker), self.pypi("4.15.0"))
                self.assert_redundant_directive_logged(
                    Cause.NO_VERSION_TO_UPDATE, "humanize", Location(requirements_txt, 1), directive
                )

    def test_hash_drift_opt_in_is_redundant_on_a_loose_requirement(self):
        """Test that an `allow[hash-drift]` on a requirement naming a range is reported as redundant."""
        # Undated, so the staleness warning is not given.
        requirements_txt = self.updated(_loose("allow[hash-drift]"), self.pypi("4.15.0"))
        self.assert_redundant_directive_logged(
            Cause.NO_HASH_PIN, "humanize", Location(requirements_txt, 1), "allow[hash-drift]"
        )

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
        "ignore[archived] on a loose requirement is reported as redundant, though archival needs the package's "
        "name alone",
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
        requirements_txt = self.discovered_requirements_txt("flask==1.0  # update-time: ignore[hash-drift, stlae]\n")
        self.mock_get.side_effect = self.pypi("1.0")
        _update_requirements_txts()
        location = Location(requirements_txt, 1)
        self.assert_invalid_bracket_item_logged("flask", location, "stlae", among_others=True)
        self.assert_redundant_directive_logged(
            Cause.ASKS_FOR_THE_DEFAULT, "flask", location, "ignore[hash-drift]", among_others=True
        )

    def test_yanked_dependency_warned(self):
        """Test that a pin left on a yanked version is warned about, without being changed."""
        requirements_txt = self.discovered_requirements_txt("humanize==4.15.0\n")
        yanked = [yanked_file("humanize-4.15.0.tar.gz", reason="broke Python 3.10")]
        self.mock_get.side_effect = [
            pypi_index("4.15.0", files=yanked)
        ]  # No newer version; the pin's own release is yanked.
        _update_requirements_txts()
        requirements_txt.write_text.assert_not_called()
        self.assert_yanked_dependency_logged("humanize", "4.15.0", Location(requirements_txt, 1))

    def test_ignore_update_marker_still_warns_about_a_yank(self):
        """Test that a pin `ignore[update]` keeps on a yanked version is still warned about."""
        requirements_txt = self.discovered_requirements_txt("humanize==4.15.0  # update-time: ignore[update]\n")
        yanked = [yanked_file("humanize-4.15.0.tar.gz", reason="broke Python 3.10")]
        self.mock_get.side_effect = [pypi_index("4.15.0", "4.16.0", files=yanked), pypi_release()]
        _update_requirements_txts()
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
        requirements_txt = self.discovered_requirements_txt("humanize==4.15.0  # update-time: ignore[yanked]\n")
        yanked = [yanked_file("humanize-4.15.0.tar.gz", reason="broke Python 3.10")]
        self.mock_get.side_effect = [pypi_index("4.15.0", files=yanked)]
        _update_requirements_txts()
        self.assert_no_warnings_logged()
        self.assert_ignored_warning_logged(Scope.YANKED, "humanize", Location(requirements_txt, 1), "ignore[yanked]")

    def test_ignore_yanked_marker_on_a_pin_moved_off_its_yanked_release_is_redundant(self):
        """Test that an `ignore[yanked]` on a pin the run moves off its yanked release is reported as redundant."""
        requirements_txt = self.discovered_requirements_txt("humanize==4.15.0  # update-time: ignore[yanked]\n")
        yanked = [yanked_file("humanize-4.15.0.tar.gz", reason="broke Python 3.10")]
        released = {"filename": "humanize-4.16.0.tar.gz", "upload-time": PYPI_PAST_COOLDOWN_UPLOAD}
        self.mock_get.side_effect = [pypi_index("4.15.0", "4.16.0", files=[*yanked, released]), pypi_release()]
        _update_requirements_txts()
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
        "the option's line names the identifier OSV answered under rather than the one the reader passed",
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

    def test_staleness_disabled(self):
        """Test that no staleness warning is emitted when the check is disabled with --stale-after 0."""
        self.discovered_requirements_txt("humanize==4.15.0\n")
        self.mock_get.side_effect = self.stale_pypi("4.15.0")
        with staleness_disabled():
            _update_requirements_txts()
        self.assert_no_warnings_logged()

    def test_change(self):
        """Test that an exact pin is bumped to the latest version."""
        requirements_txt = self.updated("flask==1.0\n", self.pypi("1.0", "1.1", bump=True))
        requirements_txt.write_text.assert_called_once_with("flask==1.1\n")
        self.assert_path_logged(requirements_txt)
        self.assert_new_version_logged("flask", _PUBLISHED, Location(requirements_txt, 1))
        self.assert_no_warnings_logged()

    def test_preserves_extras_marker_and_comment(self):
        """Test that extras, environment markers and inline comments are preserved when bumping the version."""
        contents = 'flask[async]==1.0 ; python_version < "3.12"  # keep\n'
        requirements_txt = self.updated(contents, self.pypi("1.0", "1.1", bump=True))
        requirements_txt.write_text.assert_called_once_with('flask[async]==1.1 ; python_version < "3.12"  # keep\n')
        self.assert_path_logged(requirements_txt)
        self.assert_new_version_logged("flask", _PUBLISHED, Location(requirements_txt, 1))
        self.assert_no_warnings_logged()

    def test_spaces_around_equals_preserved(self):
        """Test that spaces around `==` and the aligned inline comment are preserved when bumping the version."""
        contents = "certifi == 2020.4.5.1          # used by requests\n"
        requirements_txt = self.updated(contents, self.pypi("2020.4.5.1", "2020.4.5.2", bump=True))
        requirements_txt.write_text.assert_called_once_with("certifi == 2020.4.5.2          # used by requests\n")
        self.assert_path_logged(requirements_txt)
        self.assert_new_version_logged(
            "certifi", published_version("2020.4.5.2", PYPI_PAST_COOLDOWN_UPLOAD), Location(requirements_txt, 1)
        )
        self.assert_no_warnings_logged()

    def test_loose_specifiers_untouched(self):
        """Test that non-exact specifiers are left untouched, and that only the lines naming a package are queried.

        The lines below the three requirements each hold something a requirements file may carry that resolves to
        no PyPI release.
        """
        lines = (
            "flask>=1.0",
            "django~=2.0",
            "requests",
            "-e .",
            "-r other.txt",
            "-c constraints.txt",
            "--index-url https://example.com",
            "git+https://x/y.git",
            "https://example.com/pkg-1.0.whl",
            "pkg @ git+https://x/y.git",
            "mypkg-1.0.tar.gz",
            "mypkg-1.0-py3-none-any.whl",
            "./dist/mypkg-1.0.whl",
            "",
            "# c",
        )
        requirements_txt = self.discovered_requirements_txt("".join(f"{line}\n" for line in lines))
        # Answer any package, so a line that should name none is caught by the assertion below rather than by
        # running out of responses.
        self.mock_get.return_value = pypi_index("1.1")
        _update_requirements_txts()
        self.assertEqual(self.queried_packages(), ["flask", "django", "requests"])
        self.assert_file_left_as_it_is(requirements_txt)

    def test_held_back_by_cooldown(self):
        """Test that the newest version published within the cooldown is logged as held back, past a yanked one."""
        fresh = {"filename": "flask-1.1.tar.gz", "upload-time": PYPI_RECENT_UPLOAD}
        fresh_and_yanked = {"filename": "flask-1.2.tar.gz", "upload-time": PYPI_RECENT_UPLOAD, "yanked": True}
        cases = {
            "a release": pypi_index("1.0", "1.1", files=[fresh]),
            "a release below a yanked one": pypi_index("1.0", "1.1", "1.2", files=[fresh, fresh_and_yanked]),
        }
        for case, index in cases.items():
            with self.subTest(case):
                requirements_txt = self.updated("flask==1.0\n", [index])
                requirements_txt.write_text.assert_not_called()
                self.assert_held_back_by_cooldown_logged("flask", "1.1", Location(requirements_txt, 1))
                self.assert_no_new_version_logged()
                self.assert_no_warnings_logged()

    def test_a_compiled_file_is_recompiled_once_its_sources_are_updated(self):
        """Test that the recompile reads the source with its pin already bumped."""
        sources_at_the_recompile = []
        self.mock_recompile.side_effect = lambda _compiler: sources_at_the_recompile.append(SOURCE_FILE.read_text())
        self.run_update(compiled_by_uv_from())
        self.assertEqual(sources_at_the_recompile, ["flask==1.1\n"])

    def run_update(  # noqa: PLR0913 — the files, and what the scan and PyPI answer
        self,
        files: Mapping[Path, str],
        *,
        discovered: Iterable[Path] = (COMPILED_FILE,),
        directories: Iterable[Path] = (),
        responses: list | None = None,
        read_errors: Mapping[Path, Exception] | None = None,
        failing_writes: Iterable[OSError] = (),
    ) -> FakeFiles:
        """Run the update over the files, PyPI giving the responses, and return the files the run left.

        Without responses, PyPI offers flask 1.1 over 1.0. Reading a file named in the read errors raises its error,
        and the first writes raise the failing writes' errors.
        """
        fake_files = FakeFiles(files, directories=directories, failing_writes=failing_writes)
        fake_files.read_errors = dict(read_errors or {})
        self.mock_recompile.reset_mock()  # So a case of a table sees only the recompiles its own run asked for
        self.mock_glob.return_value = list(discovered)
        self.mock_get.side_effect = self.pypi("1.0", "1.1", bump=True) if responses is None else responses
        with fake_files.patched():
            _update_requirements_txts()
        return fake_files

    @kills.replace(
        requirements_txt_files,
        "if (is_compiled_file := _is_compiled(requirements_txt, log)) is None:\n            continue",
        "is_compiled_file = _is_compiled(requirements_txt, log)",
        "an unreadable requirements file is updated as a plain one",
        raises="PermissionError: [Errno 13] Permission denied: 'requirements-test.txt'",
    )
    def test_a_requirements_file_that_cannot_be_read_is_reported_and_skipped(self):
        """Test that a requirements file the run cannot read is reported, and that the other file is updated."""
        plain, other = WORKING_DIRECTORY / "requirements-dev.txt", WORKING_DIRECTORY / "requirements-test.txt"
        error = PermissionError(13, "Permission denied", other.name)
        files = {plain: "flask==1.0\n", other: "flask==1.0\n"}
        left = self.run_update(files, discovered=[other, plain], read_errors={other: error})
        self.assertEqual((left[plain], left[other]), ("flask==1.1\n", "flask==1.0\n"))
        self.assert_unreadable_file_logged(other, FileContent.DEPENDENCIES, error)

    def test_a_compiled_file_update_time_cannot_recompile_is_left_as_it_is_with_the_reason(self):
        """Test that the line about a compiled file Update-time does not recompile says why."""
        uv_compiled = requirements_compiled_by_uv("base.in")
        cases = {
            "compiled by uv to another file": (
                requirements_compiled_by_uv("base.in", output="other.txt"),
                Unrecompilable.OTHER_OUTPUT,
            ),
            "compiled with a custom command": (
                uv_compiled.replace("uv pip compile base.in -o requirements.txt", "make lock"),
                Unrecompilable.NO_COMMAND,
            ),
            "compiled with an unclosed quote": (
                requirements_compiled_by_uv("base.in", options='"--quiet'),
                Unrecompilable.NO_COMMAND,
            ),
        }
        for case, (contents, reason) in cases.items():
            with self.subTest(case):
                self.run_update({COMPILED_FILE: contents, SOURCE_FILE: "flask==1.0\n"})
                self.assert_logged_among_others(
                    Logger.compiled_file_left_as_it_is,
                    location=Location(COMPILED_FILE),
                    sources=(Location(SOURCE_FILE),),
                    reason=reason,
                )

    def test_a_compiled_file_whose_sources_the_run_reaches_is_recompiled(self):
        """Test that a file uv or pip-compile compiled is handed to the recompile, and not reported as left as it is."""
        cases = {
            "compiled by uv": requirements_compiled_by_uv("base.in"),
            "compiled by pip-compile": requirements_compiled_by_pip_compile("base.in"),
        }
        for case, compiled in cases.items():
            with self.subTest(case):
                self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: "flask==1.0\n"})
                self.assert_recompiled(COMPILED_FILE)
                self.assert_none_logged(Logger.compiled_file_left_as_it_is, "compiled file left as it is")

    def assert_recompiled(self, *compiled_files: Path) -> None:
        """Assert that the run handed exactly the compiled files to the recompile, in order."""
        recompiled = [call.args[0].compiled.path for call in self.mock_recompile.call_args_list]
        self.assertEqual(recompiled, list(compiled_files))

    def test_the_source_of_a_compiled_file_is_updated(self):
        """Test that the pin in the source of a file uv compiled to another file is bumped, the file left alone."""
        compiled = requirements_compiled_by_uv("base.in", output="other.txt")
        files = self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: "flask==1.0\n"})
        self.assertEqual(files[SOURCE_FILE], "flask==1.1\n")
        self.assertEqual(files[COMPILED_FILE], compiled)
        self.assert_logged_among_others(
            Logger.compiled_file_left_as_it_is,
            location=Location(COMPILED_FILE),
            sources=(Location(SOURCE_FILE),),
            reason=Unrecompilable.OTHER_OUTPUT,
        )
        self.assert_new_version_logged_among_others("flask", _PUBLISHED, Location(SOURCE_FILE, 1))
        self.assert_no_warnings_logged()

    def test_the_exact_pin_in_a_pyproject_toml_source_is_updated(self):
        """Test that an exact pin in a pyproject.toml source moves to the newest release, written into the TOML."""
        files = {COMPILED_FILE: _COMPILED_FROM_PYPROJECT, _PYPROJECT_TOML: pyproject("flask==1.0")}
        self.assertEqual(self.run_update(files)[_PYPROJECT_TOML], pyproject("flask==1.1"))
        self.assert_new_version_logged_among_others("flask", _PUBLISHED, Location(_PYPROJECT_TOML, 2))
        self.assert_recompiled(COMPILED_FILE)
        self.assert_none_logged(Logger.path, "pyproject.toml checked for updates", location=Location(_PYPROJECT_TOML))

    @kills.replace(
        _update_pyproject_toml_pins,
        "if (latest := latest_version(declaration, SOURCE, _LOG)) and latest.version",
        "if (latest := latest_version(declaration, SOURCE, _LOG)).version",
        "an exact pin whose marker holds its update back stops the run",
        raises="AttributeError: 'NoneType' object has no attribute 'version'",
    )
    def test_an_ignore_update_holds_an_exact_pin_in_a_pyproject_toml_source_back(self):
        """Test that an `ignore[update]` keeps an exact pin in a pyproject.toml source on its version."""
        source = pyproject("flask==1.0", marker="ignore[update]")
        files = {COMPILED_FILE: _COMPILED_FROM_PYPROJECT, _PYPROJECT_TOML: source}
        self.assertEqual(self.run_update(files)[_PYPROJECT_TOML], source)
        self.assert_no_new_version_logged()

    @kills.replace(
        _update_pyproject_toml_pins,
        "current_version=versions.get(pin, pin.current_version)",
        "current_version=pin.current_version",
        "an exact pin in a pyproject.toml source is checked at the version the run moves it from",
    )
    def test_an_exact_pin_in_a_pyproject_toml_source_is_checked_for_vulnerabilities(self):
        """Test that an exact pin in a pyproject.toml source is warned about at the version the run leaves it on."""
        compiled = _COMPILED_FROM_PYPROJECT.replace("flask==1.0", "django==3.2.0")
        files = {COMPILED_FILE: compiled, _PYPROJECT_TOML: pyproject("django==3.2.0")}
        with osv(DJANGO_ADVISORY):
            self.run_update(files, responses=self.pypi("3.2.0", "4.0.0", bump=True))
        self.assert_vulnerable_dependency_logged("django", "4.0.0", DJANGO_VULNERABILITY, Location(_PYPROJECT_TOML, 2))

    @kills.append(
        _is_updated_pin,
        "return declaration.pins_a_version and",
        " not declaration.environment_marker and",
        "a pin with an environment marker is left as it is, as uv leaves one",
        case="an environment marker",
    )
    @kills.delete(
        _is_updated_pin,
        " and not declaration.build_requirement",
        "a pin in `[build-system] requires` is updated, though the compiled file does not pin it",
        case="a build requirement",
    )
    @kills.delete(
        _is_updated_pin,
        " and declaration.names_a_release",
        "a pin that a source of its own serves is updated to the newest release on PyPI",
        case="a dependency PyPI does not serve",
    )
    def test_an_exact_pin_in_a_pyproject_toml_source_is_updated_unless_a_build_requirement_or_served_elsewhere(self):
        """Test that a pin with an environment marker moves, while a build requirement and one served elsewhere stay."""
        build_requirement = '[project]\ndependencies = []\n[build-system]\nrequires = ["flask==1.0"]\n'
        # A project that names a source of its own for flask, while it takes uv out of its package manager's choice.
        sourced_elsewhere = f"{pyproject('flask==1.0')}[tool.uv]\nmanaged = false\n{uv_path_source('flask')}"
        cases = {
            "an environment marker": (
                pyproject("flask==1.0; python_version < '3.13'"),
                pyproject("flask==1.1; python_version < '3.13'"),
            ),
            "a build requirement": (build_requirement, build_requirement),
            "a dependency PyPI does not serve": (sourced_elsewhere, sourced_elsewhere),
        }
        for case, (source, expected) in cases.items():
            with self.subTest(case):
                files = {COMPILED_FILE: _COMPILED_FROM_PYPROJECT, _PYPROJECT_TOML: source}
                self.assertEqual(self.run_update(files)[_PYPROJECT_TOML], expected)

    @kills.delete_statement(
        _update_pyproject_toml_pins,
        "versions = {}  # The pins keep the versions they held",
        "a pyproject.toml source whose pin write fails is checked at the versions it was not given",
    )
    def test_a_pyproject_toml_source_whose_write_fails_keeps_its_text_and_is_reported(self):
        """Test that a source whose pin write fails keeps its text and is checked at it, and the file is recompiled."""
        source = pyproject("django==3.2.0")
        files = {
            COMPILED_FILE: _COMPILED_FROM_PYPROJECT.replace("flask==1.0", "django==3.2.0"),
            _PYPROJECT_TOML: source,
        }
        with osv(DJANGO_ADVISORY):
            left = self.run_update(files, responses=self.pypi("3.2.0", "4.0.0", bump=True), failing_writes=[FULL_DISK])
        self.assertEqual(left[_PYPROJECT_TOML], source)
        self.assert_file_not_written_logged(_PYPROJECT_TOML, FULL_DISK, WriteFailureConsequence.REFERENCES)
        location = Location(_PYPROJECT_TOML, 2)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, location, among_others=True)
        self.assert_recompiled(COMPILED_FILE)

    @kills.delete(
        _update_pyproject_toml_pins,
        " and latest.version != declaration.current_version",
        "an exact pin already on the newest release is reported as having a new version",
    )
    def test_an_exact_pin_in_a_pyproject_toml_source_on_the_newest_release_is_left_as_it_is(self):
        """Test that an exact pin in a pyproject.toml source on the newest release keeps its version."""
        compiled = _COMPILED_FROM_PYPROJECT.replace("flask==1.0", "flask==1.1")
        source = pyproject("flask==1.1")
        self.assertEqual(self.run_update({COMPILED_FILE: compiled, _PYPROJECT_TOML: source})[_PYPROJECT_TOML], source)
        self.assert_no_new_version_logged()
        self.assert_recompiled(COMPILED_FILE)

    @kills.replace(
        names_no_manager,
        "_manager_names(*_workspace_root_config(pyproject_toml, read(pyproject_toml)))",
        "_manager_names(pyproject_toml, read(pyproject_toml))",
        "the exact pins of a workspace member are rewritten twice, as Update-time misses the root's uv.lock",
    )
    def test_a_compiled_file_whose_pyproject_toml_source_uv_manages_is_recompiled_and_its_pins_left_to_uv(self):
        """Test that a file compiled from a workspace member uv locks is recompiled, and the member's pin kept."""
        member = WORKING_DIRECTORY / "packages" / "a"
        compiled_file, pyproject_toml = member / "requirements.txt", member / "pyproject.toml"
        source = pyproject("flask==1.0")
        files = {compiled_file: _COMPILED_FROM_PYPROJECT, pyproject_toml: source, **_uv_workspace_root("packages/*")}
        self.assertEqual(self.run_update(files, discovered=[compiled_file])[pyproject_toml], source)
        self.assert_no_new_version_logged()
        self.assert_recompiled(compiled_file)

    @kills.replace(
        names_no_manager,
        ".managers()",
        ".name_uv_alone",
        "the requirements updater rewrites the exact pins of a source that Poetry or pdm locks",
    )
    def test_a_compiled_file_whose_pyproject_toml_source_poetry_locks_is_recompiled_and_its_pins_left_alone(self):
        """Test that a file compiled from a pyproject.toml Poetry locks is recompiled, and the source's pin kept."""
        source = pyproject("flask==1.0")
        files = {
            COMPILED_FILE: _COMPILED_FROM_PYPROJECT,
            _PYPROJECT_TOML: source,
            WORKING_DIRECTORY / "poetry.lock": "",
        }
        self.assertEqual(self.run_update(files)[_PYPROJECT_TOML], source)
        self.assert_no_new_version_logged()
        self.assert_recompiled(COMPILED_FILE)

    def test_a_directive_steering_the_update_is_not_redundant_where_the_file_is_recompiled(self):
        """Test that a directive steering the recompile is not redundant in the source of a recompiled file."""
        cases = {
            "uv": (
                requirements_compiled_by_uv("base.in"),
                ("set[cooldown=30]", "ignore[update]", "allow[update<5]", "set[max-update-level=minor]"),
            ),
            "pip-compile": (requirements_compiled_by_pip_compile("base.in"), ("ignore[update]", "allow[update<5]")),
        }
        for tool, (compiled, directives) in cases.items():
            for directive in directives:
                with self.subTest(f"{tool}: {directive}"):
                    self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: f"flask>=0.1  # update-time: {directive}\n"})
                    self.assert_recognised_marker_logged("flask", Location(SOURCE_FILE, 1), parse_directives(directive))
                    self.assert_no_redundant_directive_logged()

    @kills.force_none(
        RequirementsCompiler.steering_policy,
        "Cause.COOLDOWN_PER_RUN",
        "Update-time stays silent about a cooldown that pip-compile cannot apply to one package",
    )
    def test_a_cooldown_is_redundant_on_a_requirement_without_an_exact_pin_where_pip_compile_recompiles_the_file(self):
        """Test that a cooldown on a requirement naming a range is reported in a source pip-compile recompiles from."""
        compiled = requirements_compiled_by_pip_compile("base.in")
        self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: "flask>=0.1  # update-time: set[cooldown=30]\n"})
        self.assert_redundant_directive_logged(
            Cause.COOLDOWN_PER_RUN, "flask", Location(SOURCE_FILE, 1), "set[cooldown=30]", among_others=True
        )

    def test_a_requirement_in_a_source_is_checked_for_a_yank_at_the_version_the_compiled_file_pins(self):
        """Test that a requirement without an exact pin is warned about where the compiled file pins a yank."""
        yanked = pypi_index("4.15.0", files=[yanked_file("humanize-4.15.0.tar.gz", reason="broken")])
        self.update_a_source("humanize==4.15.0", "humanize>=4", [yanked])
        self.assert_yanked_dependency_logged("humanize", "4.15.0", Location(SOURCE_FILE, 1))

    def update_a_source(self, pin: str, requirement: str, responses: list, *, compiled: str = "") -> None:
        """Run the update over a compiled file, uv's by default, with its `flask==1.0` replaced by the pin."""
        compiled = (compiled or requirements_compiled_by_uv("base.in")).replace("flask==1.0", pin)
        self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: f"{requirement}\n"}, responses=responses)

    def test_the_marker_in_a_source_silences_a_vulnerability_at_the_version_the_compiled_file_pins(self):
        """Test that an `ignore[vulnerable=…]` in the source silences that vulnerability of the pinned version."""
        directive = f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]"
        with osv(DJANGO_ADVISORY):
            self.update_a_source("django==3.2.0", f"django>=3  # update-time: {directive}", self.pypi("3.2.0"))
        self.assert_none_logged(Logger.vulnerable_dependency, "vulnerable dependency")
        location = Location(SOURCE_FILE, 1)
        self.assert_ignored_vulnerability_logged("django", location, DJANGO_VULNERABILITY.advisory, directive)

    def test_a_compiled_pin_that_is_not_pep_440_is_checked_without_a_yank(self):
        """Test that a pinned version outside PEP 440 is checked for vulnerabilities alone."""
        with osv(DJANGO_ADVISORY):
            self.update_a_source("django==3.2.0-weird.x", "django>=3", self.pypi("3.2.0"))
        self.assert_vulnerable_dependency_logged(
            "django", "3.2.0-weird.x", DJANGO_VULNERABILITY, Location(SOURCE_FILE, 1)
        )

    def test_a_source_two_compiled_files_share_is_checked_at_each_version_they_pin(self):
        """Test that a requirement two compiled files pin at different versions is checked at both."""
        other = WORKING_DIRECTORY / "requirements-py312.txt"
        files: dict[Path, str] = {
            COMPILED_FILE: requirements_compiled_by_uv("base.in").replace("flask==1.0", "django==3.2.0"),
            other: requirements_compiled_by_uv("base.in", output=other.name).replace("flask==1.0", "django==4.0.0"),
            SOURCE_FILE: "django>=3\n",
        }
        self.mock_glob.return_value = [COMPILED_FILE, other]
        self.mock_get.side_effect = self.pypi("3.2.0", "4.0.0")
        with FakeFiles(files).patched(), osv(DJANGO_ADVISORY):
            _update_requirements_txts()
        location = Location(SOURCE_FILE, 1)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, location, among_others=True)
        self.assert_vulnerable_dependency_logged("django", "4.0.0", DJANGO_VULNERABILITY, location, among_others=True)

    def test_a_transitive_pin_in_a_compiled_file_is_not_checked(self):
        """Test that a pin the compiled file holds for a dependency of a source's requirement is not checked."""
        compiled = f"{requirements_compiled_by_uv('base.in')}django==3.2.0\n    # via flask\n"
        with osv(DJANGO_ADVISORY):
            self.update_a_source("flask==1.0", "flask>=1", self.pypi("1.0"), compiled=compiled)
        self.assert_vulnerable_dependency_logged("flask", "1.0", DJANGO_VULNERABILITY, Location(SOURCE_FILE, 1))

    @kills.delete_statement(
        _check_pinned_versions,
        "report_project_checks(pin, _LOG, project)",
        "the project of a missing source's pin is never checked for staleness or archival",
    )
    def test_a_pin_from_a_missing_source_is_checked_for_staleness_at_its_line(self):
        """Test that a stale pin the annotations attribute to a missing source is warned about at its line."""
        compiled = requirements_compiled_by_uv("base.in").replace("flask==1.0", "humanize==4.15.0")
        self.run_update({COMPILED_FILE: compiled}, responses=self.stale_pypi("4.15.0"))
        self.assert_stale_dependency_logged("humanize", "4.15.0", Location(COMPILED_FILE, 3), among_others=True)

    @kills.delete(_check_pinned_versions, ", *pins_from_missing_sources", "the pins of a missing source go unchecked")
    @kills.delete(
        CompiledRequirementsTxt.pins_from,
        "sources & ",
        "Update-time checks the transitive pins of a compiled file whose source is missing",
    )
    def test_a_pin_from_a_missing_source_is_checked_for_vulnerabilities_at_its_line(self):
        """Test that a missing source's pin is checked at its line in the compiled file, and a transitive pin is not."""
        compiled = requirements_compiled_by_uv("base.in").replace("flask==1.0", "django==3.2.0")
        compiled += "humanize==4.15.0\n    # via django\n"
        responses = [*self.pypi("3.2.0"), pypi_index("4.15.0")]
        with osv(DJANGO_ADVISORY):
            self.run_update({COMPILED_FILE: compiled}, responses=responses)
        location = Location(COMPILED_FILE, 3)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, location, among_others=True)
        self.assertEqual(len(self.records_of(Logger.vulnerable_dependency)), 1)

    @kills.replace(
        requirements_txt_files,
        "if compiled.sources and len(sources)",
        "if compiled.recompile_command and len(sources)",
        "Update-time checks the versions only of the compiled files it recompiles",
    )
    def test_a_requirement_in_a_source_is_checked_for_vulnerabilities_at_the_version_the_compiled_file_pins(self):
        """Test that a requirement without an exact pin is checked at the version a file it does not recompile pins."""
        compiled = requirements_compiled_by_uv("base.in").replace(
            "uv pip compile base.in -o requirements.txt", "make lock"
        )
        with osv(DJANGO_ADVISORY):
            self.update_a_source("django==3.2.0", "django>=3", self.pypi("3.2.0"), compiled=compiled)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, Location(SOURCE_FILE, 1))

    @kills.replace(
        _pins_by_source,
        "CompiledRequirementsTxt.read(compiled.path).pins",
        "compiled.pins",
        "Update-time checks the old pins of a recompiled file",
    )
    def test_a_recompiled_file_is_checked_at_the_version_the_recompile_leaves(self):
        """Test that a requirement in a source is checked at the version the recompiled file pins, not the old one."""
        recompiled = requirements_compiled_by_uv("base.in").replace("flask==1.0", "django==4.0.0")
        self.mock_recompile.side_effect = lambda _compiler: COMPILED_FILE.write_text(recompiled)
        with osv(DJANGO_ADVISORY):
            self.update_a_source("django==3.2.0", "django>=3", self.pypi("3.2.0", "4.0.0"))
        self.assert_vulnerable_dependency_logged("django", "4.0.0", DJANGO_VULNERABILITY, Location(SOURCE_FILE, 1))

    @kills.replace(
        _check_pinned_versions,
        "for declaration in declarations_of_file:",
        "for declaration in declarations(declaring_file):",
        "a requirement in a source is reported below its line where the recompile wrote a line above it",
    )
    def test_a_requirement_in_a_source_is_checked_at_its_line_before_the_recompile(self):
        """Test that a requirement is reported at its line before a recompile that writes a line above it."""
        self.mock_recompile.side_effect = lambda _compiler: SOURCE_FILE.write_text(
            f"# The recompile writes this line\n{SOURCE_FILE.read_text()}"
        )
        with osv(DJANGO_ADVISORY):
            self.update_a_source("django==3.2.0", "django>=3", self.pypi("3.2.0"))
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, Location(SOURCE_FILE, 1))

    def test_a_version_check_in_a_source_is_judged_at_the_pinned_version_or_lacks_one(self):
        """Test that a yank or vulnerability directive is judged at the compiled file's version, if it pins one."""
        cases = {
            "ignore[yanked]": (Cause.NO_VERSION_TO_CHECK_FOR_A_YANK, Scope.YANKED),
            f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]": (
                Cause.NO_VERSION_TO_CHECK_FOR_A_VULNERABILITY,
                Scope.VULNERABLE,
            ),
        }
        redundant = Logger.redundant_directive
        for directive, (lacking_a_version, scope) in cases.items():
            requirement = f"humanize>=4  # update-time: {directive}"
            with self.subTest(f"{directive}, pinned"):
                self.update_a_source("humanize==4.15.0", requirement, [pypi_index("4.15.0")])
                self.assert_none_logged(redundant, "redundant directive", reason=lacking_a_version)
                self.assertNotEqual(self.records_of(redundant, reason=_finding(scope, "4.15.0")), [])
            with self.subTest(f"{directive}, not pinned"):
                self.update_a_source("flask==1.0", requirement, [pypi_index("4.15.0")])
                self.assertNotEqual(self.records_of(redundant, reason=lacking_a_version), [])

    @kills.force_false(
        declarations,
        "is_pyproject_toml(source)",
        "a pyproject.toml source reads as a requirements file, so its requirements go unchecked at the pinned versions",
    )
    @kills.force_true(
        _check_pinned_versions,
        "not is_pyproject_toml(declaring_file)",
        "Update-time warns that a requirement lacks a version to check where the compiled file leaves out its extra",
    )
    def test_a_requirement_in_a_pyproject_toml_source_is_checked_where_the_compiled_file_pins_its_package(self):
        """Test that a yank directive in an extra is judged at the pinned version, and skipped where none is pinned."""
        compiled = requirements_compiled_by_uv("pyproject.toml", options="--extra dev")
        source = (
            '[project]\nname = "demo"\n[project.optional-dependencies]\n'
            'dev = ["flask>=0.1"]  # update-time: ignore[yanked]\n'
            'test = ["humanize>=4"]  # update-time: ignore[yanked]\n'
        )
        self.run_update({COMPILED_FILE: compiled, _PYPROJECT_TOML: source}, responses=self.pypi("1.0"))
        redundant = Logger.redundant_directive
        self.assert_none_logged(redundant, "redundant directive", reason=Cause.NO_VERSION_TO_CHECK_FOR_A_YANK)
        self.assertNotEqual(self.records_of(redundant, reason=_finding(Scope.YANKED, "1.0")), [])

    @kills.force_false(
        _check_pinned_versions,
        "isinstance(declaration, Declaration) and not declaration.names_a_release",
        "the advisories of a PyPI package reach a requirement that a source of its own serves",
    )
    def test_a_requirement_a_source_of_its_own_serves_is_not_checked_at_the_version_the_compiled_file_pins(self):
        """Test that a requirement uv resolves through `[tool.uv] sources` is not checked against PyPI and OSV."""
        compiled = _COMPILED_FROM_PYPROJECT.replace("flask==1.0", "django==3.2.0")
        source = f"{pyproject('django>=3')}{uv_path_source('django')}"
        with osv(DJANGO_ADVISORY):
            self.run_update({COMPILED_FILE: compiled, _PYPROJECT_TOML: source}, responses=self.pypi("3.2.0"))
        self.assert_recompiled(COMPILED_FILE)
        self.assert_none_logged(Logger.vulnerable_dependency, "vulnerable dependency")
        self.mock_get.assert_not_called()

    @kills.force_false(
        _check_loose_requirements,
        "policy.steers_the_update(reference)",
        "an `ignore[update]` in a source Update-time recompiles is not said to hold the update back",
    )
    def test_an_ignore_update_in_a_source_uv_recompiles_from_is_logged_as_holding_the_update_back(self):
        """Test that an `ignore[update]` on a requirement without an exact pin gets the line saying it held it back."""
        self.run_update(compiled_by_uv_from("flask>=0.1  # update-time: ignore[update]\n"))
        self.assert_ignored_logged("flask", Location(SOURCE_FILE, 1), "ignore[update]", among_others=True)

    def test_each_source_of_a_compiled_file_is_updated(self):
        """Test that each source of a compiled file is bumped, and that one line names the sources that exist."""
        dev, missing = WORKING_DIRECTORY / "dev.in", WORKING_DIRECTORY / "missing.in"
        compiled = (
            f"{requirements_compiled_by_uv('base.in', output='other.txt')}    #   -r missing.in\n    #   -r dev.in\n"
        )
        files = self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: "flask==1.0\n", dev: "flask==1.0\n"})
        self.assertEqual((files[SOURCE_FILE], files[dev]), ("flask==1.1\n", "flask==1.1\n"))
        self.assert_logged_among_others(
            Logger.compiled_file_left_as_it_is,
            location=Location(COMPILED_FILE),
            sources=(Location(SOURCE_FILE), Location(dev)),
            reason=Unrecompilable.OTHER_OUTPUT,
        )
        self.assert_logged(Logger.source_not_found, location=Location(COMPILED_FILE), source=Location(missing))

    def test_a_source_is_found_relative_to_the_directory_the_file_was_compiled_in(self):
        """Test that a source is found where the compile ran, and beside the file where the header lacks an output."""
        compiled, source = (
            WORKING_DIRECTORY / "docs" / "requirements.txt",
            WORKING_DIRECTORY / "docs" / "requirements.in",
        )
        cases = {
            "compiled from another directory": requirements_compiled_by_uv(
                "docs/requirements.in", output="docs/requirements.txt"
            ),
            "compiled to standard output": requirements_compiled_by_uv("requirements.in", output=None),
        }
        for case, contents in cases.items():
            with self.subTest(case):
                self.run_update({compiled: contents, source: "flask==1.0\n"}, discovered=[compiled])
                self.assert_new_versions_logged(_PUBLISHED, Location(source, 1), "flask")
                self.assert_no_warnings_logged()

    def test_a_compiled_file_naming_a_compiled_source_is_skipped(self):
        """Test that a compiled file with a compiled source is warned about, and neither its sources nor it change."""
        dev_compiled, dev_source = WORKING_DIRECTORY / "dev-requirements.txt", WORKING_DIRECTORY / "dev.in"
        base_compiled = WORKING_DIRECTORY / "base.txt"
        files = self.run_update(
            {
                dev_compiled: (
                    f"{requirements_compiled_by_uv('dev.in', output='dev-requirements.txt')}    # via -r base.txt\n"
                ),
                dev_source: "-r base.txt\nflask==1.0\n",
                base_compiled: requirements_compiled_by_pip_compile("base.in", output="base.txt"),
                SOURCE_FILE: "flask==1.0\n",
            },
            discovered=[dev_compiled],
        )
        self.assertEqual((files[dev_source], files[SOURCE_FILE]), ("-r base.txt\nflask==1.0\n", "flask==1.0\n"))
        self.mock_recompile.assert_not_called()
        self.assert_logged(
            Logger.compiled_source_unsupported,
            location=Location(dev_compiled),
            source=Location(base_compiled),
        )

    def test_a_source_that_is_a_directory_is_warned_about(self):
        """Test that a source the compiled file names but that is a directory is warned about as not found."""
        self.run_update({COMPILED_FILE: requirements_compiled_by_uv("base.in")}, directories=[SOURCE_FILE])
        self.mock_recompile.assert_not_called()
        self.assert_logged(Logger.source_not_found, location=Location(COMPILED_FILE), source=Location(SOURCE_FILE))

    def test_a_missing_source_of_a_compiled_file_is_warned_about(self):
        """Test that a source the compiled file names but that does not exist is warned about, and nothing updated."""
        for case, contents in {
            "uv": requirements_compiled_by_uv("base.in"),
            "pip-compile": requirements_compiled_by_pip_compile("base.in"),
        }.items():
            with self.subTest(case):
                files = self.run_update({COMPILED_FILE: contents})
                self.mock_recompile.assert_not_called()
                self.assertEqual(dict(files), {COMPILED_FILE: contents})
                self.assert_logged(
                    Logger.source_not_found, location=Location(COMPILED_FILE), source=Location(SOURCE_FILE)
                )
                self.assert_no_info_logged()

    def test_a_compiled_file_missing_one_of_its_sources_is_not_recompiled(self):
        """Test that the source that exists is bumped, and the compiled file not recompiled without the other."""
        missing = WORKING_DIRECTORY / "missing.in"
        compiled = f"{requirements_compiled_by_uv('base.in')}    #   -r missing.in\n"
        files = self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: "flask==1.0\n"})
        self.assertEqual(files[SOURCE_FILE], "flask==1.1\n")
        self.mock_recompile.assert_not_called()
        self.assert_logged_among_others(
            Logger.source_not_found, location=Location(COMPILED_FILE), source=Location(missing)
        )

    @kills.delete(
        _sources,
        "sources = list(readable)",
        "a compiled file is recompiled from a source the run cannot read",
        raises="PermissionError: [Errno 13] Permission denied: 'other.in'",
    )
    def test_a_source_that_cannot_be_read_is_reported_and_its_compiled_file_not_recompiled(self):
        """Test that a source the run cannot read is reported, the other source bumped, and the file not recompiled."""
        other = WORKING_DIRECTORY / "other.in"
        compiled = f"{requirements_compiled_by_uv('base.in')}    #   -r other.in\n"
        error = PermissionError(13, "Permission denied", other.name)
        files = {COMPILED_FILE: compiled, SOURCE_FILE: "flask==1.0\n", other: "flask==1.0\n"}
        left = self.run_update(files, read_errors={other: error})
        self.assertEqual((left[SOURCE_FILE], left[other]), ("flask==1.1\n", "flask==1.0\n"))
        self.mock_recompile.assert_not_called()
        self.assert_unreadable_file_logged(other, FileContent.DEPENDENCIES, error)

    def test_a_source_is_updated_once(self):
        """Test that a source two compiled files name, or that the scan finds as well, is read and bumped once."""
        dev, base_txt = WORKING_DIRECTORY / "dev-requirements.txt", WORKING_DIRECTORY / "requirements-base.txt"
        cases: dict[str, tuple[Path, dict[Path, str]]] = {
            "two compiled files": (
                SOURCE_FILE,
                {
                    COMPILED_FILE: requirements_compiled_by_uv("base.in"),
                    dev: requirements_compiled_by_uv("base.in", output="dev-requirements.txt"),
                },
            ),
            "a source the scan finds": (
                base_txt,
                {COMPILED_FILE: requirements_compiled_by_uv("requirements-base.txt"), base_txt: ""},
            ),
        }
        for case, (source, compiled_files) in cases.items():
            with self.subTest(case):
                files = {**compiled_files, source: "flask==1.0\n"}
                self.run_update(files, discovered=[Path(path) for path in compiled_files])
                self.assertEqual(len(self.records_of(Logger.path, location=Location(source))), 1)
                self.assert_new_versions_logged(_PUBLISHED, Location(source, 1), "flask")

    @patch_environ({_EXCLUDE_PATHS.name: "vendor"})
    def test_a_source_the_scan_leaves_out_is_left_alone(self):
        """Test that a source the scan leaves out is not updated, and not looked for outside the scan root."""
        cases = {
            "outside the scan root": ("../base.in", WORKING_DIRECTORY.parent / "base.in", "flask==1.0\n"),
            "outside the scan root, where no file exists": ("../base.in", WORKING_DIRECTORY.parent / "base.in", None),
            "under an excluded directory": ("vendor/base.in", WORKING_DIRECTORY / "vendor" / "base.in", "flask==1.0\n"),
            "under a hidden directory": (".venv/base.in", WORKING_DIRECTORY / ".venv" / "base.in", "flask==1.0\n"),
        }
        for case, (source_name, source, contents) in cases.items():
            with self.subTest(case):
                files: dict[Path, str] = {COMPILED_FILE: requirements_compiled_by_uv(source_name)}
                if contents is not None:
                    files[source] = contents
                fake_files = self.run_update(files)
                self.mock_get.assert_not_called()
                self.mock_recompile.assert_not_called()
                self.assertEqual(fake_files.get(source), contents)
                self.assert_logged(
                    Logger.source_outside_the_scan,
                    location=Location(COMPILED_FILE),
                    source=Location(source),
                )
                self.assert_no_info_logged()
                self.assert_no_warnings_logged()

    @kills.force_none(
        unscanned_uv_workspace_root,
        "root if _manager_names(root, root_config).name_uv_alone and not is_scanned(root) else None",
        "a file compiled from a member is recompiled, while the scan leaves out the root that uv locks it with",
    )
    def test_a_file_compiled_from_a_member_whose_workspace_root_lies_outside_the_scan_is_left_as_it_is(self):
        """Test that a file compiled from a member uv manages is left as it is where the scan leaves out the root."""
        member = WORKING_DIRECTORY / "member"
        compiled_file, source = member / "requirements.txt", member / "pyproject.toml"
        files = {compiled_file: _COMPILED_FROM_PYPROJECT, source: pyproject("flask>=1"), **_uv_workspace_root("member")}
        with patch("pathlib.Path.cwd", return_value=member):
            self.run_update(files, discovered=[compiled_file])
            self.assert_recompiled()
            self.mock_get.assert_not_called()
            self.assert_logged(
                Logger.source_workspace_root_outside_the_scan,
                location=Location(compiled_file),
                source=Location(source),
                root=Location(_PYPROJECT_TOML),
            )

    def test_a_compiled_file_without_a_source_is_skipped(self):
        """Test that a hash-pinned file without a header is skipped whole, since it does not name a source."""
        contents = "flask==1.0 \\\n    --hash=sha256:abc\n"
        self.assertEqual(self.run_update({COMPILED_FILE: contents})[COMPILED_FILE], contents)
        self.mock_get.assert_not_called()
        self.mock_recompile.assert_not_called()
        self.assert_logged(Logger.compiled_file_without_a_source, location=Location(COMPILED_FILE))
        self.assert_no_info_logged()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()


def _loose(marker: str = "") -> str:
    """Return a requirements file declaring `humanize>=4`, a requirement naming a range, with the marker."""
    comment = f"  # update-time: {marker}" if marker else ""
    return f"humanize>=4{comment}\n"


def _uv_workspace_root(members: str) -> dict[Path, str]:
    """Return a uv workspace root in the working directory, including the members, beside the uv.lock it keeps."""
    return {
        _PYPROJECT_TOML: f'[project]\nname = "root"\n[tool.uv.workspace]\nmembers = ["{members}"]\n',
        WORKING_DIRECTORY / "uv.lock": "",
    }


class ScannedRequirementsFilesTest(unittest.TestCase):
    """Unit tests for which requirements files are scanned."""

    @kills.delete(file_type, '"requirements.txt",\n        ', "a plain `requirements.txt` is never scanned")
    @kills.delete(file_type, '"requirements-*.txt",', "a `requirements-<purpose>.txt` is never scanned")
    @kills.delete(file_type, '"*-requirements.txt",', "a `<purpose>-requirements.txt` is never scanned")
    @kills.delete(file_type, '"requirements_*.txt",', "a `requirements_<purpose>.txt` is never scanned")
    @kills.delete(file_type, '"*_requirements.txt",', "a `<purpose>_requirements.txt` is never scanned")
    @kills.delete(file_type, '"requirements.*.txt",', "a `requirements.<purpose>.txt` is never scanned")
    @kills.delete(file_type, '"*.requirements.txt",', "a `<purpose>.requirements.txt` is never scanned")
    @kills.delete(file_type, '"requirements/*.txt",', "a file in a `requirements/` directory is never scanned")
    def test_the_conventional_names_are_scanned(self):
        """Test that `requirements.txt`, a name adding a purpose, and a `.txt` file in `requirements/` are scanned."""
        tree = (
            "requirements.txt",
            "requirements-dev.txt",
            "dev-requirements.txt",
            "requirements_test.txt",
            "test_requirements.txt",
            "requirements.dev.txt",
            "dev.requirements.txt",
            "requirements/base.txt",
        )
        self.assertCountEqual(scanned_files(file_type.REQUIREMENTS_TXT, *tree), tree)

    @kills.replace(file_type, '"requirements/*.txt",', '"requirements/*",', "every file in `requirements/` is scanned")
    @kills.replace(file_type, "case_sensitive=True", "case_sensitive=False", "a name in another case is scanned")
    def test_a_file_outside_the_naming_rule_is_skipped(self):
        """Test that a `.in` file in `requirements/` and a name in another case are skipped."""
        tree = ("requirements.txt", "requirements/base.in", "Requirements.txt")
        self.assertEqual(scanned_files(file_type.REQUIREMENTS_TXT, *tree), ["requirements.txt"])
