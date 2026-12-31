"""Unit tests for reading and rewriting the Python dependencies a file declares in TOML, with file I/O mocked."""

import unittest
from dataclasses import replace
from typing import Final
lazy from unittest.mock import Mock

from mutation_time.mutation import kills

from update_time.domain.marker import Marker, Scope
from update_time.formats.toml import _is_table_without_header, replace_nested_value
from update_time.manifests import pyproject_config
from update_time.manifests.dependency_spec import _ArraySpec, _PoetrySpec, poetry_specs
from update_time.manifests.inline_script import InlineScript
from update_time.manifests.pyproject_config import (
    PoetryDependency,
    _DependencyArray,
    _exact_version,
    _poetry_dependencies,
    _UvTable,
)
from update_time.manifests.pyproject_toml import PyprojectToml
from update_time.manifests.python_dependency_toml import (
    Declaration,
    PythonDependencyToml,
    _pinned_version,
    declarations_naming_a_release,
)

from tests.file_mocks import mock_path
from tests.update_time.domain_objects import declaration

from .manifest_contents import pyproject, script, uv_path_source

# A file opening a `# /// script` block and never closing it, whose dependency array is therefore not commented out.
_UNCLOSED_BLOCK: Final[str] = '# /// script\ndependencies = ["pkg=={0}"]\n'


