"""Unit tests for the checks the requirements.txt updater runs at the versions a compiled file pins."""

lazy from pathlib import Path

from mutation_time.mutation import kills

from update_time.domain.marker import Scope
from update_time.domain.redundancy import Cause, NothingToSilence
from update_time.io.log import Logger
from update_time.lock_files.compiled_requirements_txt import CompiledRequirementsTxt, source_declarations
from update_time.package_managers.python.requirements_txt_files import _RequirementsTxtFiles, requirements_txt_files
from update_time.primitives.location import Location
from update_time.updaters.update_requirements_txt import (
    _check_pinned_versions,
    _update_requirements_txts,
)

from tests.update_time.lock_files.lock_file_contents import (
    COMPILED_FILE,
    SOURCE_FILE,
    WORKING_DIRECTORY,
    requirements_compiled_by_uv,
)
from tests.update_time.manifests.manifest_contents import pyproject, uv_path_source
from tests.update_time.sources.osv_answers import osv
from tests.update_time.sources.pypi_answers import pypi_index, yanked_file
from tests.update_time.updaters.fixtures import DJANGO_ADVISORY, DJANGO_VULNERABILITY

from .requirements_txt_test_cases import (
    COMPILED_FROM_PYPROJECT,
    PYPROJECT_TOML_SOURCE,
    RequirementsTxtTestCase,
    uv_workspace_root_files,
)


