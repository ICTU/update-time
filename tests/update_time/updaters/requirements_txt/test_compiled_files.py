"""Unit tests for the requirements.txt updater recompiling compiled files and updating their sources."""

from mutation_time.mutation import kills

from update_time.domain.redundancy import Cause
from update_time.io.log import FileContent, Logger, ToolFailure, ToolTask, WriteFailureConsequence
from update_time.lock_files.compiled_requirements_txt import Unrecompilable
from update_time.markers.parser import parse_directives
from update_time.package_managers import manager_version
from update_time.package_managers.manager_version import rules_out_the_update
from update_time.package_managers.python import manager_choice
from update_time.package_managers.python.manager_choice import names_no_manager
from update_time.package_managers.python.requirements_compiler import RequirementsCompiler
from update_time.package_managers.python.requirements_txt_files import (
    _is_updated_pin,
    _rules_out_the_recompile,
    requirements_txt_files,
)
from update_time.primitives.location import Location
from update_time.updaters.update_requirements_txt import _update_pyproject_toml_pins

from tests.file_mocks import FULL_DISK
from tests.update_time.io.log_fields import dependencies_not_updated, manager_too_old
from tests.update_time.lock_files.lock_file_contents import (
    COMPILED_FILE,
    SOURCE_FILE,
    WORKING_DIRECTORY,
    compiled_from,
    requirements_compiled_by_pip_compile,
    requirements_compiled_by_uv,
)
from tests.update_time.manifests.manifest_contents import pyproject, uv_path_source
from tests.update_time.package_managers.python.printed_versions import PRINTED_MINIMUM_VERSIONS
from tests.update_time.package_managers.python.uv.uv_settings import UV_BEFORE_ITS_MINIMUM
from tests.update_time.sources.osv_answers import osv
from tests.update_time.updaters.fixtures import DJANGO_ADVISORY, DJANGO_VULNERABILITY

from .requirements_txt_test_cases import (
    COMPILED_FROM_PYPROJECT,
    PUBLISHED,
    PYPROJECT_TOML_SOURCE,
    RequirementsTxtTestCase,
    uv_workspace_root_files,
)


