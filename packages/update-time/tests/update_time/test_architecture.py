"""Test the architecture of the tool."""

import ast
import contextlib
import inspect
import pathlib
import re
import tempfile
import unittest
from functools import cache
from typing import Final
lazy from collections.abc import Generator

from archunitpython import assert_passes, project_files
from archunitpython.files.assertion import CustomFileCondition, CustomFileViolation, FileInfo

from shared.tools.source_code import module_level_assignments, syntax_nodes, syntax_tree

from . import fixtures

_MANIFEST_PARSERS: Final[tuple[str, ...]] = ("tomllib", "tomlkit", "xml", "yaml")
# The layer that may read a manifest parser; every other layer reads a file through it.
_FORMAT_LAYER: Final[str] = "formats"

# What a file violating the settings rule did, named once so the rule and the test of the rule report it alike.
_READS_A_SETTING: Final[str] = "reads a setting the command line configures a run with"

# The layers, innermost rank first; the layers sharing a rank are siblings.
_RANKS: Final[tuple[tuple[str, ...], ...]] = (
    ("primitives",),
    ("formats", "domain"),
    ("io",),
    ("manifests",),
    ("lock_files",),
    ("sources",),
    ("references",),
    ("package_managers",),
    ("updaters",),
)
_LAYERS: Final[tuple[str, ...]] = tuple(*rank for rank in _RANKS)

# The modules of a package below a layer, by the package's path, innermost rank first. Each builds on the ranks before.
_MODULE_RANKS: Final[frozendict[str, tuple[tuple[str, ...], ...]]] = frozendict(
    {
        "sources/github": (("api",), ("commits",), ("tags",), ("changelog", "project", "refs", "versions")),
        "package_managers": (("manager_settings", "manager_version", "moved_versions"), ("manager_cooldown",)),
        "package_managers/node": (
            ("list_output", "marker_policy", "project_update", "young_pins"),
            ("package_manager",),
            ("bun", "npm", "pnpm", "yarn"),
            ("manager_choice",),
            ("pnpm_workspace",),
        ),
        "package_managers/python": (
            ("marker_policy", "moved_versions", "pin_cutoff"),
            ("lock_update", "requirements_compiler"),
            ("pdm", "pip_tools", "poetry"),
            ("manager_choice",),
            ("requirements_txt_files",),
        ),
        "package_managers/python/uv": (
            ("cooldown", "workspace"),
            ("lock", "requirements_compiler"),
        ),
    }
)

# Matches the path of any module in `domain` but the ones `dependency.py` builds on. Those hold a dependency's name,
# a version as a file spells it, and the values a version carries.
_DOMAIN_MODULES_DEPENDENCY_DOES_NOT_BUILD_ON: Final[re.Pattern[str]] = re.compile(
    r"""
    .*/domain/                                         # the domain folder
    (?!(?:changelog|name|release|version|yank)\.py$)   # the modules dependency.py builds on
    [^/]+\.py$                                         # any other module directly in that folder
    """,
    re.VERBOSE,
)

# The setting whose readers are not followed. Every module logs, so `get_logger` reads the log level for each of
# them, and how a run logs is no decision a module takes about what it resolves.
_LOGGING_SETTING: Final[str] = "LOG_LEVEL"

# A recipe that runs a tool as a script, whether the tool is of this package or of the shared code.
_TOOL_RUN_AS_SCRIPT: Final[re.Pattern[str]] = re.compile(r"python \S*tools/")


