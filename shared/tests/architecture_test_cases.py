"""The architecture tests that the packages share."""

import pathlib
import unittest
from typing import ClassVar

from archunitpython import assert_passes, project_files

# The modules on each rank, innermost rank first. Each rank builds on the ranks before.
type _Ranks = tuple[tuple[str, ...], ...]


class RankedPackageTestMixin(unittest.TestCase):
    """Shared tests for the dependencies of a package that holds its modules in one folder, and of its tests."""

    package: ClassVar[str]
    ranks: ClassVar[_Ranks]

    def test_no_cyclic_dependencies(self) -> None:  # simplint: ignore[uncollected-test-module] # a mixin
        """Test that there are no cyclic dependencies, in the package or among the test modules."""
        for folder in ("src/", "tests/"):
            with self.subTest(folder=folder):
                assert_passes(project_files(folder).should().have_no_cycles())

    def test_the_package_imports_nothing_from_the_tests_or_the_shared_code(self) -> None:
        """Test that the package imports nothing from `tests` or `shared`, which its wheel does not hold."""
        # Both are external modules to archunitpython. It names one in this folder by its path, and another by its name.
        for imported in ("*/tests/*", "shared", "shared.*"):
            with self.subTest(imported=imported):
                package = project_files("src/").in_path(f"*/src/{self.package}/*")
                assert_passes(package.should_not().depend_on_external_modules().matching(imported))

    def test_no_module_uses_a_sibling_or_a_module_further_out(self) -> None:
        """Test that no module of the package depends on a sibling of it or on a module further out."""
        for module in _ranked_names(self.ranks):
            # `from package import module` records a dependency on `__init__.py` rather than on `module.py`, so
            # forbidding `__init__.py` as well closes that route.
            for outer_module in (*_outer_names(module, self.ranks), "__init__", "__main__"):
                with self.subTest(module=module, outer_module=outer_module):
                    files = project_files("src/").in_path(f"*/{self.package}/{module}.py")
                    assert_passes(files.should_not().depend_on_files().in_path(f"*/{self.package}/{outer_module}.py"))

    def test_the_ranks_name_every_module_of_the_package(self) -> None:
        """Test that every module of the package is ranked, so a module added later is checked as well."""
        modules = [path.stem for path in pathlib.Path("src", self.package).glob("*.py")]
        ranked = sorted(_ranked_names(self.ranks))
        self.assertEqual(sorted(name for name in modules if not name.startswith("__")), ranked)


def _ranked_names(ranks: _Ranks) -> tuple[str, ...]:
    """Return the names the ranks hold, innermost first."""
    return tuple(*rank for rank in ranks)


def _outer_names(name: str, ranks: _Ranks) -> tuple[str, ...]:
    """Return the modules the given one may not use: its siblings in the ranks, and everything further out."""
    rank = next(index for index, names in enumerate(ranks) if name in names)
    return tuple(sibling for sibling in ranks[rank] if sibling != name) + _ranked_names(ranks[rank + 1 :])
