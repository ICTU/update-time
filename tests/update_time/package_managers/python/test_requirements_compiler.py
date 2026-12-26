"""Unit tests for recompiling a requirements file that uv or pip-compile compiled."""

import errno
from datetime import timedelta
from subprocess import CalledProcessError  # nosec
from typing import Final, override
from unittest.mock import DEFAULT, Mock
lazy from collections.abc import Mapping, Sequence
lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.bound import BoundRedundancy, UpdateLevel
from update_time.domain.cooldown import COOLDOWN
from update_time.domain.redundancy import RedundantBound
from update_time.domain.reference import combined_marker, level_in_force
from update_time.domain.version import VersionScheme
from update_time.io.log import FileContent, Logger, ToolTask, WriteFailureConsequence
from update_time.lock_files import compiled_requirements_txt
from update_time.lock_files.compiled_requirements_txt import CompiledRequirementsTxt
from update_time.package_managers.moved_versions import moved_versions
from update_time.package_managers.python import pip_tools
from update_time.package_managers.python.moved_versions import log_moved_versions
from update_time.package_managers.python.pin_cutoff import _names_a_pypi_release, _young_pin_cutoff, package_cutoffs
from update_time.package_managers.python.requirements_compiler import RequirementsCompiler, _leaves_out
from update_time.package_managers.python.requirements_txt_files import _compiler_for
from update_time.package_managers.python.uv.requirements_compiler import UvPipCompile
from update_time.primitives.command import Command
from update_time.primitives.location import Location

from tests.environment import patch_environ
from tests.file_mocks import FULL_DISK, FakeFiles
from tests.http_mocks import error_response, patch_get
from tests.process_mocks import SUBPROCESS_RUN_OPTIONS
from tests.update_time.domain_objects import days_ago
from tests.update_time.io.log_fields import published_version
from tests.update_time.lock_files.lock_file_contents import (
    COMPILED_FILE,
    SOURCE_FILE,
    WORKING_DIRECTORY,
    compiled_from,
    requirements_compiled_by_pip_compile,
    requirements_compiled_by_uv,
)
from tests.update_time.manifests.manifest_contents import pyproject
from tests.update_time.run_settings import max_update_level
from tests.update_time.sources.pypi_answers import (
    PYPI_OLD_UPLOAD,
    UPLOAD_TIME_WITHOUT_CHANGELOG,
    YOUNG_CUTOFF,
    pypi_answer,
    pypi_index,
    pypi_release,
    young_pypi_answer,
)

from .uv.uv_settings import (
    CONFIGURED_EXCLUDE_NEWER,
    UNREADABLE_SETTINGS,
    UvSettingsTestCase,
    unreadable_settings_fields,
)

# The line Update-time writes into a source to say it manages the `exclude-newer` the compiled file records.
_UV_MANAGED_BY_COMMENT_LINE: Final[str] = (
    "# Update-time sets the exclude-newer in the compiled file's header; remove this line to set the "
    "exclude-newer yourself"
)
# The line Update-time writes into a source to say it manages the `uploaded-prior-to` a pip-compile file records.
_PIP_MANAGED_BY_COMMENT_LINE: Final[str] = (
    "# Update-time sets the uploaded-prior-to in the compiled file's header; remove this line to set the "
    "uploaded-prior-to yourself"
)

# `requirements_compiled_by_uv("base.in")` records these arguments in its header, after uv's own words.
_UV_TOOL: Final[tuple[str, ...]] = ("uv", "pip", "compile")
_UV_HEADER_ARGUMENTS: Final[tuple[str, ...]] = ("base.in", "-o", "requirements.txt")
_UV_COMMAND: Final[tuple[str, ...]] = (*_UV_TOOL, *_UV_HEADER_ARGUMENTS)
# The command of a header that names `dev.in` as a source before `base.in`.
_UV_DEV_COMMAND: Final[tuple[str, ...]] = (*_UV_TOOL, "dev.in", *_UV_HEADER_ARGUMENTS)
# `requirements_compiled_by_pip_compile("base.in")` records this command in its header.
_PIP_COMMAND: Final[tuple[str, ...]] = ("pip-compile", "--output-file=requirements.txt", "base.in")
# The compiled file pins werkzeug for flask, while the source does not declare it.
_TRANSITIVE_PIN: Final[str] = "werkzeug==3.0\n    # via flask\n"
# The compiled file can name `dev.in` as a second source, and hold this pin for it.
_DEV: Final[Path] = WORKING_DIRECTORY / "dev.in"