class CompiledFileTest(RequirementsTxtTestCase):
    """Unit tests for updating the sources of a compiled file, a pyproject.toml among them, and recompiling it."""

    def test_a_compiled_file_is_recompiled_once_its_sources_are_updated(self):
        """Test that the recompile reads the source with its pin already bumped."""
        sources_at_the_recompile = []
        self.mock_recompile.side_effect = lambda _compiler: sources_at_the_recompile.append(SOURCE_FILE.read_text())
        self.run_update(compiled_from())
        self.assertEqual(sources_at_the_recompile, ["flask==1.1\n"])

    @kills.replace(
        requirements_txt_files,
        "if (is_compiled_file := _is_compiled(requirements_txt, log)) is None:\n            continue",
        "is_compiled_file = _is_compiled(requirements_txt, log)",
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

    @kills.replace(
        _rules_out_the_recompile, "task=ToolTask.RECOMPILE", "task=ToolTask.UPDATE", case="uv not on the path"
    )
    @kills.replace(manager_version, "(7, 6)", "(7, 5)", case="pip-compile older than its minimum")
    def test_a_compiled_file_whose_tool_cannot_run_is_left_as_it_is_with_its_sources(self):
        """Test that a compiled file whose tool is missing or too old gets the error, and its source is left alone."""
        recompile = {"task": ToolTask.RECOMPILE}
        not_on_path = (
            Logger.tool_failed,
            dependencies_not_updated(COMPILED_FILE, "uv", ToolFailure.NOT_ON_PATH) | recompile,
        )
        too_old = (Logger.manager_too_old, manager_too_old(COMPILED_FILE, "pip-compile", "7.5.3", "7.6"))
        cases = {
            "uv not on the path": (requirements_compiled_by_uv("base.in"), ("uv",), {}, not_on_path),
            "pip-compile older than its minimum": (
                requirements_compiled_by_pip_compile("base.in"),
                (),
                {"pip-compile": "pip-compile, version 7.5.3"},
                too_old,
            ),
        }
        for case, (compiled, missing, printed, error) in cases.items():
            with self.subTest(case):
                self.leave_off_the_path(*missing)
                self.printed_versions = PRINTED_MINIMUM_VERSIONS | printed
                self.assertEqual(self.run_update(compiled_from(compiled=compiled))[SOURCE_FILE], "flask==1.0\n")
                self.mock_get.assert_not_called()
                self.assert_recompiled()
                self.assert_errors_logged(error)

    @kills.delete(_rules_out_the_recompile, ", directory=compiled.compile_directory")
    @kills.replace(rules_out_the_update, "file.parent if directory is None else directory", "file.parent")
    def test_the_tool_is_asked_its_version_in_the_directory_the_file_was_compiled_in(self):
        """Test that the version of the tool that recompiles is asked, and reported, where the tool runs."""
        self.printed_versions = PRINTED_MINIMUM_VERSIONS | {"uv": UV_BEFORE_ITS_MINIMUM}
        compiled = WORKING_DIRECTORY / "docs" / "requirements.txt"
        contents = requirements_compiled_by_uv("docs/requirements.in", output="docs/requirements.txt")
        source = WORKING_DIRECTORY / "docs" / "requirements.in"
        self.run_update({compiled: contents, source: "flask==1.0\n"}, discovered=[compiled])
        fields = manager_too_old(compiled, "uv", "0.9.16", "0.9.17") | {"directory": Location(WORKING_DIRECTORY)}
        self.assert_errors_logged((Logger.manager_too_old, fields))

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
                self.run_update(compiled_from(compiled=contents))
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
                self.run_update(compiled_from(compiled=compiled))
                self.assert_recompiled(COMPILED_FILE)
                self.assert_none_logged(Logger.compiled_file_left_as_it_is, "compiled file left as it is")

    def test_the_source_of_a_compiled_file_is_updated(self):
        """Test that the pin in the source of a file uv compiled to another file is bumped, the file left alone."""
        compiled = requirements_compiled_by_uv("base.in", output="other.txt")
        files = self.run_update(compiled_from(compiled=compiled))
        self.assertEqual(files[SOURCE_FILE], "flask==1.1\n")
        self.assertEqual(files[COMPILED_FILE], compiled)
        self.assert_new_version_logged_among_others("flask", PUBLISHED, Location(SOURCE_FILE, 1))
        self.assert_no_warnings_logged()

    def test_the_exact_pin_in_a_pyproject_toml_source_is_updated(self):
        """Test that an exact pin in a pyproject.toml source moves to the newest release, written into the TOML."""
        files = {COMPILED_FILE: COMPILED_FROM_PYPROJECT, PYPROJECT_TOML_SOURCE: pyproject("flask==1.0")}
        self.assertEqual(self.run_update(files)[PYPROJECT_TOML_SOURCE], pyproject("flask==1.1"))
        self.assert_new_version_logged_among_others("flask", PUBLISHED, Location(PYPROJECT_TOML_SOURCE, 2))
        self.assert_recompiled(COMPILED_FILE)
        self.assert_none_logged(
            Logger.path, "pyproject.toml checked for updates", location=Location(PYPROJECT_TOML_SOURCE)
        )

    @kills.replace(
        _update_pyproject_toml_pins,
        "if (latest := latest_version(declaration, SOURCE, _LOG)) and latest.version",
        "if (latest := latest_version(declaration, SOURCE, _LOG)).version",
        raises="AttributeError: 'NoneType' object has no attribute 'version'",
    )
    def test_an_ignore_update_holds_an_exact_pin_in_a_pyproject_toml_source_back(self):
        """Test that an `ignore[update]` keeps an exact pin in a pyproject.toml source on its version."""
        source = pyproject("flask==1.0", marker="ignore[update]")
        files = {COMPILED_FILE: COMPILED_FROM_PYPROJECT, PYPROJECT_TOML_SOURCE: source}
        self.assertEqual(self.run_update(files)[PYPROJECT_TOML_SOURCE], source)
        self.assert_no_new_version_logged()

    @kills.replace(
        _update_pyproject_toml_pins,
        "current_version=versions.get(pin, pin.current_version)",
        "current_version=pin.current_version",
    )
    def test_an_exact_pin_in_a_pyproject_toml_source_is_checked_for_vulnerabilities(self):
        """Test that an exact pin in a pyproject.toml source is warned about at the version the run leaves it on."""
        compiled = COMPILED_FROM_PYPROJECT.replace("flask==1.0", "django==3.2.0")
        files = {COMPILED_FILE: compiled, PYPROJECT_TOML_SOURCE: pyproject("django==3.2.0")}
        with osv(DJANGO_ADVISORY):
            self.run_update(files, responses=self.pypi("3.2.0", "4.0.0", bump=True))
        self.assert_vulnerable_dependency_logged(
            "django", "4.0.0", DJANGO_VULNERABILITY, Location(PYPROJECT_TOML_SOURCE, 2)
        )

    @kills.append(
        _is_updated_pin,
        "return declaration.pins_a_version and",
        " not declaration.environment_marker and",
        case="an environment marker",
    )
    @kills.delete(_is_updated_pin, " and not declaration.build_requirement", case="a build requirement")
    @kills.delete(_is_updated_pin, " and declaration.names_a_release", case="a dependency PyPI does not serve")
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
                files = {COMPILED_FILE: COMPILED_FROM_PYPROJECT, PYPROJECT_TOML_SOURCE: source}
                self.assertEqual(self.run_update(files)[PYPROJECT_TOML_SOURCE], expected)

    @kills.delete_statement(_update_pyproject_toml_pins, "versions = {}  # The pins keep the versions they held")
    def test_a_pyproject_toml_source_whose_write_fails_keeps_its_text_and_is_reported(self):
        """Test that a source whose pin write fails keeps its text and is checked at it, and the file is recompiled."""
        source = pyproject("django==3.2.0")
        files = {
            COMPILED_FILE: COMPILED_FROM_PYPROJECT.replace("flask==1.0", "django==3.2.0"),
            PYPROJECT_TOML_SOURCE: source,
        }
        with osv(DJANGO_ADVISORY):
            left = self.run_update(files, responses=self.pypi("3.2.0", "4.0.0", bump=True), failing_writes=[FULL_DISK])
        self.assertEqual(left[PYPROJECT_TOML_SOURCE], source)
        self.assert_file_not_written_logged(PYPROJECT_TOML_SOURCE, FULL_DISK, WriteFailureConsequence.REFERENCES)
        location = Location(PYPROJECT_TOML_SOURCE, 2)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, location, among_others=True)
        self.assert_recompiled(COMPILED_FILE)

    @kills.delete(_update_pyproject_toml_pins, " and latest.version != declaration.current_version")
    def test_an_exact_pin_in_a_pyproject_toml_source_on_the_newest_release_is_left_as_it_is(self):
        """Test that an exact pin in a pyproject.toml source on the newest release keeps its version."""
        compiled = COMPILED_FROM_PYPROJECT.replace("flask==1.0", "flask==1.1")
        source = pyproject("flask==1.1")
        self.assertEqual(
            self.run_update({COMPILED_FILE: compiled, PYPROJECT_TOML_SOURCE: source})[PYPROJECT_TOML_SOURCE], source
        )
        self.assert_no_new_version_logged()
        self.assert_recompiled(COMPILED_FILE)

    @kills.replace(
        names_no_manager,
        "_manager_names(*_workspace_root_config(pyproject_toml, read(pyproject_toml)))",
        "_manager_names(pyproject_toml, read(pyproject_toml))",
        case="a workspace member uv locks",
    )
    @kills.replace(names_no_manager, ".managers()", ".name_uv_alone", case="a pyproject.toml Poetry locks")
    @kills.delete(manager_choice, ', PdmLock.file_name: "pdm"', case="a pyproject.toml PDM locks")
    def test_a_compiled_file_whose_pyproject_toml_source_a_manager_locks_is_recompiled_and_its_pins_left_alone(self):
        """Test that a file compiled from a pyproject.toml that uv, Poetry, or PDM locks is recompiled, its pin kept."""
        member = WORKING_DIRECTORY / "packages" / "a"
        cases = {
            "a workspace member uv locks": (member, uv_workspace_root_files("packages/*")),
            "a pyproject.toml Poetry locks": (WORKING_DIRECTORY, {WORKING_DIRECTORY / "poetry.lock": ""}),
            "a pyproject.toml PDM locks": (WORKING_DIRECTORY, {WORKING_DIRECTORY / "pdm.lock": ""}),
        }
        source = pyproject("flask==1.0")
        for case, (directory, lock_files) in cases.items():
            with self.subTest(case):
                compiled_file, pyproject_toml = directory / "requirements.txt", directory / "pyproject.toml"
                files = {compiled_file: COMPILED_FROM_PYPROJECT, pyproject_toml: source, **lock_files}
                self.assertEqual(self.run_update(files, discovered=[compiled_file])[pyproject_toml], source)
                self.assert_no_new_version_logged()
                self.assert_recompiled(compiled_file)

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

    @kills.force_none(RequirementsCompiler.steering_policy, "Cause.COOLDOWN_PER_RUN")
    def test_a_cooldown_is_redundant_on_a_requirement_without_an_exact_pin_where_pip_compile_recompiles_the_file(self):
        """Test that a cooldown on a requirement naming a range is reported in a source pip-compile recompiles from."""
        compiled = requirements_compiled_by_pip_compile("base.in")
        self.run_update({COMPILED_FILE: compiled, SOURCE_FILE: "flask>=0.1  # update-time: set[cooldown=30]\n"})
        self.assert_redundant_directive_logged(
            Cause.COOLDOWN_PER_RUN, "flask", Location(SOURCE_FILE, 1), "set[cooldown=30]", among_others=True
        )