class RewriteDeclarationsTest(unittest.TestCase):
    """Unit tests for rewriting the declarations: pinning a new version, and narrowing the requirement uv locks."""

    def test_rewrites_an_exact_pin_alone(self):
        """Test that a pin with a known newer version is rewritten, while a range is left as it is."""
        for case, (contents, expected) in {
            "an exact pin": ('dependencies = ["pkg==1.0"]\n', 'dependencies = ["pkg==1.1"]\n'),
            "a range": ('dependencies = ["pkg>=1.0"]\n', 'dependencies = ["pkg>=1.0"]\n'),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.rewrite(contents, {1: "1.1"}), expected)

    def rewrite(self, contents: str, versions: dict[int, str], kind: type[PythonDependencyToml] = PyprojectToml) -> str:
        """Return the contents with the declaration at each of the positions rewritten to the version given."""
        file = kind(mock_path(contents))
        declared = {declaration.position: declaration for declaration in file.declarations()}
        pins = {declared[position]: version for position, version in versions.items()}
        return file.with_pinned_versions(contents, pins)

    @kills.replace(
        _ArraySpec.with_version,
        'return re.sub(rf"(==\\s*){re.escape(current)}", lambda match: match[1] + new_version, self.text, count=1)',
        'return f"{Requirement(self.text).name}=={new_version}"',
    )
    def test_bumps_the_version_and_keeps_the_extra_marker_and_spaces(self):
        """Test that only the version is rewritten, so the extra, environment marker, and spaces are kept."""
        declarations = (
            '    "package[extra]=={0}",\n    "marked=={1}; python_version < \'3.13\'",\n    "spaced == {2}",\n'
        )
        contents = f"[project]\ndependencies = [\n{declarations.format('1.0', '2.0', '3.0')}]\n"
        rewritten = self.rewrite(contents, {1: "1.1", 2: "2.1", 3: "3.1"})
        self.assertEqual(rewritten, f"[project]\ndependencies = [\n{declarations.format('1.1', '2.1', '3.1')}]\n")

    def test_narrows_a_requirement_and_keeps_its_extra_and_environment_marker(self):
        """Test that the requirement uv locks keeps the extra and the environment marker of the declaration."""
        contents = '[project]\ndependencies = ["package[extra]==1.0", "marked>=2.0; python_version < \'3.13\'"]\n'
        file = PyprojectToml(mock_path(contents))
        pinned, marked = file.declarations()
        self.assertEqual(
            file.with_locked_requirements(contents, {pinned: "<2", marked: "<3"}),
            '[project]\ndependencies = ["package[extra]<2,>=1.0", "marked<3,>=2.0; python_version < \\"3.13\\""]\n',
        )

    def test_leaves_a_matching_string_outside_the_dependency_arrays(self):
        """Test that a spec spelled the same way outside a dependency array is left as the file wrote it."""
        outside = 'keywords = ["pkg==1.0"]\n[tool.uv]\nconstraint-dependencies = ["pkg==1.0"]\n'
        self.assertEqual(self.rewrite(pyproject("pkg==1.0") + outside, {1: "1.1"}), pyproject("pkg==1.1") + outside)

    def test_preserves_the_formatting_around_a_rewritten_pin(self):
        """Test that the quoting, comment, and indentation of a rewritten declaration come back as the file had them."""
        declaration = "    'pkg=={0}',  # keep\n"
        contents = f"[project]\ndependencies = [\n{declaration.format('1.0')}]\n\n# trailing note\n"
        rewritten = self.rewrite(contents, {1: "1.1"})
        self.assertEqual(rewritten, f"[project]\ndependencies = [\n{declaration.format('1.1')}]\n\n# trailing note\n")

    def test_rewrites_a_block_that_is_never_closed_as_toml_throughout(self):
        """Test that a block without its closing `# ///` is rewritten as the TOML the file is, not as a block."""
        rewritten = self.rewrite(_UNCLOSED_BLOCK.format("1.0"), {1: "1.1"}, InlineScript)
        self.assertEqual(rewritten, _UNCLOSED_BLOCK.format("1.1"))

    def test_rewrites_one_declaration_of_a_name_and_leaves_the_other(self):
        """Test that one declaration of a name is rewritten while another declaration of that name is left alone."""
        contents = '[project]\ndependencies = ["pkg==1.0"]\n[dependency-groups]\ndev = ["pkg==1.0"]\n'
        rewritten = self.rewrite(contents, {2: "1.1"})
        self.assertEqual(rewritten, '[project]\ndependencies = ["pkg==1.0"]\n[dependency-groups]\ndev = ["pkg==1.1"]\n')

    def test_leaves_a_declaration_the_mapping_does_not_hold(self):
        """Test that a declaration is left alone where the mapping does not hold a version for it."""
        self.assertEqual(self.rewrite('dependencies = ["pkg==1.0"]\n', {}), 'dependencies = ["pkg==1.0"]\n')

    @kills.delete(PythonDependencyToml.with_pinned_versions, "declaration.pins_a_version and ")
    def test_leaves_a_range_in_poetrys_table(self):
        """Test that a range in Poetry's own table is left as it is."""
        contents = '[tool.poetry.dependencies]\nhumanize = ">=4"\n'
        self.assertEqual(self.rewrite(contents, {1: "5.0"}), contents)

    @kills.delete(
        PythonDependencyToml.with_pinned_versions, " and versions[declaration] != declaration.current_version"
    )
    def test_keeps_the_spelling_of_a_pin_that_stays_on_its_version(self):
        """Test that a pin spelled with an escape keeps that escape where its version stays the same."""
        contents = 'dependencies = ["pkg\\u003d=1.0"]\n'
        self.assertEqual(self.rewrite(contents, {1: "1.0"}), contents)

    @kills.delete(PythonDependencyToml._with_replaced_specs, " and spec.string is not None", raises=AttributeError)
    def test_a_bound_leaves_an_entry_without_a_version_in_poetrys_table(self):
        """Test that an entry without a version in Poetry's own table is left as it is by a bound."""
        contents = '[tool.poetry.dependencies]\nhumanize = { git = "https://example.org/humanize" }\n'
        file = PyprojectToml(mock_path(contents))
        [humanize] = file.declarations()
        self.assertEqual(file.with_locked_requirements(contents, {humanize: "<5"}), contents)

    @kills.replace(PythonDependencyToml._with_replaced_specs, "return contents", 'return ""')
    def test_leaves_contents_that_are_not_valid_toml(self):
        """Test that contents that are not valid TOML come back as they are."""
        self.assertEqual(self.rewrite('dependencies = ["pkg==1.0"\n', {}), 'dependencies = ["pkg==1.0"\n')

    @kills.replace(
        _PoetrySpec.with_version,
        "self.dependency.version_constraint.replace(current, new_version)",
        "new_version",
        case="an operator, quotes, and a comment",
    )
    @kills.replace(
        poetry_specs, "dependency.version_keys", "dependency.keys", case="an inline table", raises=AttributeError
    )
    @kills.replace(
        poetry_specs, "dependency.version_keys", "dependency.keys", case="dotted keys", raises=AttributeError
    )
    @kills.replace(
        poetry_specs, "dependency.version_keys", "dependency.keys", case="a table of its own", raises=AttributeError
    )
    def test_rewrites_the_version_of_a_pin_in_poetrys_table_and_keeps_the_rest_of_the_entry(self):
        """Test that a pin in Poetry's own table keeps its operator, quotes, comment, and other keys."""
        poetry_table = '[tool.poetry.dependencies]\nother = { git = "https://example.org/other" }\n'
        before = f'[project]\ndependencies = ["humanize==4.9.0"]\n{poetry_table}'
        for case, entry in {
            "an operator, quotes, and a comment": "humanize = '== 4.9.0'  # pinned\n",
            "an inline table": 'humanize = { version = "4.9.0", optional = true }  # pinned\n',
            "a table of its own": '[tool.poetry.dependencies.humanize]\noptional = true\nversion = "4.9.0"  # pinned\n',
            "dotted keys": 'humanize.version = "4.9.0"  # pinned\nhumanize.optional = true\n',
        }.items():
            with self.subTest(case):
                self.assertEqual(self.rewrite(before + entry, {3: "4.10.0"}), before + entry.replace("4.9.0", "4.10.0"))