class DependenciesTest(unittest.TestCase):
    """Unit test for module dependencies within the tool, the tooling, and the shared tests."""

    def test_no_cyclic_dependencies(self):
        """Test that there are no cyclic dependencies, in the tool, under `tools/`, or among the test modules.

        A cycle among the test modules leaves the suite unable to import, which reports an error per module that
        imports either end rather than naming the two files that close the cycle.
        """
        for folder in ("src/", "tests/", "tools/"):
            assert_passes(project_files(folder).should().have_no_cycles())

    def test_no_script_imports(self):
        """Test that scripts are not imported, by name or through the package holding them."""
        assert_passes(project_files("src/").should_not().depend_on_files().in_path(_modules("updaters/update_*.py")))
        assert_passes(project_files("src/").should_not().depend_on_files().in_path(_package_init("updaters")))

    def test_name_and_version_modules_are_leaves(self):
        """Test that `name.py` and `version.py` depend on nothing else in `domain`, so the rest can build on them."""
        for module in ("name.py", "version.py"):
            with self.subTest(module):
                leaf = project_files("src/").in_path(_modules(f"domain/{module}"))
                assert_passes(leaf.should_not().depend_on_files().in_path(_in_layer("domain")))

    def test_dependency_module_depends_on_its_building_blocks_alone(self):
        """Test that `dependency.py` depends on its building blocks alone, so the rest of `domain` can build on it."""
        rule = project_files("src/").in_path(_modules("domain/dependency.py")).should_not().depend_on_files()
        assert_passes(rule.in_path(_DOMAIN_MODULES_DEPENDENCY_DOES_NOT_BUILD_ON))

    def test_no_manifest_judges_a_directive(self):
        """Test that no manifest imports why a directive is redundant, since a marker policy decides that."""
        manifests = project_files("src/").in_path(_in_layer("manifests"))
        assert_passes(manifests.should_not().depend_on_files().in_path(_modules("domain/redundancy.py")))
        assert_passes(manifests.should_not().depend_on_files().in_path(_package_init("domain")))

    def test_the_lock_flow_uv_poetry_and_pdm_share_depends_on_no_module_of_uv(self):
        """Test that the lock flow, the policies for the markers it reports, Poetry, and PDM import nothing from uv."""
        for module in ("python/lock_update", "python/marker_policy", "python/poetry", "python/pdm"):
            with self.subTest(module):
                files = project_files("src/").in_path(_modules(f"package_managers/{module}.py"))
                assert_passes(files.should_not().depend_on_files().in_path(_modules("package_managers/python/uv/*")))

    def test_no_package_manager_module_imports_an_ecosystem_it_does_not_belong_to(self):
        """Test that a shared package-manager module does not import an ecosystem, nor an ecosystem another one."""
        root = pathlib.Path("src/update_time/package_managers")
        ecosystems = sorted(path.name for path in root.iterdir() if (path / "__init__.py").exists())
        shared = {module.stem: _modules(f"package_managers/{module.name}") for module in root.glob("*.py")}
        importers = shared | {ecosystem: _modules(f"package_managers/{ecosystem}/*") for ecosystem in ecosystems}
        for importer, path in importers.items():
            for ecosystem in ecosystems:
                if ecosystem != importer:
                    with self.subTest(importer=importer, ecosystem=ecosystem):
                        rule = project_files("src/").in_path(path).should_not().depend_on_files()
                        assert_passes(rule.in_path(_modules(f"package_managers/{ecosystem}/*")))

    def test_the_tool_imports_nothing_from_the_mutation_checks_or_the_shared_code(self):
        """Test that the tool imports nothing from the mutation checks or the shared code, which its wheel lacks."""
        for module in ("mutation_time", "shared"):
            with self.subTest(module):
                tool = project_files("src/").should_not().depend_on_external_modules()
                assert_passes(tool.matching(_module_pattern(module)))


def _modules(glob: str) -> str:
    """Return the path pattern of the tool's modules the glob matches, or fail where it matches none."""
    if not any(path.suffix == ".py" for path in pathlib.Path("src/update_time").glob(glob)):
        message = f"no module matches {glob}"
        raise ValueError(message)
    return f"*/update_time/{glob}"


def _package_init(package: str) -> str:
    """Return a path pattern matching the package's `__init__.py`.

    `from update_time.io import fetch` records a dependency on `io/__init__.py` rather than on `io/fetch.py`, so a
    rule naming the module alone never sees the import written that way. Forbidding the package as well closes that
    route, and leaves `from update_time.io.fetch import get` untouched, which records `io/fetch.py` as expected.
    The package is spelled as a path, `tests/update_time` rather than `tests.update_time`.
    """
    return f"*/{package}/__init__.py"


def _in_layer(layer: str) -> str:
    """Return the pattern of the layer's modules, also those in a nested package, which `in_folder` leaves out."""
    return _modules(f"{layer}/*")


def _module_pattern(module: str) -> re.Pattern[str]:
    """Return a pattern matching the module and its submodules.

    `matching()` reads a plain string as a glob, anchored to the whole module name recorded for an import, so `yaml`
    alone matches `import yaml` but not `from yaml.parser import Parser`. The glob `yaml*` would match the submodule,
    but also an unrelated distribution such as `yamllint`.
    """
    return re.compile(rf"{re.escape(module)}($|\.)")