class RecompileTest(UvSettingsTestCase):
    """Unit tests for recompiling a requirements file that uv or pip-compile compiled."""

    # What `pip config list` answers: no setting at all, unless a test sets one or makes pip fail.
    pip_config: str | BaseException = ""

    @override
    def setUp(self) -> None:
        """Have PyPI date every version before the cooldown started, unless a test has it answer otherwise."""
        super().setUp()
        self.mock_get = self.enterContext(patch_get(Mock(side_effect=pypi_answer)))

    @kills.replace(UvPipCompile.settings_hold_cutoff, "compile_directory", "path.parent")
    def test_a_compiled_file_is_recompiled_with_the_command_its_header_records(self):
        """Test that uv reads its settings for the header's command, and runs it, where the file was compiled."""
        compiled, source = (
            WORKING_DIRECTORY / "docs" / "requirements.txt",
            WORKING_DIRECTORY / "docs" / "requirements.in",
        )
        contents = requirements_compiled_by_uv("docs/requirements.in", output="docs/requirements.txt")
        self.recompile({compiled: contents + _TRANSITIVE_PIN, source: "flask==1.0\n"}, compiled)
        upgrades = ("--upgrade-package", "flask", "--upgrade-package", "werkzeug")
        header = ("docs/requirements.in", "-o", "docs/requirements.txt")
        self.assert_recompiled(
            "--exclude-newer", "7 days", *upgrades, command=(*_UV_TOOL, *header), cwd=WORKING_DIRECTORY
        )
        settings = Command(*_UV_TOOL, *header, "--show-settings")
        self.mock_run.assert_any_call(settings, **SUBPROCESS_RUN_OPTIONS, cwd=WORKING_DIRECTORY)

    def recompile(
        self,
        files: Mapping[Path, str],
        compiled: Path = COMPILED_FILE,
        failing_writes: Sequence[OSError] = (),
        failing_read_after_recompile: OSError | None = None,
    ) -> FakeFiles:
        """Recompile the compiled file among the files, and return the files the recompile left.

        A failing read after the recompile raises the error on each read of the compiled file once the tool has run.
        """
        fake_files = FakeFiles(files, failing_writes=failing_writes)
        if failing_read_after_recompile is not None:

            def make_the_compiled_file_unreadable(command: Command, **options: object) -> Mock:
                if _is_the_recompile(command):
                    fake_files.read_errors[compiled] = failing_read_after_recompile
                return self.run_tool(command, **options)

            self.mock_run.side_effect = make_the_compiled_file_unreadable
        self.mock_run.reset_mock()  # So a case of a table sees only the processes its own recompile started
        with fake_files.patched():
            _compiler_for(CompiledRequirementsTxt.read(compiled)).recompile()
        return fake_files

    @override
    def run_tool(self, command: Command, /, **_options: object) -> Mock:
        """Answer `--show-settings` and `pip config list` as the test sets them, the rest with a stub."""
        if command[:3] == ("pip", "config", "list"):
            if isinstance(self.pip_config, BaseException):
                raise self.pip_config
            return Mock(stdout=self.pip_config, stderr="")
        if "--show-settings" not in command:
            return DEFAULT
        exclude_newer = CONFIGURED_EXCLUDE_NEWER if "--exclude-newer" in command else self.configured_exclude_newer
        return self.uv_settings(exclude_newer)

    def assert_recompiled(
        self, *options: str, command: tuple[str, ...] = _UV_COMMAND, cwd: Path = WORKING_DIRECTORY
    ) -> None:
        """Assert that the tool ran the command the header records, quietly and with the options, in the directory."""
        self.mock_run.assert_any_call(Command(*command, "--quiet", *options), **SUBPROCESS_RUN_OPTIONS, cwd=cwd)

    def test_a_file_pip_compile_compiled_is_recompiled_with_the_command_its_header_records(self):
        """Test that pip-compile runs the header's command where the file was compiled, upgrading every pin."""
        self.recompile(compiled_from(compiled=requirements_compiled_by_pip_compile("base.in") + _TRANSITIVE_PIN))
        upgrades = ("--upgrade-package", "flask", "--upgrade-package", "werkzeug")
        self.assert_recompiled("--uploaded-prior-to", "P7D", *upgrades, command=_PIP_COMMAND)

    @kills.replace(compiled_requirements_txt, r"(?:[ \t].*)?", r"\s.*")
    def test_a_file_pip_compile_compiled_without_arguments_is_recompiled_without_arguments(self):
        """Test that a header recording a bare `pip-compile` has pip-compile recompile the file in its directory."""
        source = WORKING_DIRECTORY / "requirements.in"
        contents = requirements_compiled_by_pip_compile("requirements.in", output=None)
        bare = contents.replace("#    pip-compile requirements.in\n", "#    pip-compile\n")
        self.recompile({COMPILED_FILE: bare, source: "flask==1.0\n"})
        self.assert_recompiled("--uploaded-prior-to", "P7D", "--upgrade-package", "flask", command=("pip-compile",))

    def test_a_file_pip_compile_compiled_without_an_output_is_recompiled_where_the_named_source_implies(self):
        """Test that pip-compile runs in the directory its named source implies, not its first annotated one."""
        compiled = WORKING_DIRECTORY / "sub" / "requirements.txt"
        contents = requirements_compiled_by_pip_compile("sub/requirements.in", output=None)
        contents = contents.replace("flask==1.0\n", "aaa==1.0\n    # via -r sub/base.in\nflask==1.0\n")
        files: dict[Path, str] = {
            compiled: contents,
            WORKING_DIRECTORY / "sub" / "requirements.in": "-r base.in\nflask==1.0\n",
            WORKING_DIRECTORY / "sub" / "base.in": "aaa==1.0\n",
        }
        self.recompile(files, compiled)
        upgrades = ("--upgrade-package", "aaa", "--upgrade-package", "flask")
        self.assert_recompiled("--uploaded-prior-to", "P7D", *upgrades, command=("pip-compile", "sub/requirements.in"))

    def test_a_file_uv_compiled_to_another_file_does_not_start_a_process(self):
        """Test that a file whose header records another file as its output is left to the user."""
        self.recompile(compiled_from(compiled=requirements_compiled_by_uv("base.in", output="other.txt")))
        self.mock_run.assert_not_called()

    def test_a_file_uv_compiled_to_standard_output_becomes_what_uv_prints(self):
        """Test that uv recompiles a file it printed, in the file's directory, and that what it prints is the file."""
        compiled = requirements_compiled_by_uv("base.in", output=None)
        printed = f"{compiled}werkzeug==3.1\n    # via flask\n"
        self.have_uv_print(printed)
        files = self.recompile(compiled_from(compiled=compiled))
        self.assert_recompiled(
            "--exclude-newer", "7 days", "--upgrade-package", "flask", command=(*_UV_TOOL, "base.in")
        )
        self.assertEqual(files[COMPILED_FILE], printed)

    def have_uv_print(self, contents: str) -> None:
        """Have the stubbed uv print the contents to standard output when it compiles."""

        def print_the_contents(command: Command, **options: object) -> Mock:
            if _is_the_recompile(command):
                return Mock(stdout=contents, stderr="")
            return self.run_tool(command, **options)

        self.mock_run.side_effect = print_the_contents

    @kills.replace(
        RequirementsCompiler._write_compiled, "result is WriteResult.WRITTEN", "result is not WriteResult.NOT_RESTORED"
    )
    def test_a_compiled_file_whose_write_fails_keeps_its_text_and_is_reported(self):
        """Test that a compiled file whose write fails partway, as on a full disk, keeps its text and is reported."""
        compiled = requirements_compiled_by_uv("base.in", output=None)
        self.have_uv_print(f"{compiled}werkzeug==3.1\n    # via flask\n")
        files = self.recompile(compiled_from(compiled=compiled), failing_writes=[FULL_DISK])
        self.assertEqual(files[COMPILED_FILE], compiled)
        self.assertEqual(files[SOURCE_FILE], "flask==1.0\n")
        self.assert_file_not_written_logged(COMPILED_FILE, FULL_DISK, WriteFailureConsequence.COMPILED_PINS)

    @kills.replace(
        RequirementsCompiler._write_compiled, "result is WriteResult.WRITTEN", "result is not WriteResult.NOT_WRITTEN"
    )
    def test_a_compiled_file_whose_write_back_fails_as_well_is_reported_as_not_restored(self):
        """Test that a compiled file whose write and write-back fail is reported as not restored, and nothing else."""
        compiled = requirements_compiled_by_uv("base.in", output=None)
        self.have_uv_print(f"{compiled}werkzeug==3.1\n    # via flask\n")
        self.recompile(compiled_from(compiled=compiled), failing_writes=[FULL_DISK, FULL_DISK])
        self.assert_no_info_logged()
        self.assert_file_not_restored_logged(COMPILED_FILE, FULL_DISK)

    @patch_environ({COOLDOWN.name: "14"})
    def test_the_cooldown_is_passed_and_the_managed_by_comment_written_where_the_header_records_no_exclude_newer(self):
        """Test that uv gets the cooldown as its `exclude-newer`, and the source says Update-time manages that."""
        files = self.recompile(compiled_from())
        self.assert_recompiled("--exclude-newer", "14 days", "--upgrade-package", "flask")
        self.assertEqual(files[SOURCE_FILE], f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n")
        self.assert_logged_among_others(
            Logger.configured_cooldown,
            location=Location(SOURCE_FILE),
            configured=Location(COMPILED_FILE),
            cooldown="14 days",
            setting="uv exclude-newer",
        )

    @kills.replace(
        RequirementsCompiler._write_managed_by_comment,
        'new_text = f"{line}{line_ending(text)}{text}"',
        'new_text = f"{line}\\n{text}"',
    )
    def test_the_managed_by_comment_takes_the_line_endings_of_its_source(self):
        """Test that the managed-by comment ends in the line ending of the source it goes into, such as CRLF."""
        files = self.recompile(compiled_from("flask==1.0\r\n"))
        self.assertEqual(files[SOURCE_FILE], f"{_UV_MANAGED_BY_COMMENT_LINE}\r\nflask==1.0\r\n")

    @kills.replace(
        RequirementsCompiler._write_managed_by_comment, "is WriteResult.WRITTEN", "is not WriteResult.NOT_RESTORED"
    )
    def test_a_source_whose_managed_by_comment_fails_to_be_written_keeps_its_text_and_is_reported(self):
        """Test that a source whose managed-by comment fails to be written keeps its text, and is reported instead."""
        self.assertEqual(self.recompile(compiled_from(), failing_writes=[FULL_DISK])[SOURCE_FILE], "flask==1.0\n")
        self.assert_no_info_logged()
        self.assert_file_not_written_logged(SOURCE_FILE, FULL_DISK, WriteFailureConsequence.COMPILED_COOLDOWN)

    @kills.replace(
        RequirementsCompiler._write_managed_by_comment, "is WriteResult.WRITTEN", "is not WriteResult.NOT_WRITTEN"
    )
    def test_a_source_whose_write_back_fails_as_well_is_reported_as_not_restored(self):
        """Test that a source whose comment write and write-back fail is reported as not restored, and nothing else."""
        self.recompile(
            compiled_from(),
            failing_writes=[FULL_DISK, FULL_DISK],
        )
        self.assert_no_info_logged()
        self.assert_file_not_restored_logged(SOURCE_FILE, FULL_DISK)

    @kills.delete(RequirementsCompiler._report_moved_versions, ", report")
    @kills.replace(
        RequirementsCompiler._report_moved_versions,
        "readable(self.compiled.path, report)",
        "read(self.compiled.path)",
        raises="PermissionError: [Errno 13] Permission denied",
    )
    def test_a_compiled_file_that_cannot_be_read_after_the_recompile_is_warned_about(self):
        """Test that a compiled file the run cannot read back after the recompile is warned about, and nothing else."""
        compiled = requirements_compiled_by_uv("base.in") + _TRANSITIVE_PIN
        denied = PermissionError(errno.EACCES, "Permission denied")
        source = f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n"
        self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: source}, failing_read_after_recompile=denied)
        self.assert_no_info_logged()
        self.assert_unreadable_file_logged(COMPILED_FILE, FileContent.LOCKED_VERSIONS, denied)

    @patch_environ({COOLDOWN.name: "14"})
    def test_pip_compile_gets_the_cooldown_and_the_managed_by_comment_written_where_the_header_records_no_cutoff(self):
        """Test that pip-compile gets the cooldown, and the source says Update-time manages its `uploaded-prior-to`."""
        files = self.recompile(compiled_from(compiled=requirements_compiled_by_pip_compile("base.in")))
        self.assert_recompiled("--uploaded-prior-to", "P14D", "--upgrade-package", "flask", command=_PIP_COMMAND)
        self.assertEqual(files[SOURCE_FILE], f"{_PIP_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n")
        self.assert_logged_among_others(
            Logger.configured_cooldown,
            location=Location(SOURCE_FILE),
            configured=Location(COMPILED_FILE),
            cooldown="P14D",
            setting="pip-compile uploaded-prior-to",
        )

    @kills.delete(
        CompiledRequirementsTxt._output_name, 'source.with_name("requirements.txt") if is_pyproject_toml(source) else '
    )
    def test_pip_compile_gets_the_managed_by_comment_written_at_the_top_of_a_pyproject_toml_source(self):
        """Test that pip-compile recompiles a file from a pyproject.toml, which then starts with the comment."""
        pyproject_toml = WORKING_DIRECTORY / "pyproject.toml"
        compiled = requirements_compiled_by_pip_compile("pyproject.toml", output=None)
        source = pyproject("flask>=1")
        files = self.recompile({COMPILED_FILE: compiled, pyproject_toml: source})
        command = ("pip-compile", "pyproject.toml")
        self.assert_recompiled("--uploaded-prior-to", "P7D", "--upgrade-package", "flask", command=command)
        self.assertEqual(files[pyproject_toml], f"{_PIP_MANAGED_BY_COMMENT_LINE}\n{source}")

    @patch_environ({COOLDOWN.name: "14"})
    def test_pip_compile_gets_the_cooldown_in_place_of_the_cutoff_in_the_header_where_a_source_carries_the_comment(
        self,
    ):
        """Test that pip-compile gets the cooldown, not an earlier run's cutoff, and the comment is not repeated."""
        compiled = requirements_compiled_by_pip_compile("base.in", options="--uploaded-prior-to=P7D")
        source = f"{_PIP_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n"
        files = self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: source})
        self.assert_recompiled("--uploaded-prior-to", "P14D", "--upgrade-package", "flask", command=_PIP_COMMAND)
        self.assertEqual(files[SOURCE_FILE], source)

    @kills.replace(pip_tools, r"^[^.\n]*\.uploaded", r"^\w*\.uploaded", case="the environment")
    @kills.replace(pip_tools, r"^[^.\n]*\.uploaded", r"^:env:\.uploaded", case="a config file")
    def test_pip_compile_gets_no_cooldown_where_pips_settings_hold_an_uploaded_prior_to(self):
        """Test that pip-compile does not get the cooldown where pip's config or environment sets its cutoff."""
        cases = {
            "a config file": "global.uploaded-prior-to='P700D'\n",
            "the environment": ":env:.uploaded-prior-to='P700D'\n",
        }
        for case, pip_config in cases.items():
            with self.subTest(case):
                self.pip_config = pip_config
                files = self.recompile(compiled_from(compiled=requirements_compiled_by_pip_compile("base.in")))
                self.assert_recompiled("--upgrade-package", "flask", command=_PIP_COMMAND)
                self.assertEqual(files[SOURCE_FILE], "flask==1.0\n")
                self.assert_cooldown_already_set_logged(COMPILED_FILE, "pip-compile uploaded-prior-to")

    @kills.delete_statement(
        pip_tools.PipCompile.settings_hold_cutoff,
        'self.log.settings_unreadable(self.compiled.path, "pip", "uploaded-prior-to", config)',
    )
    def test_pip_compile_gets_the_cooldown_with_a_warning_where_pips_settings_cannot_be_read(self):
        """Test that pip-compile gets the cooldown, with a warning, where pip does not list its settings."""
        no_pip = FileNotFoundError(2, "No such file or directory", "pip")
        self.pip_config = no_pip
        files = self.recompile(compiled_from(compiled=requirements_compiled_by_pip_compile("base.in")))
        self.assert_recompiled("--uploaded-prior-to", "P7D", "--upgrade-package", "flask", command=_PIP_COMMAND)
        self.assertEqual(files[SOURCE_FILE], f"{_PIP_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n")
        self.assert_logged(
            Logger.settings_unreadable,
            location=Location(COMPILED_FILE),
            tool="pip",
            setting="uploaded-prior-to",
            reason=str(no_pip),
        )

    def test_a_cutoff_the_header_records_is_passed_on_to_pip_compile_where_no_source_carries_the_comment(self):
        """Test that pip-compile gets the user's cutoff as the header records it, and the source stays as it is."""
        cutoff = "--uploaded-prior-to=2026-10-01"
        files = self.recompile(compiled_from(compiled=requirements_compiled_by_pip_compile("base.in", options=cutoff)))
        self.assert_recompiled(
            "--upgrade-package", "flask", command=("pip-compile", "--output-file=requirements.txt", cutoff, "base.in")
        )
        self.assertEqual(files[SOURCE_FILE], "flask==1.0\n")
        self.assert_cooldown_already_set_logged(COMPILED_FILE, "pip-compile uploaded-prior-to")

    @patch_environ({COOLDOWN.name: "14"})
    def test_the_cooldown_replaces_the_exclude_newer_the_header_records_where_a_source_carries_the_managed_by_comment(
        self,
    ):
        """Test that uv gets the cooldown, not an earlier run's `exclude-newer`, and the comment is not repeated."""
        cases = {"an exclude-newer set by an earlier run": "--exclude-newer 7 days", "no exclude-newer": ""}
        for case, options in cases.items():
            with self.subTest(case):
                compiled = requirements_compiled_by_uv("base.in", options=options)
                source = f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n"
                files = self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: source})
                self.assert_recompiled("--exclude-newer", "14 days", "--upgrade-package", "flask")
                self.assertEqual(files[SOURCE_FILE], source)
                self.assert_none_logged(Logger.configured_cooldown, "configured cooldown")

    def test_an_exclude_newer_the_header_records_is_passed_on_where_no_source_carries_the_managed_by_comment(self):
        """Test that uv gets the `exclude-newer` the user compiled with, and that the source stays without a comment."""
        compiled = requirements_compiled_by_uv("base.in", options="--exclude-newer 2024-06-01")
        files = self.recompile(compiled_from(compiled=compiled))
        header = (*_UV_HEADER_ARGUMENTS, "--exclude-newer", "2024-06-01")
        self.assert_recompiled("--upgrade-package", "flask", command=(*_UV_TOOL, *header))
        self.assertEqual(files[SOURCE_FILE], "flask==1.0\n")
        self.assert_cooldown_already_set_logged(COMPILED_FILE, "uv exclude-newer")

    def test_no_exclude_newer_is_passed_where_the_project_configures_one(self):
        """Test that uv does not get the cooldown where its settings hold an `exclude-newer`, whatever a source says."""
        self.configured_exclude_newer = CONFIGURED_EXCLUDE_NEWER
        cases = {
            "without the managed-by comment": "flask==1.0\n",
            "with it": f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n",
        }
        for case, source in cases.items():
            with self.subTest(case):
                files = self.recompile(compiled_from(source))
                self.assert_recompiled("--upgrade-package", "flask")
                self.assertEqual(files[SOURCE_FILE], source)
                self.assert_cooldown_already_set_logged(COMPILED_FILE, "uv exclude-newer")

    def test_the_cooldown_is_passed_where_uvs_settings_cannot_be_read(self):
        """Test that Update-time warns, and passes the cooldown, where uv does not say whether its settings hold one."""
        for case, (answer, reason) in UNREADABLE_SETTINGS.items():
            with self.subTest(case):
                self.settings_answer = answer
                files = self.recompile(compiled_from())
                self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "flask")
                self.assertEqual(files[SOURCE_FILE], f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask==1.0\n")
                self.assert_logged_among_others(
                    Logger.settings_unreadable,
                    location=Location(COMPILED_FILE),
                    **unreadable_settings_fields(reason),
                )

    def test_a_package_one_of_its_declarations_holds_back_is_not_upgraded(self):
        """Test that an `ignore[update]` in either source holds back a package that both sources declare."""
        held_back, declared = "flask>=1  # update-time: ignore[update]\n", "flask>=1\n"
        cases = {
            "in the source annotated first": (held_back, declared),
            "in the source annotated last": (declared, held_back),
        }
        for case, (base, dev) in cases.items():
            with self.subTest(case):
                self.recompile(
                    {COMPILED_FILE: _compiled_from_dev_and_base(), SOURCE_FILE: base, _DEV: f"werkzeug==3.0\n{dev}"}
                )
                upgrades = ("--upgrade-package", "werkzeug")
                self.assert_recompiled("--exclude-newer", "7 days", *upgrades, command=_UV_DEV_COMMAND)

    def test_the_bounds_of_each_declaration_of_a_package_narrow_its_upgrade_together(self):
        """Test that uv may upgrade a package that both sources declare only to the versions each bound keeps."""
        below_five = "flask>=0.1  # update-time: allow[update<5]\n"
        cases = {
            "a bound in each source": (below_five, "flask>=0.1  # update-time: ignore[update<0.5]\n", "flask<5,>=0.5"),
            "a bound in the source annotated first alone": (below_five, "flask>=0.1\n", "flask<5"),
        }
        for case, (base, dev, upgrade) in cases.items():
            with self.subTest(case):
                self.recompile(
                    {COMPILED_FILE: _compiled_from_dev_and_base(), SOURCE_FILE: base, _DEV: f"werkzeug==3.0\n{dev}"}
                )
                upgrades = ("--upgrade-package", upgrade, "--upgrade-package", "werkzeug")
                self.assert_recompiled("--exclude-newer", "7 days", *upgrades, command=_UV_DEV_COMMAND)

    @kills.replace(
        combined_marker,
        "max(references, key=lambda reference: reference.max_update_level)",
        "references[0]",
        case="in the source annotated last",
    )
    @kills.replace(combined_marker, "strictest = max(", "strictest = min(", case="in the source annotated first")
    def test_the_strictest_level_of_the_declarations_of_a_package_narrows_its_upgrade(self):
        """Test that uv may upgrade a package that both sources declare only as far as the stricter level allows."""
        minor = "flask>=0.1  # update-time: set[max-update-level=minor]\n"
        patch = "flask>=0.1  # update-time: set[max-update-level=patch]\n"
        cases = {"in the source annotated first": (patch, minor), "in the source annotated last": (minor, patch)}
        for case, (base, dev) in cases.items():
            with self.subTest(case):
                self.recompile(
                    {COMPILED_FILE: _compiled_from_dev_and_base(), SOURCE_FILE: base, _DEV: f"werkzeug==3.0\n{dev}"}
                )
                upgrades = ("--upgrade-package", "flask==1.0.*", "--upgrade-package", "werkzeug")
                self.assert_recompiled("--exclude-newer", "7 days", *upgrades, command=_UV_DEV_COMMAND)

    @kills.replace(level_in_force, "value_or(MAX_UPDATE_LEVEL.get())", "value_or(MAX_UPDATE_LEVEL.default)")
    def test_a_package_no_source_declares_takes_the_runs_level(self):
        """Test that uv may upgrade a package the compiled file pins for another one only as far as the run's level."""
        with max_update_level(UpdateLevel.MINOR):
            self.recompile(
                {COMPILED_FILE: requirements_compiled_by_uv("base.in") + _TRANSITIVE_PIN, SOURCE_FILE: "flask>=1\n"}
            )
        upgrades = ("--upgrade-package", "flask==1.*", "--upgrade-package", "werkzeug==3.*")
        self.assert_recompiled("--exclude-newer", "7 days", *upgrades)

    def test_a_package_the_source_holds_back_is_not_upgraded(self):
        """Test that uv does not upgrade a package whose marker in the source holds its update back."""
        cases = {
            "ignore[update]": "flask>=1  # update-time: ignore[update]\n",
            "ignore[update] on a name spelled otherwise": "Flask>=1  # update-time: ignore[update]\n",
            "a bound leaving out the pinned version": "flask>=1  # update-time: allow[update<1]\n",
            "a bound dropping a range from the middle": "flask>=1  # update-time: ignore[update>=2,<3]\n",
            "a bound dropping a compatible release": "flask>=1  # update-time: ignore[update~=2.0]\n",
        }
        for case, source in cases.items():
            with self.subTest(case):
                self.recompile(
                    {COMPILED_FILE: requirements_compiled_by_uv("base.in") + _TRANSITIVE_PIN, SOURCE_FILE: source}
                )
                self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "werkzeug")

    def test_a_file_compiled_from_a_pyproject_toml_is_recompiled_with_its_options_steered_by_its_markers(self):
        """Test that uv recompiles a file compiled from a pyproject.toml with the header's options and its markers."""
        compiled = requirements_compiled_by_uv("pyproject.toml", options="--extra dev") + _TRANSITIVE_PIN
        source = pyproject("flask>=1", marker="ignore[update]")
        self.recompile({COMPILED_FILE: compiled, WORKING_DIRECTORY / "pyproject.toml": source})
        command = (*_UV_TOOL, "pyproject.toml", "-o", "requirements.txt", "--extra", "dev")
        self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "werkzeug", command=command)

    def test_a_bound_in_the_source_that_decides_nothing_at_the_pinned_version_is_redundant(self):
        """Test that a bound that never has an effect, or blocks every update, at the pinned version is warned about."""
        for directive, redundancy in {
            "allow[update>=0.1]": BoundRedundancy.NO_EFFECT,
            "ignore[update>=0]": BoundRedundancy.BLOCKS_ALL,
        }.items():
            with self.subTest(directive):
                self.recompile(compiled_from(f"flask>=0.1  # update-time: {directive}\n"))
                reason = RedundantBound(redundancy, "1.0")
                self.assert_redundant_directive_logged(
                    reason, "flask", Location(SOURCE_FILE, 1), directive, among_others=True
                )

    @kills.force_true(RequirementsCompiler._warn_if_the_bound_is_redundant, "not declaration.current_version")
    def test_a_bound_on_an_exact_pin_in_the_source_is_not_judged_by_the_recompile(self):
        """Test that the recompile does not warn about a bound on an exact pin, which the update judges."""
        self.recompile(compiled_from("flask==1.0  # update-time: allow[update>=0.1]\n"))
        self.assert_no_redundant_directive_logged()

    def test_a_bound_in_the_source_narrows_the_upgrade(self):
        """Test that uv may upgrade a package only to the versions its bound in the source keeps."""
        cases = {
            "allow[update<2]": "flask<2",
            "ignore[update>=2]": "flask<2",
            "ignore[update>2]": "flask<=2",
            "ignore[update<0.5]": "flask>=0.5",
            "ignore[update<=0.5]": "flask>0.5",
            "ignore[update==2.*]": "flask!=2.*",
            "ignore[update!=1.0]": "flask==1.0",
            "set[max-update-level=minor]": "flask==1.*",
        }
        for bound, upgrade in cases.items():
            with self.subTest(bound):
                self.recompile(compiled_from(f"flask>=0.1  # update-time: {bound}\n"))
                self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", upgrade)

    def test_a_level_and_a_bound_in_the_source_narrow_the_upgrade_together(self):
        """Test that uv may upgrade a package only to the versions both its level and its bound in the source keep."""
        self.recompile(compiled_from("flask>=0.1  # update-time: set[max-update-level=minor] allow[update<1.5]\n"))
        self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "flask<1.5,==1.*")

    def test_a_cooldown_in_the_source_applies_to_its_package(self):
        """Test that uv gets the cooldown a requirement's marker sets as the `exclude-newer` of that package alone."""
        self.recompile(compiled_from("flask>=1  # update-time: set[cooldown=30]\n"))
        cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", "flask=30 days")
        self.assert_recompiled(*cooldowns, "--upgrade-package", "flask")

    def test_an_exact_pin_younger_than_its_cooldown_gets_its_publication_date_as_the_cutoff(self):
        """Test that uv gets the moment a young pinned version was published as the cutoff of its package."""
        self.mock_get.side_effect = young_pypi_answer
        cases = {
            "without a marker": "flask==1.0\n",
            "with a marker": "flask==1.0  # update-time: set[cooldown=30]\n",
            "beside a requirement without an exact pin": "flask==1.0\nflask>=1\n",
        }
        for case, source in cases.items():
            with self.subTest(case):
                self.recompile(compiled_from(source))
                cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", f"flask={YOUNG_CUTOFF}")
                self.assert_recompiled(*cooldowns, "--upgrade-package", "flask")

    def test_a_young_exact_pin_that_the_compiled_file_does_not_hold_yet_gets_its_publication_date(self):
        """Test that uv gets the cutoff of a young pin added to the source since the file was compiled."""
        self.mock_get.side_effect = young_pypi_answer
        self.recompile(compiled_from("flask>=1\nwerkzeug==1.0\n"))
        cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", f"werkzeug={YOUNG_CUTOFF}")
        self.assert_recompiled(*cooldowns, "--upgrade-package", "flask")

    @kills.force_true(_names_a_pypi_release, "names_a_release(reference)")
    def test_a_young_exact_pin_that_a_source_of_its_own_serves_gets_no_cutoff(self):
        """Test that PyPI is not asked about a pin that a path serves, so uv does not get a cutoff for its package."""
        self.mock_get.side_effect = young_pypi_answer
        source = f'{pyproject("flask==1.0")}[tool.uv.sources]\nflask = {{ path = "../flask" }}\n'
        compiled = requirements_compiled_by_uv("pyproject.toml")
        self.recompile({COMPILED_FILE: compiled, WORKING_DIRECTORY / "pyproject.toml": source})
        command = (*_UV_TOOL, "pyproject.toml", "-o", "requirements.txt")
        self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "flask", command=command)
        self.mock_get.assert_not_called()

    @kills.delete(RequirementsCompiler._package_cutoffs, " if not _is_build_requirement(declaration)")
    def test_a_young_build_requirement_gives_its_package_no_cutoff(self):
        """Test that uv does not get a cutoff for a dependency that a young pin of the build requirements names too."""
        self.mock_get.side_effect = young_pypi_answer
        source = f'{pyproject("flask>=1")}[build-system]\nrequires = ["flask==1.0"]\n'
        compiled = requirements_compiled_by_uv("pyproject.toml")
        self.recompile({COMPILED_FILE: compiled, WORKING_DIRECTORY / "pyproject.toml": source})
        command = (*_UV_TOOL, "pyproject.toml", "-o", "requirements.txt")
        self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "flask", command=command)

    @kills.replace(_leaves_out, "map(normalized_python_name, command", "iter(command", case="an extra named")
    @kills.delete(_leaves_out, 'not command.has_option("--all-extras") and ', case="every extra")
    @kills.force_false(_leaves_out, "reference.group not in groups", case="a group left out")
    @kills.force_true(_leaves_out, "reference.group not in groups", case="a group named")
    @kills.delete(_leaves_out, '.rpartition(":")[-1]', case="a group named with its file")
    def test_a_young_exact_pin_in_an_extra_or_a_group_gets_its_cutoff_where_the_command_includes_it(self):
        """Test that uv gets the cutoff of a young pin only where the header names the extra or group declaring it."""
        self.mock_get.side_effect = young_pypi_answer
        extra, group = "project.optional-dependencies", "dependency-groups"
        cutoff = ("--exclude-newer-package", f"flask={YOUNG_CUTOFF}")
        for case, (table, options, cutoffs) in {
            "an extra named": (extra, ("--extra", "docs", "--extra=test-All"), cutoff),
            "every extra": (extra, ("--all-extras",), cutoff),
            "a group left out": (group, ("--extra", "test-all"), ()),
            "a group named": (group, ("--group", "test-all"), cutoff),
            "a group named with its file": (group, ("--group", "pyproject.toml:test-all"), cutoff),
        }.items():
            with self.subTest(case):
                source = f'{pyproject("flask>=1")}[{table}]\nTest_all = ["flask==1.0"]\n'
                compiled = requirements_compiled_by_uv("pyproject.toml", options=" ".join(options))
                self.recompile({COMPILED_FILE: compiled, WORKING_DIRECTORY / "pyproject.toml": source})
                command = (*_UV_TOOL, "pyproject.toml", "-o", "requirements.txt", *options)
                self.assert_recompiled(
                    "--exclude-newer", "7 days", *cutoffs, "--upgrade-package", "flask", command=command
                )

    @kills.replace(
        RequirementsCompiler._package_cutoffs,
        """replace(declaration, current_version="") if _leaves_out(command, declaration) else declaration
            for declaration in declarations
            if not""",
        """declaration
            for declaration in declarations
            if not _leaves_out(command, declaration) and not""",
    )
    @kills.force_false(_leaves_out, "reference.extra not in extras")
    def test_the_cooldown_of_a_young_exact_pin_in_an_extra_left_out_is_the_one_its_marker_sets(self):
        """Test that uv gets the cooldown a marker sets in an extra the header leaves out, and not the pin's cutoff."""
        self.mock_get.side_effect = young_pypi_answer
        compiled = requirements_compiled_by_uv("pyproject.toml")
        extra = '[project.optional-dependencies]\ntest = ["flask==1.0"]  # update-time: set[cooldown=30]\n'
        self.recompile({COMPILED_FILE: compiled, WORKING_DIRECTORY / "pyproject.toml": pyproject("flask>=1") + extra})
        command = (*_UV_TOOL, "pyproject.toml", "-o", "requirements.txt")
        cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", "flask=30 days")
        self.assert_recompiled(*cooldowns, "--upgrade-package", "flask", command=command)

    def test_a_young_exact_pin_gets_its_cutoff_where_the_project_holds_the_cooldown_update_time_manages(self):
        """Test that uv gets the cutoff of a young pin beside an `exclude-newer` of Update-time, and not of the user."""
        self.mock_get.side_effect = young_pypi_answer
        self.configured_exclude_newer = CONFIGURED_EXCLUDE_NEWER
        cutoff = ("--exclude-newer-package", f"flask={YOUNG_CUTOFF}")
        managed = '[tool.uv]\nexclude-newer = "7 days" # managed by Update-time\n'
        member = "[tool.uv]\npackage = false\n"
        for case, (tables, environment, cutoffs) in {
            "in the project": ({WORKING_DIRECTORY: managed}, {}, cutoff),
            "in the root of its workspace": (
                {
                    WORKING_DIRECTORY.parent: f'{managed}[tool.uv.workspace]\nmembers = ["*"]\n',
                    WORKING_DIRECTORY: member,
                },
                {},
                cutoff,
            ),
            "in the project, of the user": (
                {WORKING_DIRECTORY: managed.replace(" # managed by Update-time", "")},
                {},
                (),
            ),
            "in the project, beside one in the environment": (
                {WORKING_DIRECTORY: managed},
                {"UV_EXCLUDE_NEWER": "2024-06-01"},
                (),
            ),
        }.items():
            with self.subTest(case), patch_environ(environment):
                files = {directory / "pyproject.toml": table for directory, table in tables.items()}
                self.recompile(compiled_from("flask==1.0\n") | files)
                self.assert_recompiled(*cutoffs, "--upgrade-package", "flask")

    @kills.replace(_young_pin_cutoff, "max(", "min(")
    def test_the_newest_of_several_young_exact_pins_of_a_package_sets_its_cutoff(self):
        """Test that uv gets a cutoff that lets it find each of the versions pinned for different environments."""
        uploads = {"flask-1.0.tar.gz": days_ago(3), "flask-1.1.tar.gz": days_ago(1).replace(microsecond=0)}
        files = [{"filename": filename, "upload-time": upload.isoformat()} for filename, upload in uploads.items()]
        self.mock_get.side_effect = None
        self.mock_get.return_value = pypi_index("1.0", "1.1", files=files)
        self.recompile(compiled_from("flask==1.1; python_version > '3.12'\nflask==1.0; python_version <= '3.12'\n"))
        cutoff = f"{uploads['flask-1.1.tar.gz'] + timedelta(seconds=1):%Y-%m-%dT%H:%M:%SZ}"
        cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", f"flask={cutoff}")
        self.assert_recompiled(*cooldowns, "--upgrade-package", "flask")

    @kills.replace(package_cutoffs, "COOLDOWN.get() if days is None else days", "COOLDOWN.get()")
    def test_an_exact_pin_older_than_its_cooldown_gets_the_cooldown_its_marker_sets(self):
        """Test that uv gets the cooldown of a marked pin whose version was published before the cooldown started."""
        self.mock_get.side_effect = young_pypi_answer
        self.recompile(compiled_from("flask==1.0  # update-time: set[cooldown=1]\n"))
        cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", "flask=1 days")
        self.assert_recompiled(*cooldowns, "--upgrade-package", "flask")

    @kills.replace(_young_pin_cutoff, "first_publication_date(version)", "publication_date(version)")
    def test_an_old_exact_pin_with_a_file_uploaded_lately_gets_no_cutoff(self):
        """Test that a wheel added within the cooldown does not make a pin young, since uv finds the older files."""
        uploads = {"flask-1.0.tar.gz": PYPI_OLD_UPLOAD, "flask-1.0-py3-none-any.whl": days_ago(2).isoformat()}
        files = [{"filename": filename, "upload-time": uploaded} for filename, uploaded in uploads.items()]
        self.mock_get.side_effect = None
        self.mock_get.return_value = pypi_index("1.0", files=files)
        self.recompile(compiled_from("flask==1.0\n"))
        self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "flask")

    def test_an_exact_pin_whose_publication_date_cannot_be_read_gets_the_cooldown_its_marker_sets(self):
        """Test that uv gets the cooldown of a marked pin where PyPI does not serve its package."""
        self.mock_get.side_effect = None
        self.mock_get.return_value = error_response(404)
        self.recompile(compiled_from("flask==1.0  # update-time: set[cooldown=30]\n"))
        cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", "flask=30 days")
        self.assert_recompiled(*cooldowns, "--upgrade-package", "flask")

    @kills.delete(RequirementsCompiler._recompiled, "not command.has_option(self.cutoff_option) and ")
    def test_a_young_exact_pin_without_a_marker_gets_no_cutoff_beside_the_users_own(self):
        """Test that uv does not get a cutoff for an unmarked young pin where the header holds the user's cutoff."""
        self.mock_get.side_effect = young_pypi_answer
        compiled = requirements_compiled_by_uv("base.in", options="--exclude-newer 2024-06-01")
        project = '[tool.uv]\nexclude-newer = "7 days" # managed by Update-time\n'
        self.recompile(compiled_from(compiled=compiled) | {WORKING_DIRECTORY / "pyproject.toml": project})
        self.assert_recompiled("--upgrade-package", "flask", command=(*_UV_COMMAND, "--exclude-newer", "2024-06-01"))

    @kills.replace(
        pip_tools.PipCompile,
        "package_cooldown_option: ClassVar[str | None] = None",
        'package_cooldown_option: ClassVar[str | None] = "--exclude-newer-package"',
    )
    def test_pip_compile_gets_no_cooldown_for_a_package_alone(self):
        """Test that pip-compile gets the run's cooldown alone where a requirement's marker sets one of its own."""
        source = "flask>=1  # update-time: set[cooldown=30]\n"
        self.recompile({COMPILED_FILE: requirements_compiled_by_pip_compile("base.in"), SOURCE_FILE: source})
        self.assert_recompiled("--uploaded-prior-to", "P7D", "--upgrade-package", "flask", command=_PIP_COMMAND)

    def test_the_longest_cooldown_among_the_declarations_of_a_package_applies(self):
        """Test that a package both sources declare gets their longest cooldown, the run's for an unmarked one."""
        thirty, sixty = "flask>=1  # update-time: set[cooldown=30]\n", "flask>=1  # update-time: set[cooldown=60]\n"
        three = "flask>=1  # update-time: set[cooldown=3]\n"
        cases = {
            "the longer one annotated last": (thirty, sixty, "flask=60 days"),
            "the longer one annotated first": (sixty, thirty, "flask=60 days"),
            "one in the source annotated first alone": (thirty, "flask>=1\n", "flask=30 days"),
            "one shorter than the run's beside an unmarked one": (three, "flask>=1\n", "flask=7 days"),
        }
        for case, (base, dev, package_cooldown) in cases.items():
            with self.subTest(case):
                self.recompile(
                    {COMPILED_FILE: _compiled_from_dev_and_base(), SOURCE_FILE: base, _DEV: f"werkzeug==3.0\n{dev}"}
                )
                cooldowns = ("--exclude-newer", "7 days", "--exclude-newer-package", package_cooldown)
                upgrades = ("--upgrade-package", "flask", "--upgrade-package", "werkzeug")
                self.assert_recompiled(*cooldowns, *upgrades, command=_UV_DEV_COMMAND)

    def test_a_package_cooldown_the_header_records_is_replaced_by_the_cooldowns_the_markers_set(self):
        """Test that each package cooldown the header records is dropped, and uv gets those the markers set instead."""
        cooldown = ("--exclude-newer", "7 days")
        cases = {
            "a package whose marker sets a cooldown": (
                "--exclude-newer-package flask=60 days",
                "flask>=1  # update-time: set[cooldown=30]\n",
                _UV_HEADER_ARGUMENTS,
                (*cooldown, "--exclude-newer-package", "flask=30 days"),
            ),
            "a package without a marker": (
                "--exclude-newer-package werkzeug=60 days",
                "flask>=1\n",
                _UV_HEADER_ARGUMENTS,
                cooldown,
            ),
            "a package without a marker, beside the user's exclude-newer": (
                "--exclude-newer 2026-10-01 --exclude-newer-package werkzeug=60 days",
                "flask>=1\n",
                (*_UV_HEADER_ARGUMENTS, "--exclude-newer", "2026-10-01"),
                (),
            ),
        }
        for case, (options, source, header, cooldowns) in cases.items():
            with self.subTest(case):
                self.recompile(
                    {COMPILED_FILE: requirements_compiled_by_uv("base.in", options=options), SOURCE_FILE: source}
                )
                self.assert_recompiled(*cooldowns, "--upgrade-package", "flask", command=(*_UV_TOOL, *header))

    @kills.replace(RequirementsCompiler.recompile, "self.tool", '"uv pip compile"', case="pip-compile")
    @kills.replace(
        RequirementsCompiler._recompiled,
        "if not result.succeeded:\n            return False\n",
        "if not result.succeeded:\n            self._write_compiled(result.stdout)\n            return False\n",
        case="uv pip compile to standard output",
    )
    def test_a_failed_recompile_is_reported_naming_the_tool(self):
        """Test that a failed recompile is reported, naming the tool, and changes neither the source nor the file."""

        def fail_the_compile(command: Command, **options: object) -> Mock:
            if _is_the_recompile(command):
                raise CalledProcessError(1, command[0], "", "error: No solution found when resolving dependencies")
            return self.run_tool(command, **options)

        cases = {
            "pip-compile": ("pip-compile", requirements_compiled_by_pip_compile("base.in")),
            "uv pip compile to standard output": (
                "uv pip compile",
                requirements_compiled_by_uv("base.in", output=None),
            ),
        }
        for case, (tool, compiled) in cases.items():
            with self.subTest(case):
                self.mock_run.side_effect = fail_the_compile
                files = self.recompile(compiled_from(compiled=compiled))
                self.assert_error_logged(
                    Logger.tool_failed,
                    location=Location(COMPILED_FILE),
                    task=ToolTask.RECOMPILE,
                    tool=tool,
                )
                self.assertEqual((files[SOURCE_FILE], files[COMPILED_FILE]), ("flask==1.0\n", compiled))
                self.assert_none_logged(Logger.configured_cooldown, "configured cooldown")

    @patch_get(Mock(side_effect=pypi_answer))
    def test_a_version_the_recompile_moves_is_reported_at_the_source(self):
        """Test that a new version uv locks for a requirement the source declares is reported on the source's line."""
        recompiled = requirements_compiled_by_uv("base.in", pin="flask==1.1")
        self.have_uv_compile(f"{recompiled}werkzeug==3.1\n    # via flask\n")
        source = f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask>=1\n"
        self.recompile({COMPILED_FILE: requirements_compiled_by_uv("base.in") + _TRANSITIVE_PIN, SOURCE_FILE: source})
        self.assert_new_versions_logged(
            published_version("1.1", UPLOAD_TIME_WITHOUT_CHANGELOG), Location(SOURCE_FILE, 2), "flask"
        )

    def have_uv_compile(self, contents: str) -> None:
        """Have the stubbed uv write the contents to the compiled file when it compiles."""

        def compile_the_contents(command: Command, **options: object) -> Mock:
            if _is_the_recompile(command):
                COMPILED_FILE.write_text(contents)
            return self.run_tool(command, **options)

        self.mock_run.side_effect = compile_the_contents

    @kills.replace(
        RequirementsCompiler._recompiled,
        "self._report_moved_versions(command.executable, references)",
        'self._report_moved_versions("uv", references)',
        case="pip-compile",
    )
    @kills.replace(
        log_moved_versions,
        "versions_before[name], location)",
        "versions_before[name], locations[name][0])",
        case="declared on two lines",
    )
    @patch_get(return_value=pypi_release())
    def test_a_version_the_recompile_moves_back_is_reported_as_moved_back_at_each_line_declaring_it(self, get: Mock):
        """Test that a version the tool moves back is reported so at each line declaring it, without a changelog."""
        uv_compiled, pip_compiled = requirements_compiled_by_uv, requirements_compiled_by_pip_compile
        cases = {
            "pip-compile": (pip_compiled, _PIP_MANAGED_BY_COMMENT_LINE, "flask>=1\n", "pip-compile", (2,)),
            "declared on two lines": (uv_compiled, _UV_MANAGED_BY_COMMENT_LINE, "flask>=1\nflask<2\n", "uv", (2, 3)),
        }
        for case, (compiled_by, managed_by_comment_line, requirements, tool, lines) in cases.items():
            with self.subTest(case):
                self.have_uv_compile(compiled_by("base.in"))
                compiled = compiled_by("base.in").replace("flask==1.0", "flask==1.1")
                self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: f"{managed_by_comment_line}\n{requirements}"})
                self.assert_moved_back_logged(
                    tool, "flask", "1.1", "1.0", *(Location(SOURCE_FILE, line) for line in lines)
                )
        get.assert_not_called()

    @kills.delete(
        VersionScheme.is_downgrade,
        "old is not None and ",
        raises="TypeError: '<' not supported between instances of 'Version' and 'NoneType'",
    )
    @patch_get(Mock(side_effect=pypi_answer))
    def test_a_version_the_recompile_pins_over_a_version_that_is_not_pep_440_is_reported_as_new(self):
        """Test that a pin is reported as new where the file pinned it to a non-PEP 440 version."""
        self.have_uv_compile(requirements_compiled_by_uv("base.in"))
        compiled = requirements_compiled_by_uv("base.in", pin="flask==2004d")
        self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask>=1\n"})
        self.assert_new_versions_logged(
            published_version("1.0", UPLOAD_TIME_WITHOUT_CHANGELOG), Location(SOURCE_FILE, 2), "flask"
        )

    @kills.replace(moved_versions, "get(package, version)", 'get(package, "")', raises="KeyError: 'flask'")
    @patch_get(return_value=pypi_release())
    def test_a_package_the_recompile_pins_for_the_first_time_is_not_reported(self, get: Mock):
        """Test that a package the compiled file did not pin before the recompile is not reported as a new version."""
        self.have_uv_compile(requirements_compiled_by_uv("base.in"))
        compiled = requirements_compiled_by_uv("base.in", pin="werkzeug==3.0")
        files = self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask>=1\n"})
        self.assertIn("flask==1.0", files[COMPILED_FILE])
        self.assert_no_new_version_logged()
        get.assert_not_called()

    @patch_get(Mock(side_effect=[pypi_release()]))
    def test_a_version_an_exact_pin_in_the_source_moves_is_not_reported_again(self):
        """Test that the compiled file catching up with an exact pin in the source is not reported again."""
        self.have_uv_compile(requirements_compiled_by_uv("base.in", pin="flask==1.1"))
        self.recompile(compiled_from(f"{_UV_MANAGED_BY_COMMENT_LINE}\nflask==1.1\n"))
        self.assert_no_new_version_logged()

    def test_a_package_whose_pinned_version_cannot_be_read_is_not_upgraded(self):
        """Test that a package pinned to a version that is not PEP 440 is held back with a warning."""
        compiled = requirements_compiled_by_uv("base.in", pin="flask==2004d") + _TRANSITIVE_PIN
        self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: "flask>=1\n"})
        self.assert_recompiled("--exclude-newer", "7 days", "--upgrade-package", "werkzeug")
        self.assert_logged_among_others(
            Logger.pinned_version_unreadable,
            location=Location(COMPILED_FILE),
            dependency="flask",
            version="2004d",
        )

    def test_the_managed_by_comment_goes_into_the_first_source_the_command_names(self):
        """Test that the comment goes into the source the header's command names first, not the one annotated first."""
        files = self.recompile(
            {COMPILED_FILE: _compiled_from_dev_and_base(), SOURCE_FILE: "flask==1.0\n", _DEV: "werkzeug==3.0\n"}
        )
        self.assertEqual(
            (files[_DEV], files[SOURCE_FILE]), (f"{_UV_MANAGED_BY_COMMENT_LINE}\nwerkzeug==3.0\n", "flask==1.0\n")
        )

    @kills.replace(
        RequirementsCompiler._recompiled, "for text in texts.values())", "for text in list(texts.values())[:1])"
    )
    @patch_environ({COOLDOWN.name: "14"})
    def test_the_managed_by_comment_counts_in_a_source_other_than_the_first_one_annotated(self):
        """Test that the cooldown replaces the header's `exclude-newer` where a later source carries the comment."""
        dev = f"{_UV_MANAGED_BY_COMMENT_LINE}\nwerkzeug==3.0\n"
        compiled = _compiled_from_dev_and_base("--exclude-newer 7 days")
        self.recompile({COMPILED_FILE: compiled, SOURCE_FILE: "flask==1.0\n", _DEV: dev})
        upgrades = ("--upgrade-package", "flask", "--upgrade-package", "werkzeug")
        self.assert_recompiled("--exclude-newer", "14 days", *upgrades, command=_UV_DEV_COMMAND)


def _is_the_recompile(command: Command) -> bool:
    """Return whether the command is the uv or pip-compile run that recompiles the file, not a settings query."""
    return (command[:3] == _UV_TOOL and "--show-settings" not in command) or command[0] == "pip-compile"


def _compiled_from_dev_and_base(options: str = "") -> str:
    """Return a file uv compiled from `dev.in` and `base.in`, in that order, whose annotations name `base.in` first."""
    compiled = requirements_compiled_by_uv("base.in", options=options)
    dev_first = compiled.replace("uv pip compile base.in", "uv pip compile dev.in base.in")
    return f"{dev_first}werkzeug==3.0\n    # via -r dev.in\n"