class DeclarationsTest(unittest.TestCase):
    """Unit tests for reading every dependency a file declares: the exact pins, and the declarations without one."""

    @kills.force_false(_DependencyArray.group, 'self.keys == ("tool", "uv", "dev-dependencies")')
    def test_reads_declarations_across_arrays(self):
        """Test that a declaration without an exact pin is read from every array, each with the line it sits on."""
        contents = (
            "[project]\n"
            'dependencies = ["pkg==1.0", "other>=2.0", "bare"]\n'  # the pins lead, whichever array declares them
            '[project.optional-dependencies]\ndocs = ["sphinx~=7.4"]\n'
            '[dependency-groups]\ndev = ["ruff<0.7", {include-group = "docs"}]\n'
            '[tool.uv]\ndev-dependencies = ["mypy>=1.0"]\n'  # uv's legacy array, which uv still resolves
            '[build-system]\nrequires = ["uv-build>=0.12"]\n'
        )
        path = mock_path(contents)
        self.assertEqual(
            self.references(path),
            [
                declaration("pkg", "1.0", path, 2, 1),
                declaration("other", "", path, 2, 2),
                declaration("bare", "", path, 2, 3),
                declaration("sphinx", "", path, 4, 4, extra="docs"),
                declaration("ruff", "", path, 6, 5, group="dev"),
                declaration("mypy", "", path, 8, 6, group="dev"),
                declaration("uv-build", "", path, 10, 7, build_requirement=True),
            ],
        )

    def references(self, path: Mock, kind: type[PythonDependencyToml] = PyprojectToml) -> list[Declaration]:
        """Return the reference each dependency the file declares makes."""
        return list(kind(path).declarations())

    @kills.delete(_poetry_dependencies, '("tool", "poetry", "dev-dependencies"),')
    def test_reads_the_dependencies_poetrys_own_tables_declare(self):
        """Test that each dependency Poetry's own tables declare is read at its line, without the Python version."""
        contents = (
            '[project]\ndependencies = ["pkg>=1.0"]\n'
            '[tool.poetry.dependencies]\npython = "^3.12"\nhumanize = "^4.9"\n'
            '[tool.poetry.group.dev.dependencies]\npytest = { version = ">=8.0", python = "<3.13" }\n'
            '[tool.poetry.dev-dependencies]\nmypy = "1.0"\n'  # Poetry's legacy table, which Poetry still locks
        )
        path = mock_path(contents)
        self.assertEqual(
            self.references(path),
            [
                declaration("pkg", "", path, 2, 1),
                declaration("humanize", "", path, 5, 2, poetry_table=True),
                declaration("pytest", "", path, 7, 3, poetry_table=True, has_environment_marker=True),
                declaration("mypy", "1.0", path, 9, 4, poetry_table=True),
            ],
        )

    @kills.replace(replace_nested_value, "{value.trivia.comment} {text}", " {text}")
    def test_reads_a_dependency_poetrys_table_declares_in_a_table_of_its_own_at_its_header(self):
        """Test that a dependency without a version in a table of its own is read at the header, with its marker.

        The dependencies after that table keep their lines.
        """
        contents = (
            '[project]\ndependencies = ["pkg>=1.0"]\n'
            "[tool.poetry.dependencies.pytest-cov]  # update-time: ignore[archived]\noptional = true\n"
            '[tool.poetry.group.dev.dependencies]\npytest = ">=8.0"\n'
        )
        path = mock_path(contents)
        pytest_cov = declaration("pytest-cov", "", path, 3, 2, poetry_table=True, lacks_single_constraint=True)
        self.assertEqual(
            self.references(path),
            [
                declaration("pkg", "", path, 2, 1),
                replace(pytest_cov, marker=Marker(ignored_scopes=Scope.ARCHIVED)),
                declaration("pytest", "", path, 6, 3, poetry_table=True),
            ],
        )

    @kills.replace(_exact_version, '"= "', '"="')
    def test_reads_the_version_poetrys_table_pins_with_one_equals_sign(self):
        """Test that an exact pin in Poetry's own table is read with its version after one `=` amid spaces."""
        path = mock_path('[tool.poetry.dependencies]\nhumanize = " = 4.9.0 "\n')
        self.assertEqual(self.references(path), [declaration("humanize", "4.9.0", path, 2, 1, poetry_table=True)])

    def test_reads_a_constraint_of_poetrys_that_allows_several_versions_without_a_version(self):
        """Test that a constraint in Poetry's own table that allows more than one version is read without a version."""
        cases = {"a tilde": "~4.9", "a wildcard": "==4.9.*", "a union of exact versions": "4.9.0 || 4.10.0"}
        for case, constraint in cases.items():
            with self.subTest(case):
                path = mock_path(f'[tool.poetry.dependencies]\nhumanize = "{constraint}"\n')
                self.assertEqual(self.references(path), [declaration("humanize", "", path, 2, 1, poetry_table=True)])

    @kills.replace(
        _PoetrySpec.put_placeholder,
        "self.dependency.version_keys if self.dependency.version_constraint else self.dependency.keys",
        "self.dependency.keys",
        case="a table of its own",
    )
    @kills.replace(
        _PoetrySpec.put_placeholder,
        "self.dependency.version_keys if self.dependency.version_constraint else self.dependency.keys",
        "self.dependency.keys",
        case="dotted keys",
    )
    def test_reads_a_dependency_poetrys_table_gives_a_version_at_the_line_of_its_version(self):
        """Test that a dependency whose version sits below other keys is read at the version's line, with its marker."""
        marked = 'version = ">=4.0"  # update-time: ignore[archived]\n'
        for case, (entry, next_table) in {
            "a table of its own": (
                f"[tool.poetry.dependencies.humanize]\noptional = true\n{marked}",
                "[tool.poetry.group.dev.dependencies]\n",
            ),
            "dotted keys": (f"[tool.poetry.dependencies]\nhumanize.optional = true\nhumanize.{marked}", ""),
        }.items():
            with self.subTest(case):
                path = mock_path(f'{entry}{next_table}pytest = ">=8.0"\n')
                humanize = declaration("humanize", "", path, 3, 1, poetry_table=True)
                self.assertEqual(
                    self.references(path),
                    [
                        replace(humanize, marker=Marker(ignored_scopes=Scope.ARCHIVED)),
                        declaration("pytest", "", path, 4 + next_table.count("\n"), 2, poetry_table=True),
                    ],
                )

    @kills.force_false(_is_table_without_header, "value.is_super_table()", case="one key", raises=ValueError)
    @kills.force_false(
        _is_table_without_header,
        "isinstance(value, tomlkit.container.OutOfOrderTableProxy)",
        case="several keys",
        raises=AttributeError,
    )
    @kills.replace(
        replace_nested_value,
        "tomlkit.item(value).as_string",
        "value.as_string",
        case="a boolean first",
        raises=AttributeError,
    )
    def test_reads_a_dependency_poetrys_table_declares_with_dotted_keys_at_its_first_key(self):
        """Test that a dependency without a version that dotted keys declare is read at the first, with its marker.

        The dependencies after those keys keep their lines.
        """
        for case, (first_key, more_keys) in {
            "one key": ('extras = ["tests"]', ""),
            "several keys": ('extras = ["tests"]', "humanize.optional = true\n"),
            "a boolean first": ("optional = true", 'humanize.extras = ["tests"]\n'),
        }.items():
            with self.subTest(case):
                marked = f"humanize.{first_key}  # update-time: ignore[archived]\n"
                path = mock_path(f'[tool.poetry.dependencies]\n{marked}{more_keys}pytest = ">=8.0"\n')
                humanize = declaration("humanize", "", path, 2, 1, poetry_table=True, lacks_single_constraint=True)
                self.assertEqual(
                    self.references(path),
                    [
                        replace(humanize, marker=Marker(ignored_scopes=Scope.ARCHIVED)),
                        declaration("pytest", "", path, 3 + more_keys.count("\n"), 2, poetry_table=True),
                    ],
                )

    @kills.delete(pyproject_config, '"file", ', case="file")
    @kills.delete(pyproject_config, '"git", ', case="git")
    @kills.delete(pyproject_config, '"path", ', case="path")
    @kills.delete(pyproject_config, ', "url"', case="url")
    @kills.delete(PoetryDependency.is_sourced, ', "source"', case="source")
    @kills.delete(
        PoetryDependency.is_sourced,
        "self.constraint if is_array(self.constraint) else ",
        case="one of several constraints",
    )
    def test_a_dependency_poetrys_table_gives_a_source_of_its_own_is_read_as_sourced(self):
        """Test that a dependency Poetry's table resolves from a git, path, URL, or index of its own is sourced."""
        for case, (value, facts) in {
            "git": ('{ git = "https://github.com/org/pkg" }', {"direct_url": True}),
            "path": ('{ path = "../pkg" }', {"direct_url": True}),
            "file": ('{ file = "pkg.whl" }', {"direct_url": True}),
            "url": ('{ url = "https://example.org/pkg.whl" }', {"direct_url": True}),
            "source": ('{ version = "^1", source = "private" }', {}),
            "one of several constraints": (
                '[{ version = "^1" }, { path = "../pkg", python = ">=3.10" }]',
                {"lacks_single_constraint": True},
            ),
        }.items():
            with self.subTest(case):
                path = mock_path(f"[tool.poetry.dependencies]\npkg = {value}\n")
                expected = replace(declaration("pkg", "", path, 2, 1, sourced=True, poetry_table=True), **facts)
                self.assertEqual(self.references(path), [expected])

    @kills.force_false(replace_nested_value, "isinstance(value, tomlkit.items.AoT)")
    @kills.replace(replace_nested_value, "if extra_lines else text", "if False else text")
    def test_reads_a_dependency_poetrys_table_declares_over_several_lines_at_its_key(self):
        """Test that a dependency Poetry's table constrains over several lines is read at its key's line.

        The constraints can be an array, or an array of tables. The declarations after them keep their lines.
        """
        contents = (
            '[tool.poetry.dependencies]\nfoo = [\n    { version = "^1", python = "<3.10" },\n'
            '    { version = "^2", python = ">=3.10" },\n]\nbar = "^1"\n'
            '[[tool.poetry.dependencies.baz]]\nversion = "^1"\n[[tool.poetry.dependencies.baz]]\nversion = "^2"\n'
            '[project]\ndependencies = ["pkg>=1.0"]\n'
        )
        path = mock_path(contents)
        self.assertEqual(
            self.references(path),
            [
                declaration("pkg", "", path, 12, 1),
                declaration("foo", "", path, 2, 2, poetry_table=True, lacks_single_constraint=True),
                declaration("bar", "", path, 6, 3, poetry_table=True),
                declaration("baz", "", path, 7, 4, poetry_table=True, lacks_single_constraint=True),
            ],
        )

    def test_reads_an_inline_script_metadata_block(self):
        """Test that a declaration in a `# /// script` block is read, although the block is commented out."""
        path = mock_path(script("pkg==1.0", "other>=2.0"))
        self.assertEqual(
            self.references(path, InlineScript),
            [declaration("pkg", "1.0", path, 4, 1), declaration("other", "", path, 5, 2)],
        )

    def test_reads_no_poetry_table_in_an_inline_script_metadata_block(self):
        """Test that a Poetry table in a `# /// script` block declares nothing, since uv reads none there."""
        path = mock_path(script("pkg==1.0", toml='[tool.poetry.dependencies]\nflask = { git = "https://x/flask" }'))
        self.assertEqual(self.references(path, InlineScript), [declaration("pkg", "1.0", path, 4, 1)])

    def test_reads_a_block_that_is_never_closed_as_toml_throughout(self):
        """Test that a block without its closing `# ///` comments out no TOML, so the file is read as TOML itself."""
        path = mock_path(_UNCLOSED_BLOCK.format("1.0"))
        self.assertEqual(self.references(path, InlineScript), [declaration("pkg", "1.0", path, 2, 1)])

    @kills.replace(
        _pinned_version,
        'if len(specifiers) == 1 and specifiers[0].operator == "==" and is_valid(specifiers[0].version):',
        'if (exact := [s for s in specifiers if s.operator == "=="]) and is_valid(exact[0].version):',
    )
    def test_a_declaration_pinning_no_single_version_is_read_without_one(self):
        """Test that a wildcard, an arbitrary equality, and a combined specifier are read without a version."""
        path = mock_path('dependencies = ["wild==1.0.*", "arbitrary===nightly", "combined==1.0,!=1.0.1"]\n')
        self.assertEqual(
            self.references(path),
            [
                declaration("wild", "", path, 1, 1),
                declaration("arbitrary", "", path, 1, 2),
                declaration("combined", "", path, 1, 3),
            ],
        )

    def test_a_declaration_is_located_at_its_line_however_toml_spells_it(self):
        """Test that a declaration in a literal string, or with an escape, is located at its line like any other."""
        for case, contents in {
            "a literal string": "dependencies = ['pkg>=1.0']\n",
            "an escape": 'dependencies = ["pkg\\u003e=1.0"]\n',  # the spec parses as `pkg>=1.0`
        }.items():
            with self.subTest(case):
                path = mock_path(contents)
                self.assertEqual(self.references(path), [declaration("pkg", "", path, 1, 1)])

    def test_a_quoted_name_outside_a_dependency_array_is_not_read(self):
        """Test that neither a name nor a pin quoted elsewhere in the file is read as a dependency."""
        contents = (
            "[project]\n"
            'dependencies = ["other>=2.0"]\n'
            'keywords = ["pytest==1.0"]\n'
            '[tool.ruff.lint.isort]\nknown-first-party = ["rich"]\n'
        )
        path = mock_path(contents)
        self.assertEqual(self.references(path), [declaration("other", "", path, 2, 1)])

    def test_a_dependency_with_a_uv_source_or_a_url_is_read(self):
        """Test that a dependency uv resolves from a source of its own, or from a URL, is read like any other."""
        contents = pyproject("local", "pkg @ git+https://github.com/org/repo.git", "other>=2.0") + uv_path_source(
            "local"
        )
        path = mock_path(contents)
        self.assertEqual(
            self.references(path),
            [
                declaration("local", "", path, 2, 1, sourced=True),
                declaration("pkg", "", path, 2, 2, direct_url=True),
                declaration("other", "", path, 2, 3),
            ],
        )

    def test_a_pin_with_a_uv_source_is_read(self):
        """Test that a pin uv resolves from a source of its own is read, since uv can resolve an update for it."""
        path = mock_path(pyproject("local==1.0") + uv_path_source("local"))
        self.assertEqual(self.references(path), [declaration("local", "1.0", path, 2, 1, sourced=True)])

    @kills.replace(
        PythonDependencyToml.declarations,
        "normalized_python_name(requirement.name)",
        "requirement.name",
        case="a dependency with an underscore",
    )
    @kills.delete(
        _UvTable.from_mapping, "normalized_python_name(name) for name in ", case="a source key with an underscore"
    )
    def test_a_uv_source_spelled_another_way_is_read(self):
        """Test that a `sources` entry naming the dependency another way is matched, as uv matches it."""
        for case, declared, sourced in (
            ("a source key with an underscore", "local-pkg", "local_pkg"),
            ("a dependency with an underscore", "local_pkg", "local-pkg"),
        ):
            with self.subTest(case):
                path = mock_path(pyproject(f"{declared}==1.0") + uv_path_source(sourced))
                self.assertEqual(self.references(path), [declaration(declared, "1.0", path, 2, 1, sourced=True)])

    def test_a_declaration_that_does_not_parse(self):
        """Test that a spec that does not parse is left out, and the declarations after it keep their position."""
        path = mock_path('dependencies = ["pkg=1.0", "other>=2.0"]\n')  # `=` is no PEP 440 operator
        self.assertEqual(self.references(path), [declaration("other", "", path, 1, 2)])

    def test_reads_the_marker_a_declaration_spells_on_its_own_line(self):
        """Test that a declaration carries the marker its own line spells, and the declaration below it carries none."""
        declaration = '    "pkg==1.0",  # update-time: ignore[update]\n'
        contents = f'[project]\ndependencies = [\n{declaration}    "other==2.0",\n]\n'
        self.assertEqual(self.markers(contents), [Marker(ignored_scopes=Scope.UPDATE), Marker()])

    def markers(self, contents: str, kind: type[PythonDependencyToml] = PyprojectToml) -> list[Marker]:
        """Return the marker steering each dependency the file declares."""
        return [declared.marker for declared in self.references(mock_path(contents), kind)]

    def test_reads_the_marker_on_the_line_above_a_declaration(self):
        """Test that a marker steers the declaration on the line below it, and none when that line opens an array."""
        contents = (
            "[project]\n"
            "# update-time: set[stale-after=0]\n"  # the line below declares nothing, so this steers no declaration
            'dependencies = [\n    "pkg==1.0",\n'
            "    # update-time: ignore[update]\n"
            '    "other==2.0",\n]\n'
            "[dependency-groups]\n"
            "# update-time: ignore[yanked]\n"  # the line below declares the array's only dependency
            'dev = ["third==3.0"]\n'
        )
        self.assertEqual(
            self.markers(contents), [Marker(), Marker(ignored_scopes=Scope.UPDATE), Marker(ignored_scopes=Scope.YANKED)]
        )

    def test_reads_the_marker_of_a_declaration_below_a_line_separator(self):
        """Test that a line separator earlier in the file does not shift the line a marker is read from."""
        contents = '[project]\nname = "a\u2028b"\ndependencies = ["pkg==1.0"]  # update-time: ignore[update]\n'
        self.assertEqual(self.markers(contents), [Marker(ignored_scopes=Scope.UPDATE)])

    def test_reads_a_marker_in_an_inline_script_metadata_block(self):
        """Test that a marker written with a `#` of its own inside the block is read, in both its placements."""
        contents = (
            "# /// script\n# dependencies = [\n"
            '#     "pkg==1.0",  # update-time: ignore[update]\n'  # inline, so it steers it alone
            '#     "other==2.0",\n'
            "#     # update-time: ignore[yanked]\n"  # on the line above, so it steers the declaration below it
            '#     "third==3.0",\n'
            "# ]\n# ///\n"
        )
        markers = self.markers(contents, InlineScript)
        self.assertEqual(markers, [Marker(ignored_scopes=Scope.UPDATE), Marker(), Marker(ignored_scopes=Scope.YANKED)])


