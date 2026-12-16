"""Unit tests for the pins the requirements.txt updater moves or leaves alone, and for the files it scans."""

import unittest

from mutation_time.mutation import kills

from update_time.domain import file_type
from update_time.domain.redundancy import Cause
from update_time.primitives.location import Location
from update_time.updaters.update_requirements_txt import _update_requirements_txts

from tests.update_time.sources.pypi_answers import dated_pypi_index, pypi_index, pypi_release
from tests.update_time.updaters.fixtures import PYPI_PAST_COOLDOWN_UPLOAD, PYPI_RECENT_UPLOAD
from tests.update_time.updaters.scanning import scanned_files

from .requirements_txt_test_cases import PUBLISHED, RequirementsTxtTestCase


class ScannedRequirementsFilesTest(unittest.TestCase):
    """Unit tests for which requirements files are scanned."""

    @kills.delete(file_type, '"requirements.txt",\n        ')
    @kills.delete(file_type, '"requirements-*.txt",')
    @kills.delete(file_type, '"*-requirements.txt",')
    @kills.delete(file_type, '"requirements_*.txt",')
    @kills.delete(file_type, '"*_requirements.txt",')
    @kills.delete(file_type, '"requirements.*.txt",')
    @kills.delete(file_type, '"*.requirements.txt",')
    @kills.delete(file_type, '"requirements/*.txt",')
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

    @kills.replace(file_type, '"requirements/*.txt",', '"requirements/*",')
    @kills.replace(file_type, "case_sensitive=True", "case_sensitive=False")
    def test_a_file_outside_the_naming_rule_is_skipped(self):
        """Test that a `.in` file in `requirements/` and a name in another case are skipped."""
        tree = ("requirements.txt", "requirements/base.in", "Requirements.txt")
        self.assertEqual(scanned_files(file_type.REQUIREMENTS_TXT, *tree), ["requirements.txt"])


class PinTest(RequirementsTxtTestCase):
    """Unit tests for moving a pin to the newest release past the cooldown, and for leaving the others as they are."""

    def test_no_change(self):
        """Test that a pin already on the latest version is left unchanged."""
        self.assert_file_left_as_it_is(self.updated("flask==1.0\n", self.pypi("1.0")))

    def test_a_pin_whose_metadata_reports_no_project_urls(self):
        """Test that a pin whose metadata reports the project URLs as null is updated, and so is the pin beside it."""
        answers = [
            dated_pypi_index("1.0", "1.1", upload_time=PYPI_PAST_COOLDOWN_UPLOAD),
            pypi_release(project_urls=None),
            *self.pypi("4.14.0", "4.15.0", bump=True),
        ]
        requirements_txt = self.updated("flask==1.0\nhumanize==4.14.0\n", answers)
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

    def test_an_exact_pin_is_bumped_keeping_the_rest_of_its_line(self):
        """Test that an exact pin is bumped to the latest version, keeping its extras, markers, spacing and comment."""
        for case, line in {
            "a plain pin": "flask=={}\n",
            "extras, a marker and a comment": 'flask[async]=={} ; python_version < "3.12"  # keep\n',
            "spaces around == and an aligned comment": "flask == {}          # used by requests\n",
        }.items():
            with self.subTest(case):
                requirements_txt = self.updated(line.format("1.0"), self.pypi("1.0", "1.1", bump=True))
                requirements_txt.write_text.assert_called_once_with(line.format("1.1"))
                self.assert_path_logged(requirements_txt)
                self.assert_new_version_logged("flask", PUBLISHED, Location(requirements_txt, 1))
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
