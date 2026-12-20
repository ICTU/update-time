"""Unit tests for the requirements.txt updater finding and reading the sources of compiled files."""

from pathlib import Path
from unittest.mock import patch

from mutation_time.mutation import kills

from update_time.io.filesystem import _EXCLUDE_PATHS
from update_time.io.log import (
    FileContent,
    Logger,
    _compiled_source_reason,
    _missing_source_reason,
    _unscanned_source_reason,
    _unscanned_workspace_root_reason,
)
from update_time.lock_files.compiled_requirements_txt import Unrecompilable
from update_time.package_managers.python.manager_choice import unscanned_uv_workspace_root
from update_time.package_managers.python.requirements_txt_files import _sources
from update_time.primitives.location import Location
from update_time.updaters.update_requirements_txt import _check_loose_requirements

from tests.environment import patch_environ
from tests.update_time.io.log_messages import compiled_file_skipped, compiled_source_unusable
from tests.update_time.lock_files.lock_file_contents import (
    COMPILED_FILE,
    SOURCE_FILE,
    WORKING_DIRECTORY,
    compiled_from,
    requirements_compiled_by_pip_compile,
    requirements_compiled_by_uv,
)
from tests.update_time.manifests.manifest_contents import pyproject

from .requirements_txt_test_cases import (
    COMPILED_FROM_PYPROJECT,
    PUBLISHED,
    PYPROJECT_TOML_SOURCE,
    RequirementsTxtTestCase,
    uv_workspace_root_files,
)


class SourceTest(RequirementsTxtTestCase):
    """Unit tests for finding the sources of a compiled file, and for missing, unreadable, or shared sources."""

    @kills.force_false(_check_loose_requirements, "policy.steers_the_update(reference)")
    def test_an_ignore_update_in_a_source_uv_recompiles_from_is_logged_as_holding_the_update_back(self):
        """Test that an `ignore[update]` on a requirement without an exact pin gets the line saying it held it back."""
        self.run_update(compiled_from("flask>=0.1  # update-time: ignore[update]\n"))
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
        log_method, fields = compiled_source_unusable(COMPILED_FILE, _missing_source_reason(missing))
        self.assert_logged(log_method, **fields)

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
                self.assert_new_versions_logged(PUBLISHED, Location(source, 1), "flask")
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
        log_method, fields = compiled_source_unusable(dev_compiled, _compiled_source_reason(base_compiled))
        self.assert_logged(log_method, **fields)

    def test_a_source_that_is_a_directory_is_warned_about(self):
        """Test that a source the compiled file names but that is a directory is warned about as not found."""
        self.run_update({COMPILED_FILE: requirements_compiled_by_uv("base.in")}, directories=[SOURCE_FILE])
        self.mock_recompile.assert_not_called()
        log_method, fields = compiled_source_unusable(COMPILED_FILE, _missing_source_reason(SOURCE_FILE))
        self.assert_logged(log_method, **fields)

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
                log_method, fields = compiled_source_unusable(COMPILED_FILE, _missing_source_reason(SOURCE_FILE))
                self.assert_logged(log_method, **fields)
                self.assert_no_info_logged()

    def test_a_compiled_file_missing_one_of_its_sources_is_not_recompiled(self):
        """Test that the source that exists is bumped, and the compiled file not recompiled without the other."""
        missing = WORKING_DIRECTORY / "missing.in"
        compiled = f"{requirements_compiled_by_uv('base.in')}    #   -r missing.in\n"
        self.assertEqual(self.run_update(compiled_from(compiled=compiled))[SOURCE_FILE], "flask==1.1\n")
        self.mock_recompile.assert_not_called()
        log_method, fields = compiled_source_unusable(COMPILED_FILE, _missing_source_reason(missing))
        self.assert_logged_among_others(log_method, **fields)

    @kills.delete(
        _sources, "sources = list(readable)", raises="PermissionError: [Errno 13] Permission denied: 'other.in'"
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
                self.assert_new_versions_logged(PUBLISHED, Location(source, 1), "flask")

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
                log_method, fields = compiled_file_skipped(COMPILED_FILE, _unscanned_source_reason(source))
                self.assert_logged(log_method, **fields)
                self.assert_no_info_logged()
                self.assert_no_warnings_logged()

    @kills.force_none(
        unscanned_uv_workspace_root,
        "root if _manager_names(root, root_config).name_uv_alone and not is_scanned(root) else None",
    )
    @kills.replace(
        _sources,
        "source_workspace_root_outside_the_scan(compiled.path, source, root)",
        "source_outside_the_scan(compiled.path, source)",
    )
    def test_a_file_compiled_from_a_member_whose_workspace_root_lies_outside_the_scan_is_left_as_it_is(self):
        """Test that a file compiled from a member uv manages is left as it is where the scan leaves out the root."""
        member = WORKING_DIRECTORY / "member"
        compiled_file, source = member / "requirements.txt", member / "pyproject.toml"
        files = {
            compiled_file: COMPILED_FROM_PYPROJECT,
            source: pyproject("flask>=1"),
            **uv_workspace_root_files("member"),
        }
        with patch("pathlib.Path.cwd", return_value=member):
            self.run_update(files, discovered=[compiled_file])
            self.assert_recompiled()
            self.mock_get.assert_not_called()
            log_method, fields = compiled_file_skipped(
                compiled_file, _unscanned_workspace_root_reason(source, PYPROJECT_TOML_SOURCE)
            )
            self.assert_logged(log_method, **fields)

    def test_a_compiled_file_without_a_source_is_skipped(self):
        """Test that a hash-pinned file without a header is skipped whole, since it does not name a source."""
        contents = "flask==1.0 \\\n    --hash=sha256:abc\n"
        self.assertEqual(self.run_update({COMPILED_FILE: contents})[COMPILED_FILE], contents)
        self.mock_get.assert_not_called()
        self.mock_recompile.assert_not_called()
        log_method, fields = compiled_file_skipped(COMPILED_FILE, "it does not name a source")
        self.assert_logged(log_method, **fields)
        self.assert_no_info_logged()
        self.assert_no_new_version_logged()
        self.assert_no_warnings_logged()
