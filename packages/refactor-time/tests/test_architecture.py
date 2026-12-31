"""Test the architecture of the package."""

import pathlib
import unittest
from typing import Final

from archunitpython import assert_passes, project_files

# The modules of the package, innermost rank first. Each builds on the ranks before.
_RANKS: Final[tuple[tuple[str, ...], ...]] = (
    ("files", "language_server"),
    ("definitions",),
    ("usages",),
    ("rename",),
)
_MODULES: Final[tuple[str, ...]] = tuple(*rank for rank in _RANKS)


class DependenciesTest(unittest.TestCase):
    """Unit test for the dependencies of the package, the tooling, and the tests."""

    def test_no_cyclic_dependencies(self):
        """Test that there are no cyclic dependencies, in the package, under `tools/`, or among the test modules."""
        for folder in ("src/", "tests/", "tools/"):
            with self.subTest(folder=folder):
                assert_passes(project_files(folder).should().have_no_cycles())

    def test_the_package_imports_nothing_from_the_tests_or_the_tools(self):
        """Test that the package imports nothing from `tests` or `tools`, which lie outside `src`."""
        # A package outside `src` is an external module to archunitpython, named by the path of its `__init__.py`.
        for imported in ("tests", "tools"):
            with self.subTest(imported=imported):
                package = project_files("src/").in_path("*/src/refactor_time/*")
                assert_passes(package.should_not().depend_on_external_modules().matching(f"*/{imported}/*"))

    def test_no_module_uses_a_sibling_or_a_module_further_out(self):
        """Test that no module of the package depends on a sibling of it or on a module further out."""
        for module in _MODULES:
            # `from refactor_time import rename` records a dependency on `__init__.py` rather than on `rename.py`, so
            # forbidding `__init__.py` as well closes that route.
            for outer_module in (*_outer_names(module), "__init__", "__main__"):
                with self.subTest(module=module, outer_module=outer_module):
                    files = project_files("src/").in_path(f"*/refactor_time/{module}.py")
                    assert_passes(files.should_not().depend_on_files().in_path(f"*/refactor_time/{outer_module}.py"))

    def test_the_ranks_name_every_module_of_the_package(self):
        """Test that every module of the package is ranked, so a module added later is checked as well."""
        modules = [path.stem for path in pathlib.Path("src/refactor_time").glob("*.py")]
        self.assertEqual(sorted(name for name in modules if not name.startswith("__")), sorted(_MODULES))


def _outer_names(name: str) -> tuple[str, ...]:
    """Return the modules the given one may not use: its siblings in the ranks, and everything further out."""
    rank = next(index for index, names in enumerate(_RANKS) if name in names)
    return tuple(sibling for sibling in _RANKS[rank] if sibling != name) + tuple(*names for names in _RANKS[rank + 1 :])