class FixturesTest(unittest.TestCase):
    """Test the split between the shared values and the other test support modules.

    `fixtures.py` holds values the tests reuse. The other support modules hold behaviour, such as base test cases,
    builders, and patches, so a test looking for something reusable knows where to read.
    """

    def test_fixtures_do_not_depend_on_the_other_support_modules(self):
        """Test that the shared fixtures.py does not import a module of the tests, so the dependencies run towards it.

        A package's own fixtures module is not a leaf, and builds its values with the support modules beside it. The
        imports are read off the syntax tree, since archunit resolves `update_time.domain` to the
        `tests/update_time/domain` package of the same name.
        """
        nodes = syntax_nodes(pathlib.Path(fixtures.__file__).read_text())
        modules = [node.module or "" for node in nodes if isinstance(node, ast.ImportFrom)]
        modules += [alias.name for node in nodes if isinstance(node, ast.Import) for alias in node.names]
        self.assertIn("update_time.domain.project", modules)  # The imports were read
        self.assertEqual([module for module in modules if module.split(".")[0] == "tests"], [])

    def test_fixtures_define_no_behaviour(self):
        """Test that fixtures.py does not define a function or a class, so behaviour goes to the support modules."""
        defined_here = [
            name
            for name, value in inspect.getmembers(fixtures)
            if (inspect.isfunction(value) or inspect.isclass(value))
            and value.__module__ == fixtures.__name__
            and name != "__annotate__"  # The function Python generates to evaluate the module's annotations
        ]
        self.assertEqual(defined_here, [])


