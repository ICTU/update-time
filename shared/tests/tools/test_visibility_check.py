"""Unit tests for the check of the visibility of the names that modules define."""

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
lazy from collections.abc import Callable

from mutation_time.mutation import kills
from tools.source_code import module_level_assignments
from tools.visibility_check import (
    _base_names,
    _defined_name,
    _discovered_classes,
    _entry_points,
    _imported_module_files,
    _may_import_a_private,
    _module_local_names,
    _private_classes_named_like_public_ones,
    _privates_imported_elsewhere,
    main,
)

from tests.file_mocks import FakeFiles


class MainTest(unittest.TestCase):
    """Unit tests for checking the folders the command line names."""

    @kills.delete(
        main,
        '"private to another module": _privates_imported_elsewhere(files),',
        case="a private name imported elsewhere",
    )
    @kills.delete(
        main,
        '"a public class has this name without the underscore": _private_classes_named_like_public_ones(files),',
        case="a private class named like a public one",
    )
    @kills.delete(main, " if name not in local", case="a name used in its module alone")
    @kills.delete(main, ' if path.parts[0] != "tests"', case="a name used only in the tests")
    def test_each_kind_of_name_is_reported(self):
        """Test that a run reports a name of each kind, with where it is and what is wrong with it."""
        image = {"src/image.py": "class Image: ...\n", "src/user.py": "from image import Image\n\nImage\n"}
        for case, (files, report) in {
            "a private name imported elsewhere": (
                {"src/mod.py": "_NAME = 1\n", "src/user.py": "from mod import _NAME\n"},
                "src/user.py:_NAME: private to another module\n",
            ),
            "a private class named like a public one": (
                {**image, "src/mod.py": "class _Image: ...\n"},
                "src/mod.py:_Image: a public class has this name without the underscore\n",
            ),
            "a name used in its module alone": (
                {"src/mod.py": "def name(): ...\n"},
                "src/mod.py:name: public, but no other module uses it\n",
            ),
            "a name used only in the tests": (
                {"src/mod.py": "def name(): ...\n", "tests/test_mod.py": "from mod import name\n"},
                "src/mod.py:name: public, but only the tests use it\n",
            ),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.run_main(files), (1, report))

    @staticmethod
    def run_main(files: dict[str, str]) -> tuple[int, str]:
        """Return the exit code and the output of checking each folder of a project of the files."""
        folders = sorted({Path(name).parts[0] for name in files})
        stdout = io.StringIO()
        with (
            FakeFiles({Path(name): source for name, source in files.items()}).patched(),
            patch.object(sys, "argv", ["visibility_check.py", *folders]),
            redirect_stdout(stdout),
        ):
            return main(), stdout.getvalue()

    @kills.replace(main, "1 if any(reports.values()) else 0", "1")
    def test_names_whose_spelling_matches_their_callers_pass(self):
        """Test that a run reports nothing about a public name another module uses and a private one none uses."""
        files = {"src/mod.py": "NAME = 1\n_LOCAL = 2\n", "src/user.py": "from mod import NAME\n"}
        self.assertEqual(self.run_main(files), (0, ""))

    @kills.force_false(main, "not any(path.is_relative_to(folder) for path in files)")
    def test_a_folder_without_python_files_is_reported(self):
        """Test that a run reports a folder that does not hold Python files, such as a mistyped one."""
        self.assertEqual(
            self.run_main({"docs/usage.md": "", "src/mod.py": ""}), (1, "docs: does not hold Python files\n")
        )