class CompiledFileCheckTest(RequirementsTxtTestCase):
    """Unit tests for checking a requirement in a source at the version its compiled file pins."""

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
            COMPILED_FILE: requirements_compiled_by_uv("base.in", pin="django==3.2.0"),
            other: requirements_compiled_by_uv("base.in", output=other.name, pin="django==4.0.0"),
            SOURCE_FILE: "django>=3\n",
        }
        with osv(DJANGO_ADVISORY):
            self.run_update(files, discovered=[COMPILED_FILE, other], responses=self.pypi("3.2.0", "4.0.0"))
        location = Location(SOURCE_FILE, 1)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, location, among_others=True)
        self.assert_vulnerable_dependency_logged("django", "4.0.0", DJANGO_VULNERABILITY, location, among_others=True)

    def test_a_transitive_pin_in_a_compiled_file_is_not_checked(self):
        """Test that a pin the compiled file holds for a dependency of a source's requirement is not checked."""
        compiled = f"{requirements_compiled_by_uv('base.in')}django==3.2.0\n    # via flask\n"
        with osv(DJANGO_ADVISORY):
            self.update_a_source("flask==1.0", "flask>=1", self.pypi("1.0"), compiled=compiled)
        self.assert_vulnerable_dependency_logged("flask", "1.0", DJANGO_VULNERABILITY, Location(SOURCE_FILE, 1))

    @kills.delete_statement(_check_pinned_versions, "report_project_checks(pin, _LOG, project)")
    def test_a_pin_from_a_missing_source_is_checked_for_staleness_at_its_line(self):
        """Test that a stale pin the annotations attribute to a missing source is warned about at its line."""
        compiled = requirements_compiled_by_uv("base.in", pin="humanize==4.15.0")
        self.run_update({COMPILED_FILE: compiled}, responses=self.stale_pypi("4.15.0"))
        self.assert_stale_dependency_logged("humanize", "4.15.0", Location(COMPILED_FILE, 3), among_others=True)

    @kills.delete(_check_pinned_versions, ", *pins_from_missing_sources")
    @kills.delete(CompiledRequirementsTxt.pins_from, "sources & ")
    def test_a_pin_from_a_missing_source_is_checked_for_vulnerabilities_at_its_line(self):
        """Test that a missing source's pin is checked at its line in the compiled file, and a transitive pin is not."""
        compiled = requirements_compiled_by_uv("base.in", pin="django==3.2.0")
        compiled += "humanize==4.15.0\n    # via django\n"
        responses = [*self.pypi("3.2.0"), pypi_index("4.15.0")]
        with osv(DJANGO_ADVISORY):
            self.run_update({COMPILED_FILE: compiled}, responses=responses)
        location = Location(COMPILED_FILE, 3)
        self.assert_vulnerable_dependency_logged("django", "3.2.0", DJANGO_VULNERABILITY, location, among_others=True)
        self.assertEqual(len(self.records_of(Logger.vulnerable_dependency)), 1)

    @kills.replace(
        requirements_txt_files, "if compiled.sources and len(sources)", "if compiled.recompile_command and len(sources)"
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
        _RequirementsTxtFiles.pins_by_source, "CompiledRequirementsTxt.read(compiled.path).pins", "compiled.pins"
    )
    def test_a_recompiled_file_is_checked_at_the_version_the_recompile_leaves(self):
        """Test that a requirement in a source is checked at the version the recompiled file pins, not the old one."""
        recompiled = requirements_compiled_by_uv("base.in", pin="django==4.0.0")
        self.mock_recompile.side_effect = lambda _compiler: COMPILED_FILE.write_text(recompiled)
        with osv(DJANGO_ADVISORY):
            self.update_a_source("django==3.2.0", "django>=3", self.pypi("3.2.0", "4.0.0"))
        self.assert_vulnerable_dependency_logged("django", "4.0.0", DJANGO_VULNERABILITY, Location(SOURCE_FILE, 1))

    @kills.replace(
        _update_requirements_txts,
        "_check_pinned_versions(declared,",
        "_check_pinned_versions(files.requirements_by_file(),",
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
        redundant = Logger.redundant_directive
        for directive, (lacking_a_version, scope) in {
            "ignore[yanked]": (Cause.NO_VERSION_TO_CHECK_FOR_A_YANK, Scope.YANKED),
            f"ignore[vulnerable={DJANGO_VULNERABILITY.advisory}]": (
                Cause.NO_VERSION_TO_CHECK_FOR_A_VULNERABILITY,
                Scope.VULNERABLE,
            ),
        }.items():
            requirement = f"humanize>=4  # update-time: {directive}"
            with self.subTest(f"{directive}, pinned"):
                self.update_a_source("humanize==4.15.0", requirement, [pypi_index("4.15.0")])
                self.assert_none_logged(redundant, "redundant directive", reason=lacking_a_version)
                self.assertNotEqual(self.records_of(redundant, reason=NothingToSilence(scope, "4.15.0")), [])
            with self.subTest(f"{directive}, not pinned"):
                self.update_a_source("flask==1.0", requirement, [pypi_index("4.15.0")])
                self.assertNotEqual(self.records_of(redundant, reason=lacking_a_version), [])

    @kills.force_false(source_declarations, "is_pyproject_toml(source)")
    @kills.force_true(_check_pinned_versions, "not is_pyproject_toml(declaring_file)")
    def test_a_requirement_in_a_pyproject_toml_source_is_checked_where_the_compiled_file_pins_its_package(self):
        """Test that a yank directive in an extra is judged at the pinned version, and skipped where none is pinned."""
        compiled = requirements_compiled_by_uv("pyproject.toml", options="--extra dev")
        source = (
            '[project]\nname = "demo"\n[project.optional-dependencies]\n'
            'dev = ["flask>=0.1"]  # update-time: ignore[yanked]\n'
            'test = ["humanize>=4"]  # update-time: ignore[yanked]\n'
        )
        self.run_update({COMPILED_FILE: compiled, PYPROJECT_TOML_SOURCE: source}, responses=self.pypi("1.0"))
        redundant = Logger.redundant_directive
        self.assert_none_logged(redundant, "redundant directive", reason=Cause.NO_VERSION_TO_CHECK_FOR_A_YANK)
        self.assertNotEqual(self.records_of(redundant, reason=NothingToSilence(Scope.YANKED, "1.0")), [])

    def test_a_requirement_a_source_of_its_own_serves_is_not_checked_at_the_version_the_compiled_file_pins(self):
        """Test that a requirement uv resolves through `[tool.uv] sources` is not checked against PyPI and OSV."""
        compiled = COMPILED_FROM_PYPROJECT.replace("flask==1.0", "django==3.2.0")
        source = f"{pyproject('django>=3')}{uv_path_source('django')}"
        with osv(DJANGO_ADVISORY):
            self.run_update({COMPILED_FILE: compiled, PYPROJECT_TOML_SOURCE: source}, responses=self.pypi("3.2.0"))
        self.assert_recompiled(COMPILED_FILE)
        self.assert_none_logged(Logger.vulnerable_dependency, "vulnerable dependency")
        self.mock_get.assert_not_called()

    @kills.replace(
        source_declarations, "declarations_of(PyprojectToml(source))", "PyprojectToml(source).declarations()"
    )
    def test_a_requirement_the_workspace_root_sources_is_not_checked_at_the_version_the_compiled_file_pins(self):
        """Test that a member's requirement that only the root's `[tool.uv] sources` names is not checked."""
        files = uv_workspace_root_files("member")
        files[PYPROJECT_TOML_SOURCE] += uv_path_source("django")
        files[WORKING_DIRECTORY / "member/pyproject.toml"] = pyproject("django>=3")
        files[COMPILED_FILE] = requirements_compiled_by_uv("member/pyproject.toml", pin="django==3.2.0")
        with osv(DJANGO_ADVISORY):
            self.run_update(files, responses=self.pypi("3.2.0"))
        self.assert_recompiled(COMPILED_FILE)
        self.assert_none_logged(Logger.vulnerable_dependency, "vulnerable dependency")
        self.mock_get.assert_not_called()