class LayeringTest(unittest.TestCase):
    """Test the layered architecture, which `_RANKS` declares innermost to outermost.

    `manifests` rank before `sources` because a registry serves such a file too: Maven Central serves the pom an
    artefact was published with. `lock_files` rank after `manifests` because a compiled requirements file is written in
    the format of the manifest it was compiled from. `formats` and `domain` share a rank, since a file format does not
    know the domain, and the domain does not read a file. `references` rank before `package_managers` because a package
    manager updates references too, so it reports on their markers.
    """

    def test_no_layer_uses_an_outer_layer(self):
        """Test that no layer depends on a sibling of it or on a layer further out."""
        for layer in _LAYERS:
            for outer_layer in _outer_names(layer, _RANKS):
                with self.subTest(layer=layer, outer_layer=outer_layer):
                    files = project_files("src/").in_path(_in_layer(layer))
                    assert_passes(files.should_not().depend_on_files().in_path(_in_layer(outer_layer)))

    def test_no_module_of_a_ranked_package_uses_a_module_further_out(self):
        """Test that no module of a ranked package depends on a sibling of it or on a module further out."""
        for package, ranks in _MODULE_RANKS.items():
            for module in _names(ranks):
                for outer_module in _outer_names(module, ranks):
                    with self.subTest(package=package, module=module, outer_module=outer_module):
                        files = project_files("src/").in_path(_modules(f"{package}/{module}.py"))
                        outer = _modules(f"{package}/{outer_module}.py")
                        assert_passes(files.should_not().depend_on_files().in_path(outer))

    def test_no_module_imports_a_ranked_package_through_its_init(self):
        """Test that no module imports a ranked package's module through the package, which the ranks cannot see."""
        for package in _MODULE_RANKS:
            with self.subTest(package=package):
                assert_passes(project_files("src/").should_not().depend_on_files().in_path(_package_init(package)))

    def test_the_ranks_of_a_package_name_every_module_of_the_package(self):
        """Test that every module of a ranked package is ranked, so a module added later is checked as well."""
        for package, ranks in _MODULE_RANKS.items():
            with self.subTest(package=package):
                modules = [path.stem for path in pathlib.Path(f"src/update_time/{package}").glob("*.py")]
                self.assertEqual(sorted(name for name in modules if not name.startswith("__")), sorted(_names(ranks)))

    def test_no_package_holds_a_single_module(self):
        """Test that every package holds more than one module or package, so a folder is there to group modules."""
        packages = [init.parent for init in pathlib.Path("src").rglob("__init__.py")]
        self.assertNotEqual(packages, [])  # An empty list would pass the check below without checking anything.
        contents = {package: [*package.glob("[!_]*.py"), *package.glob("*/__init__.py")] for package in packages}
        self.assertEqual([str(package) for package, held in contents.items() if len(held) <= 1], [])

    def test_a_glob_that_matches_no_module_is_rejected(self):
        """Test that a rule cannot name a module that does not exist, since such a rule passes without checking."""
        self.assertEqual(_modules("domain/version.py"), "*/update_time/domain/version.py")
        for glob in ("domain/no_such_module.py", "domain"):  # The second matches a folder
            with self.subTest(glob), self.assertRaisesRegex(ValueError, f"no module matches {glob}"):
                _modules(glob)

    def test_every_rule_selects_modules_through_a_helper(self):
        """Test that no rule spells out a path, or calls `with_name` or `in_folder`, so `_modules` checks its modules.

        `with_name` also matches a name that ends in the given one, and `in_folder` leaves out a nested package.
        """
        calls = [
            (node.func.attr, node)
            for node in ast.walk(syntax_tree(pathlib.Path(__file__).read_text()))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        ]
        in_path = [call for method, call in calls if method == "in_path"]
        self.assertNotEqual(in_path, [])  # An empty list would pass the check below without checking anything.
        unchecked = [call for method, call in calls if method in {"with_name", "in_folder"}]
        unchecked += [call for call in in_path if isinstance(call.args[0], ast.Constant | ast.JoinedStr)]
        self.assertEqual([ast.unparse(call) for call in unchecked], [])

    def test_the_layers_are_the_folders(self):
        """Test that every layer named here is a folder, and every folder under the package is a layer.

        A layer whose folder was renamed would leave its rules selecting nothing, and a folder added without a layer
        to match would go unmentioned by any rule at all.
        """
        folders = [path.name for path in pathlib.Path("src/update_time").iterdir() if path.is_dir()]
        self.assertEqual(sorted(name for name in folders if not name.startswith("__")), sorted(_LAYERS))

    def test_network_access_goes_through_io(self):
        """Test that no layer but io imports `requests`, so all HTTP goes through `io.fetch`."""
        self.assert_only_io_imports("requests")

    def assert_only_io_imports(self, module: str) -> None:
        """Assert that no layer but io imports the module."""
        for layer in (name for name in _LAYERS if name != "io"):
            with self.subTest(layer=layer):
                rule = project_files("src/").in_path(_in_layer(layer)).should_not().depend_on_external_modules()
                assert_passes(rule.matching(_module_pattern(module)))

    def test_json_bodies_are_read_through_io(self):
        """Test that `io/fetch.py` alone reads a response's body as JSON, so a body that is not JSON is warned about."""
        readers = [str(path) for path in _source_modules() if _calls_json(path.read_text())]
        self.assertEqual(readers, ["src/update_time/io/fetch.py"])

    def test_files_are_read_and_written_through_io(self):
        """Test that `io/file.py` alone reads and writes files, so it alone decides how line endings fare."""
        modules = [str(path) for path in _source_modules() if _reads_or_writes_a_file(path.read_text())]
        self.assertEqual(modules, ["src/update_time/io/file.py"])

    def test_process_access_goes_through_io(self):
        """Test that no layer but io imports `subprocess`, so every process runs through `io.process`."""
        self.assert_only_io_imports("subprocess")

    def test_registry_access_goes_through_sources(self):
        """Test that updaters reach registries through the sources layer, never fetching from them directly."""
        updaters = project_files("src/").in_path(_in_layer("updaters"))
        assert_passes(updaters.should_not().depend_on_files().in_path(_modules("io/fetch.py")))
        assert_passes(updaters.should_not().depend_on_files().in_path(_package_init("io")))

    def test_manifests_use_no_io_but_reading_a_file(self):
        """Test that the manifests use `io/file.py` alone of io, so a manifest does not log, fetch, or run a process."""
        self.assert_uses_one_module("manifests", "io", "file.py")

    def assert_uses_one_module(self, layer: str, inner_layer: str, allowed: str) -> None:
        """Assert that the allowed module is the one module of the inner layer that the layer uses."""
        files = project_files("src/").in_path(_in_layer(layer))
        modules = sorted(path.name for path in pathlib.Path(f"src/update_time/{inner_layer}").glob("*.py"))
        modules.remove(allowed)
        self.assertNotEqual(modules, [])  # An empty list would pass the check below without checking anything.
        for module in modules:
            with self.subTest(module=module):
                assert_passes(files.should_not().depend_on_files().in_path(_modules(f"{inner_layer}/{module}")))

    def test_lock_files_use_no_io_but_reading_a_file(self):
        """Test that the lock files use `io/file.py` alone of io, so reading a lock does not log, fetch, or run."""
        self.assert_uses_one_module("lock_files", "io", "file.py")

    def test_package_managers_use_the_marker_report_alone_of_the_references(self):
        """Test that the package managers use `references/marker_report.py` alone of references."""
        self.assert_uses_one_module("package_managers", "references", "marker_report.py")

    def test_updaters_leave_the_lock_files_to_the_package_managers(self):
        """Test that no updater reads a lock file itself, since a package manager is what locks or compiles one."""
        updaters = project_files("src/").in_path(_in_layer("updaters"))
        assert_passes(updaters.should_not().depend_on_files().in_path(_in_layer("lock_files")))

    def test_sources_use_the_pom_alone_of_the_manifests(self):
        """Test that the sources use `manifests/pom_xml.py` alone of manifests, since Maven Central serves poms."""
        self.assert_uses_one_module("sources", "manifests", "pom_xml.py")

    def test_manifest_parsing_goes_through_the_format_layers(self):
        """Test that the manifest parsers are confined to the formats layer, so every other layer reads through it."""
        for layer in (name for name in _LAYERS if name != _FORMAT_LAYER):
            for module in _MANIFEST_PARSERS:
                with self.subTest(layer=layer, module=module):
                    rule = project_files("src/").in_path(_in_layer(layer)).should_not().depend_on_external_modules()
                    assert_passes(rule.matching(_module_pattern(module)))
        # The loop above already covers `updaters` for the manifest parsers; an updater parses no `json` either.
        with self.subTest(layer="updaters", module="json"):
            rule = project_files("src/").in_path(_in_layer("updaters")).should_not().depend_on_external_modules()
            assert_passes(rule.matching(_module_pattern("json")))