class PinnedDeclarationsTest(unittest.TestCase):
    """Unit tests for the versions the declarations a file makes pin."""

    def test_reads_exact_pins_across_arrays(self):
        """Test that `==` pins are read from every dependency array, each with the line it sits on."""
        contents = (
            "[project]\n"
            'dependencies = ["pkg==1.0", "other>=2.0"]\n'  # only the `==` pin is returned
            '[project.optional-dependencies]\ndocs = ["sphinx==7.4"]\n'
            '[dependency-groups]\ndev = ["ruff==0.6.0"]\n'
        )
        path = mock_path(contents)
        self.assertEqual(
            self.pins(path),
            [
                declaration("pkg", "1.0", path, 2, 1),
                declaration("sphinx", "7.4", path, 4, 3, extra="docs"),
                declaration("ruff", "0.6.0", path, 6, 4, group="dev"),
            ],
        )

    def pins(self, path: Mock) -> list[Declaration]:
        """Return the reference each declaration that pins a version makes."""
        declarations = PyprojectToml(path).declarations()
        return [d for d in declarations if d.current_version]

    def test_reads_a_name_pinned_more_than_once(self):
        """Test that a name pinned in two arrays is returned once per pin, so neither pin hides the other."""
        path = mock_path(f'{pyproject("pkg==1.0")}[dependency-groups]\ndev = ["pkg==2.0"]\n')
        self.assertEqual(
            self.pins(path), [declaration("pkg", "1.0", path, 2, 1), declaration("pkg", "2.0", path, 4, 2, group="dev")]
        )

    @kills.replace(
        PythonDependencyToml.declarations,
        "requirement.name,\n",
        'requirement.name + "".join(f"[{extra}]" for extra in requirement.extras),\n',
    )
    def test_reads_a_pin_with_an_extra_an_environment_marker_or_spaces(self):
        """Test that the version is read through whatever else a PEP 508 declaration spells around the pin."""
        contents = (
            "[project]\ndependencies = [\n"
            '    "package[extra]==1.0",\n'
            "    \"marked==2.0; python_version < '3.13'\",\n"
            '    "spaced == 3.0",\n]\n'
        )
        path = mock_path(contents)
        self.assertEqual(
            self.pins(path),
            [
                declaration("package", "1.0", path, 3, 1),
                declaration("marked", "2.0", path, 4, 2, has_environment_marker=True),
                declaration("spaced", "3.0", path, 5, 3),
            ],
        )

    @kills.replace(
        _pinned_version, "is_valid(specifiers[0].version):", 'specifiers[0].version.replace(".", "").isdecimal():'
    )
    def test_reads_a_pin_only_when_it_names_one_version(self):
        """Test that a local version and an epoch are read as pins, where a wildcard and arbitrary equality are not."""
        contents = (
            "[project]\ndependencies = [\n"
            '    "local==1.0+local",\n'
            '    "epoch==1!2.0",\n'
            '    "wild==1.0.*",\n'
            '    "arbitrary===nightly",\n]\n'
        )
        path = mock_path(contents)
        self.assertEqual(
            self.pins(path), [declaration("local", "1.0+local", path, 3, 1), declaration("epoch", "1!2.0", path, 4, 2)]
        )

    def test_a_pin_is_located_at_its_declaration(self):
        """Test that a pin is reported at the line declaring it, not at a string spelled the same way above it."""
        path = mock_path('[project]\nkeywords = ["pkg==1.0"]\ndependencies = ["pkg==1.0"]\n')
        self.assertEqual(self.pins(path), [declaration("pkg", "1.0", path, 3, 1)])

    def test_no_pins(self):
        """Test that a file with no exact pins yields nothing."""
        self.assertEqual(self.pins(mock_path('dependencies = ["pkg>=1.0"]\n')), [])


class DeclarationsNamingAReleaseTest(unittest.TestCase):
    """Unit tests for the declarations that point at a release of the package they name."""

    def test_a_dependency_with_a_uv_source_is_skipped_whether_or_not_it_pins(self):
        """Test that a dependency uv resolves from a source of its own is left out, pinned or not."""
        contents = (
            f"{pyproject('local==1.0', 'loose', 'other==2.0')}"
            '[tool.uv.sources]\nlocal = {path = "../local"}\nloose = {path = "../loose"}\n'
        )
        path = mock_path(contents)
        self.assertEqual(
            declarations_naming_a_release(PyprojectToml(path).declarations()), [declaration("other", "2.0", path, 2, 3)]
        )

    def test_a_direct_reference_is_skipped(self):
        """Test that a dependency given as a URL is left out, since it resolves to no release on PyPI."""
        path = mock_path('dependencies = ["pkg @ git+https://github.com/org/repo.git", "other>=2.0"]\n')
        self.assertEqual(
            declarations_naming_a_release(PyprojectToml(path).declarations()), [declaration("other", "", path, 1, 2)]
        )