class VisibilityTest(unittest.TestCase):
    """Unit tests for the names each check reports in a project of a few files."""

    @kills.append(_privates_imported_elsewhere, "or not node.module", " or node.level")
    @kills.delete(_may_import_a_private, ', "tools"')
    @kills.replace(_may_import_a_private, "endswith(module_files)", "endswith(module_files[0])")
    def test_a_private_name_imported_by_another_module_is_reported(self):
        """Test that a private name another module imports is reported, unless a test reaches into the code it tests."""
        files = {
            "src/pkg/mod.py": "_PRIVATE = 1\n",
            "tests/test_other.py": "from pkg.mod import _PRIVATE\n",  # a test reaching into the code it covers
            "tools/report.py": "_REPORT = 5\n",
            "tests/test_tools.py": "from tools.report import _REPORT\n",  # likewise, into a tool
            "tests/harness.py": "_HARNESS = 2\n",
            "tests/test_harness.py": "from tests.harness import _HARNESS\n",  # a test of that very module
            "tests/outsider.py": "from unittest.mock import _Call\n",  # a private of another project
            "tests/helpers.py": "_HELPER = 3\n",
            "tests/test_architecture.py": "from tests.helpers import _HELPER\n",  # neither of those
            "tests/kit/__init__.py": "_KIT = 6\n",
            "tests/kit_user.py": "from tests.kit import _KIT\n",  # neither of those, imported from a package
            "tests/support/helper.py": "_SUPPORT = 4\n",
            "tests/support/user.py": "from .helper import _SUPPORT\n",  # neither of those, imported relatively
        }
        self.assertEqual(self.reported(_privates_imported_elsewhere, files), ["_KIT", "_SUPPORT", "_HELPER"])

    @staticmethod
    def reported(check: Callable[[list[Path]], list[str]], files: dict[str, str]) -> list[str]:
        """Return the names the check reports for a project of the given files, without their paths."""
        fake_files = FakeFiles({Path(name): source for name, source in files.items()})
        with fake_files.patched():
            reported = check(sorted(fake_files))
        return [entry.rsplit(":", maxsplit=1)[-1] for entry in reported]

    def test_a_private_class_named_like_a_public_class_is_reported(self):
        """Test that a private class is reported where a public class elsewhere has its name without the underscore."""
        files = {
            "pkg/domain.py": "class ResolvedReference: ...\n",
            "pkg/updater.py": "class _ResolvedReference: ...\nclass _SubstitutedLine: ...\n",
        }
        self.assertEqual(self.reported(_private_classes_named_like_public_ones, files), ["_ResolvedReference"])

    def test_a_constant_imported_from_another_root_is_not_reported(self):
        """Test that an import is matched to the module assigning it although the two sit under different roots."""
        files = {
            "one/pkg/mod.py": "SHARED = 1\nLOCAL = 2\n\nLOCAL\n",
            "two/importer.py": "from pkg.mod import SHARED\n\nSHARED\n",
        }
        self.assertEqual(self.reported(_module_local_names, files), ["LOCAL"])

    @kills.delete(
        _imported_module_files, "(importer.parents[level - 1] / path).as_posix() if level else ", case="sibling"
    )
    @kills.replace(_imported_module_files, "level - 1", "0", case="subpackage")
    def test_a_constant_imported_by_a_relative_import_is_not_reported(self):
        """Test that a relative import is matched to the module it names, rather than to another module of its name."""
        for case, importer in {
            "sibling": {"pkg/importer.py": "from .mod import SHARED\n\nSHARED\n"},
            "subpackage": {"pkg/sub/importer.py": "from ..mod import SHARED\n\nSHARED\n"},
        }.items():
            with self.subTest(case=case):
                files = {"pkg/mod.py": "SHARED = 1\n", "other/mod.py": "SHARED = 2\n", **importer}
                self.assertEqual(self.reported(_module_local_names, files), ["SHARED"])

    @kills.replace(_module_local_names, "endswith(module_files)", "endswith(module_files[0])")
    def test_a_name_imported_from_a_package_is_not_reported(self):
        """Test that a name that the `__init__.py` of a package defines is not reported where a module imports it."""
        files = {"pkg/__init__.py": "def reached(): ...\ndef local(): ...\n", "user.py": "from pkg import reached\n"}
        self.assertEqual(self.reported(_module_local_names, files), ["local"])

    def test_a_constant_named_in_a_string_is_not_reported(self):
        """Test that a constant another module names in a string is not reported, since it is reached that way."""
        self.assert_only_the_unreached_constant_is_reported('import pkg.mod\n\ngetattr(pkg.mod, "REACHED")\n')

    def assert_only_the_unreached_constant_is_reported(self, reader: str) -> None:
        """Assert that of the two constants a module assigns, only the one the reader leaves alone is reported."""
        files = {"pkg/mod.py": "REACHED = 1\nUNREACHED = 2\n\nUNREACHED\n", "reader.py": reader}
        self.assertEqual(self.reported(_module_local_names, files), ["UNREACHED"])

    def test_a_constant_read_as_an_attribute_is_not_reported(self):
        """Test that a constant another module reads through the module object is not reported."""
        self.assert_only_the_unreached_constant_is_reported("import pkg.mod\n\npkg.mod.REACHED\n")

    @kills.replace(_module_local_names, "mentioned.get(public_name, set()) <= {path}", "public_name not in mentioned")
    @kills.delete(_module_local_names, "and public_name not in _exported_names(trees[path])")
    def test_a_name_that_only_its_own_module_mentions_is_reported(self):
        """Test that a name is reported where only its own module mentions it, unless it does so in its `__all__`."""
        source = 'NAMED = 1\nREAD = 2\nEXPORTED = 3\n\nprint("NAMED", other.READ)\n\n__all__ = ["EXPORTED"]\n'
        self.assertEqual(self.reported(_module_local_names, {"mod.py": source}), ["NAMED", "READ"])

    @kills.force_false(module_level_assignments, "isinstance(node, ast.AnnAssign)")
    def test_an_annotated_constant_is_reported(self):
        """Test that a constant assigned with an annotation is reported as one without an annotation is."""
        self.assertEqual(self.reported(_module_local_names, {"mod.py": "LOCAL: int = 1\n"}), ["LOCAL"])

    def test_names_that_are_not_public_constants_are_not_reported(self):
        """Test that a lower-case variable and an already-private constant are not reported."""
        source = "variable = 1\n_PRIVATE = 2\nPUBLIC = 3\n"
        self.assertEqual(self.reported(_module_local_names, {"mod.py": source}), ["PUBLIC"])

    @kills.force_false(_defined_name, "isinstance(node, ast.TypeAlias)")
    def test_a_definition_without_outside_callers_is_reported(self):
        """Test that a function, an async function, and a type alias that only their own module uses are reported."""
        files = {
            "pkg/mod.py": "def reached(): ...\ndef local(): ...\nasync def waited(): ...\ntype Alias = int\n",
            "reader.py": "from pkg.mod import reached\n\nreached()\n",
        }
        self.assertEqual(self.reported(_module_local_names, files), ["Alias", "local", "waited"])

    @kills.delete(_discovered_classes, '"TestCase", ', case="direct")
    @kills.replace(_discovered_classes, "while ", "if ", case="inherited")
    @kills.delete(_discovered_classes, ', "LintRule"', case="fixit rule")
    @kills.replace(
        _base_names, "elif isinstance(base, ast.Name):", "else:", raises=AttributeError, case="subscripted base"
    )
    def test_a_class_a_tool_discovers_is_not_reported(self):
        """Test that a test case, however far it sits from `TestCase`, and a fixit rule are not reported.

        The scan cannot resolve a subscripted base, so a class carrying one is reported.
        """
        direct = "import unittest\n\n\nclass Discovered(unittest.TestCase): ...\n"
        inherited = "import unittest\n\n\nclass Base(unittest.TestCase): ...\nclass Discovered(Base): ...\n"
        for case, source in {
            "direct": f"{direct}class Klass: ...\n",
            "inherited": f"{inherited}class Klass: ...\n",
            "fixit rule": "from fixit import LintRule\n\n\nclass Discovered(LintRule): ...\nclass Klass: ...\n",
            "subscripted base": f"{direct}class Klass(tuple[str, ...]): ...\n",
        }.items():
            with self.subTest(case=case):
                self.assertEqual(self.reported(_module_local_names, {"mod.py": source}), ["Klass"])

    @kills.replace(_entry_points, '.rpartition(".")[2]', '.rpartition(".")[0]', case="entry point")
    @kills.delete(_entry_points, '.rpartition(".")[2]', case="entry point of the module")
    @kills.force_true(_entry_points, "ast.unparse(node.test) == guard", case="behind another condition")
    def test_an_entry_point_is_not_reported(self):
        """Test that the function a module runs when run as a script is not reported, unlike one merely named so.

        The name alone says nothing, since a module that never runs as a script exposes no entry point.
        """
        defined = "def main(): ...\ndef local(): ...\n"
        guard = 'if __name__ == "__main__":\n'
        for case, (source, expected) in {
            "entry point": (f"{defined}\n\n{guard}    main()\n", ["local"]),
            "entry point of the module": (f"{defined}\n\n{guard}    import mod\n\n    mod.main()\n", ["local"]),
            "behind another condition": (f"{defined}\n\nif DEBUG:\n    main()\n", ["local", "main"]),
        }.items():
            with self.subTest(case=case):
                self.assertEqual(self.reported(_module_local_names, {"mod.py": source}), expected)