def _outer_names(name: str, ranks: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
    """Return the names the given one may not use: its siblings in the ranks, and everything further out."""
    rank = next(index for index, names in enumerate(ranks) if name in names)
    return tuple(sibling for sibling in ranks[rank] if sibling != name) + tuple(*names for names in ranks[rank + 1 :])


def _names(ranks: tuple[tuple[str, ...], ...]) -> tuple[str, ...]:
    """Return the names the ranks hold, innermost first."""
    return tuple(*rank for rank in ranks)


@cache
def _source_modules() -> list[pathlib.Path]:
    """Return the tool's Python modules, in a fixed order."""
    return sorted(pathlib.Path("src/update_time").rglob("*.py"))


def _calls_json(source: str) -> bool:
    """Return whether the source calls a `json()` method, as reading a response's body as JSON does."""
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "json"
        for node in syntax_nodes(source)
    )


def _reads_or_writes_a_file(source: str) -> bool:
    """Return whether the source calls a method that reads or writes a file, such as `Path.read_text`."""
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"read_text", "write_text", "read_bytes", "write_bytes"}
        for node in syntax_nodes(source)
    )


class ConfigurationReadingTest(unittest.TestCase):
    """Test that a module which decides nothing about a run's configuration is told it rather than reading it."""

    def test_sources_read_no_configuration_global(self):
        """Test that no source reads a setting, whether by naming it or by calling a function that reads it."""
        settings = self.settings()
        readers = _setting_readers(_source_modules(), settings - {_LOGGING_SETTING})
        sources = project_files("src/").in_path(_in_layer("sources"))
        assert_passes(sources.should_not().adhere_to(_reads_one_of(settings | readers), _READS_A_SETTING))

    def settings(self) -> set[str]:
        """Return the settings a run is configured with, asserting the scan found them.

        Without the assertion a scan that found nothing would pass every rule below without checking anything. The
        settings are discovered from `src` alone, since the tests declare `EnvVar`s of their own to exercise the
        class, and those are not settings a run is configured with.
        """
        settings = _setting_globals(_source_modules())
        self.assertIn("COOLDOWN", settings)
        return settings

    def test_the_marker_and_its_parser_read_no_configuration_global(self):
        """Test that the marker and its parser read no setting, so a marker means the same in every run.

        `marker_parser.py` imports `RISK_LEVELS` from the module that also defines `VULNERABILITY_LEVEL`, which puts a
        setting one import away.
        """
        settings = self.settings()
        for module in ("marker.py", "marker_parser.py"):
            with self.subTest(module=module):
                marker_module = project_files("src/").in_path(_modules(f"domain/{module}"))
                assert_passes(marker_module.should_not().adhere_to(_reads_one_of(settings), _READS_A_SETTING))

    def test_a_module_reading_a_setting_is_reported(self):
        """Test that a module is reported whether it imports the setting, reads it off its module, or calls a reader.

        Without this the rule above would pass just as well when the condition found nothing whatever a source does.
        A class member of the setting's name is not a read, so the file carrying one is left unreported. A setting
        `flag` builds counts as one too, and so does a function that reads a setting on its caller's behalf. The
        logging setting is the exception.
        """
        files = {
            "settings.py": (
                "SETTING = EnvVar('X')\nFLAG = flag('Y')\nLOG_LEVEL = EnvVar('Z')\n\n"
                "def read_setting():\n    return SETTING.get()\n\n"
                "def get_logger():\n    return LOG_LEVEL.get()\n"
            ),
            "importer.py": "from settings import SETTING\n",
            "flag_importer.py": "from settings import FLAG\n",
            "attribute.py": "import settings\n\nsettings.SETTING.get()\n",
            "reader.py": "from settings import read_setting\n",
            "logging_importer.py": "from settings import get_logger\n",
            "namesake.py": "class Scope:\n    SETTING = 'setting'\n\nScope.SETTING\n",
        }
        with _project(files) as directory:
            paths = sorted(pathlib.Path(directory).rglob("*.py"))
            settings = _setting_globals(paths)
            condition = _reads_one_of(settings | _setting_readers(paths, settings - {_LOGGING_SETTING}))
            rule = project_files(directory).should_not().adhere_to(condition, _READS_A_SETTING)
            violations = [violation for violation in rule.check() if isinstance(violation, CustomFileViolation)]
            reported = sorted(pathlib.Path(violation.file_info.path).name for violation in violations)
        self.assertEqual(reported, ["attribute.py", "flag_importer.py", "importer.py", "reader.py"])


def _setting_readers(files: list[pathlib.Path], settings: set[str]) -> set[str]:
    """Return the functions that read one of the settings, since calling one reads it as surely as naming it does."""
    readers: set[str] = set()
    for path in files:
        for node in syntax_nodes(path.read_text()):
            if isinstance(node, ast.FunctionDef) and any(_reads_setting(inner, settings) for inner in ast.walk(node)):
                readers.add(node.name)
    return readers


def _reads_setting(node: ast.AST, settings: set[str]) -> bool:
    """Return whether the node reads a setting's value, which is the `get` of one called on it."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "get"
        and isinstance(node.value, ast.Name)
        and node.value.id in settings
    )


def _reads_one_of(names: set[str]) -> CustomFileCondition:
    """Return a rule condition holding for a file that reads one of the names, by import or off its module.

    A condition rather than a rule of its own because archunitpython records a dependency on the module a name
    comes from, not on the name, and a source may use `cooldown.within_cooldown` while reading no setting. An
    attribute counts only when read off an imported module, so a class of the file's own carrying a member of that
    name — `Scope.COOLDOWN` beside the `COOLDOWN` setting — is no violation.
    """

    def reads_one_of(file_info: FileInfo) -> bool:
        modules = _imported_modules(file_info.content)
        return any(
            (isinstance(node, ast.ImportFrom) and any(alias.name in names for alias in node.names))
            or (
                isinstance(node, ast.Attribute)
                and node.attr in names
                and isinstance(node.value, ast.Name)
                and node.value.id in modules
            )
            for node in syntax_nodes(file_info.content)
        )

    return reads_one_of


def _imported_modules(source: str) -> set[str]:
    """Return the names the source's imports bind to a module, so an attribute read off one can be told apart."""
    modules: set[str] = set()
    for node in syntax_nodes(source):
        if isinstance(node, ast.Import):
            modules.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.update(alias.asname or alias.name for alias in node.names)
    return modules


def _setting_globals(files: list[pathlib.Path]) -> set[str]:
    """Return the names assigned a setting: what the command line configures a run with."""
    names: set[str] = set()
    # The calls that build a setting, `flag` being the one that wraps an `EnvVar` for an on-or-off command-line option.
    setting_calls = ("EnvVar", "flag")
    for path in files:
        for targets, value in module_level_assignments(syntax_tree(path.read_text())):
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in setting_calls:
                names.update(target.id for target in targets if isinstance(target, ast.Name))
    return names


@contextlib.contextmanager
def _project(files: dict[str, str]) -> Generator[str]:
    """Yield the path of a directory holding the given files, so a rule has a project to scan."""
    with tempfile.TemporaryDirectory() as directory:
        for name, source in files.items():
            path = pathlib.Path(directory) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source)
        yield directory


class ToolInvocationTest(unittest.TestCase):
    """Test that the tools are run as modules rather than as scripts."""

    def test_tools_are_run_as_modules(self):
        """Test that no recipe in the justfile or `shared/*.just` runs a tool as a script."""
        shared_justfiles = list(pathlib.Path("../../shared").glob("*.just"))
        self.assertTrue(shared_justfiles)
        justfiles = [pathlib.Path("justfile"), *shared_justfiles]
        lines = [line for justfile in justfiles for line in justfile.read_text().splitlines()]
        self.assertEqual([line.strip() for line in lines if _TOOL_RUN_AS_SCRIPT.search(line)], [])


class SubmoduleImportTest(unittest.TestCase):
    """Test that the rules naming an external module see the submodule form this project imports them in."""

    def test_network_access_rule_reports_a_submodule_import(self):
        """Test that the rule confining network access to io reports a `requests` submodule import."""
        self.assert_reports_submodule_import("requests")

    def assert_reports_submodule_import(self, module: str) -> None:
        """Assert that the module's pattern reports a file that imports a submodule of the module."""
        with _project({"importer.py": f"from {module}.sub import thing\n"}) as directory:
            rule = project_files(directory).should_not().depend_on_external_modules()
            self.assertEqual(len(rule.matching(_module_pattern(module)).check()), 1)

    def test_manifest_parsing_rule_reports_a_submodule_import(self):
        """Test that the rule confining manifest parsing to manifests reports a parser's submodule import."""
        for module in ("json", *_MANIFEST_PARSERS):
            with self.subTest(module=module):
                self.assert_reports_submodule_import(module)


class PackageImportTest(unittest.TestCase):
    """Test that the pattern forbidding a package matches the `__init__.py` a package-form import records.

    The rules that name a module lean on this pattern to cover the import written as `from update_time.io import
    fetch`.
    """

    def test_pattern_reports_a_package_import(self):
        """Test that the pattern reports the import written through the package, and not the one naming the module."""
        files = {
            "pkg/__init__.py": "",
            "pkg/target.py": "thing = 1\n",
            "package_form.py": "from pkg import target\n\ntarget\n",
            "module_form.py": "from pkg.target import thing\n\nthing\n",
        }
        with _project(files) as directory:
            rule = project_files(directory).should_not().depend_on_files().in_path(_package_init("pkg"))
            self.assertEqual(len(rule.check()), 1)


class PackageImportBlindSpotTest(unittest.TestCase):
    """Test that a rule naming a module still misses the import written through the package.

    This pins what archunitpython records rather than anything this project decides, so that an upgrade changing it
    is noticed. Were a later version to record `pkg/target.py` for `from pkg import target`, this test would fail,
    and the companion assertions naming the package in the rules above could be dropped.
    """

    def test_a_package_import_is_not_recorded_against_the_module(self):
        """Test that naming the module reports nothing, while naming the package reports the very same import.

        The alias is a case of its own, since a module renamed on import is how several of this project's own
        package imports are written.
        """
        target = "*/pkg/target.py"
        for importer in ("from pkg import target\n\ntarget\n", "from pkg import target as alias\n\nalias\n"):
            with self.subTest(importer=importer.splitlines()[0]):
                files = {"pkg/__init__.py": "", "pkg/target.py": "thing = 1\n", "importer.py": importer}
                with _project(files) as directory:
                    by_module = project_files(directory).should_not().depend_on_files().in_path(target)
                    by_package = project_files(directory).should_not().depend_on_files().in_path(_package_init("pkg"))
                    self.assertEqual(by_module.check(), [])
                    self.assertEqual(len(by_package.check()), 1)
