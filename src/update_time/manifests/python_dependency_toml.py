"""Read and rewrite the dependencies a file declares in TOML: a pyproject.toml, or PEP 723 inline script metadata.

The dependency TOML sits in the whole file or in the script's block, which the file's class says, so reading and
rewriting the dependencies works alike for both kinds of file. Formatting, comments, and quoting are preserved.
"""

import re
from dataclasses import dataclass, replace
from typing import Final
lazy from collections.abc import Callable, Iterable, Iterator, Mapping
lazy from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet

from update_time.domain.marker_parser import parse_marker
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.reference import Reference
from update_time.domain.version import VersionString, is_valid, public_version
from update_time.formats.toml import (
    CommentedValue,
    Document,
    DocumentString,
    array_strings,
    dumps,
    load_document,
    nested_string,
    nested_values,
    parse_document,
    plain_table,
    replace_nested_value,
)
from update_time.io.file import read_text, write_text
from update_time.primitives.line import Line, located_lines
from update_time.primitives.location import Location
from update_time.primitives.text import line_number
lazy from update_time.domain.marker import Marker

from .pyproject_config import DependencyArray, PoetryDependency, PyprojectConfig, from_table

type _DeclarationPosition = int

# What stands in for the entry in Poetry's own tables where a declaration sits in an array: none of its facts hold.
_OUTSIDE_POETRYS_TABLES: Final[PoetryDependency] = PoetryDependency(keys=(), constraint="*")

# What stands in for the array where a declaration sits in Poetry's own tables: none of its facts hold.
_OUTSIDE_ARRAYS: Final[DependencyArray] = DependencyArray(keys=(), items=())


@dataclass(frozen=True)
class PythonDependencyToml:
    """A file that declares its Python dependencies in TOML.

    The contents are read per operation rather than held, so a file the run has rewritten reads back as it now is.
    """

    path: Path

    def write_if_changed(self, contents: str) -> None:
        """Write the contents to the file, where it holds other contents."""
        if self.text() != contents:
            self.write(contents)

    def text(self) -> str:
        """Return the file's contents."""
        return read_text(self.path)

    def write(self, contents: str) -> None:
        """Write the contents to the file."""
        write_text(self.path, contents)

    def declarations(self) -> list[Declaration]:
        """Return every dependency the file declares, each parsed once and located and marked at the line declaring it.

        Only the dependency arrays, and Poetry's own dependency tables, are read, so a string spelled like a spec
        elsewhere in the file is not one. A spec another declaration spells identically, and one TOML spells with an
        escape, are each located at their own line too. A spec that does not parse is left out, without shifting the
        positions of the declarations after it.
        """
        contents = self.text()
        if (parsed := self._parsed(contents)) is None:
            return []
        document, config = parsed
        specs = _replace_by_placeholders(document, config)
        placed = self.with_toml(contents, dumps(document))
        arrays = dict(enumerate((array for array in config.dependency_arrays for _ in array.specs), start=1))
        poetry_dependencies = _poetry_dependencies(config)
        sourced = config.uv.sources | config.poetry_sourced
        requirements = {
            position: requirement for position, spec in specs.items() if (requirement := _requirement(spec)) is not None
        }
        # TOML allows U+2028 inside a string, where `str.splitlines` would break a line and shift the markers below it.
        lines = located_lines(self.path, self.toml(placed).split("\n"))
        locations = {
            position: Location(self.path, line_number(placed, placed.index(_placeholder(position))))
            for position in requirements
        }
        return [
            Declaration(
                requirement.name,
                _pinned_version(requirement),
                locations[position],
                sourced=normalized_python_name(requirement.name) in sourced,
                direct_url=bool(requirement.url) or poetry_dependency.is_direct_url,
                build_requirement=array in config.build_requirements,
                extra=array.extra,
                group=array.group,
                poetry_table=position in poetry_dependencies,
                has_environment_marker=bool(requirement.marker) or poetry_dependency.has_environment_marker,
                lacks_single_constraint=poetry_dependency.lacks_single_constraint,
                position=position,
                marker=_marker(lines, position, locations[position]),
            )
            for position, requirement in requirements.items()
            for array, poetry_dependency in [
                (
                    arrays.get(position, _OUTSIDE_ARRAYS),
                    poetry_dependencies.get(position, _OUTSIDE_POETRYS_TABLES),
                )
            ]
        ]

    def _parsed(self, contents: str) -> tuple[Document, PyprojectConfig] | None:
        """Return the document and the config of the TOML, or None where it is not valid TOML or not well formed.

        The config is read from a copy of the document, so it stays the same when the document changes.
        """
        document = parse_document(self.toml(contents))
        if document is None or (config := self.config(plain_table(document))) is None:
            return None
        return document, config

    def config(self, toml_table: Mapping) -> PyprojectConfig | None:
        """Return the config the file's TOML declares, or None when a table or an array it reads is of another type."""
        return from_table(toml_table)

    def with_toml(self, contents: str, /, toml_text: str) -> str:
        """Return the contents with the TOML declaring the dependencies replaced."""
        raise NotImplementedError

    def toml(self, contents: str) -> str:
        """Return the TOML the contents declare the dependencies in."""
        raise NotImplementedError

    def with_pinned_versions(self, contents: str, versions: Mapping[Declaration, VersionString]) -> str:
        """Return the contents with the exact pin of each declaration rewritten to the version `versions` holds for it.

        One declaration of a name is rewritten while another declaration of that name keeps its pinned version. Each
        declaration is one that `declarations` read from the contents.
        """
        by_position = {declaration.position: declaration for declaration in versions}

        def new_spec(position: _DeclarationPosition, spec: str) -> str | None:
            if (declaration := by_position.get(position)) is None:
                return None
            rewritten = _rewritten_spec(spec, declaration, versions[declaration])
            return rewritten if rewritten != spec else None

        return self._with_replaced_specs(contents, new_spec)

    def _with_replaced_specs(self, contents: str, new_spec: Callable[[_DeclarationPosition, str], str | None]) -> str:
        """Return the contents with each spec replaced by its new spec, where it has one.

        A string spelled like a spec elsewhere in the file, and the comments, quoting, and whitespace around the specs,
        come back as they were. So does a file that is not valid TOML, or not well formed.
        """
        if (parsed := self._parsed(contents)) is None:
            return contents
        document, config = parsed
        replaced = False
        for position, spec in _replaceable_specs(document, config).items():
            if (replacement := new_spec(position, spec.text)) is not None:
                spec.replace(replacement)
                replaced = True
        return self.with_toml(contents, dumps(document)) if replaced else contents

    def with_locked_requirements(self, contents: str, bounds: Mapping[Declaration, str]) -> str:
        """Return the contents with the requirement of each declaration narrowed by the specifier `bounds` holds for it.

        An exact pin is relaxed from `==version` to `>=version` first. The label of a local version such as
        `2.1.0+cu118` goes, since PEP 440 does not allow one after `>=`. The name, the extras, and the environment
        marker stay, spelled the way `packaging` spells a requirement. In Poetry's own table, the constraint is
        narrowed.
        """
        by_position = {declaration.position: declaration for declaration in bounds}

        def new_spec(position: _DeclarationPosition, spec: str) -> str | None:
            if (declaration := by_position.get(position)) is None:
                return None
            minimum = f">={public_version(declaration.current_version)}" if declaration.pins_a_version else ""
            if declaration.poetry_table:
                return _narrowed_constraint(minimum or spec, bounds[declaration])
            requirement = Requirement(spec)
            if minimum:
                requirement.specifier = SpecifierSet(minimum)
            requirement.specifier &= SpecifierSet(bounds[declaration])
            return str(requirement)

        return self._with_replaced_specs(contents, new_spec)

    def tool_table(self, *keys: str) -> dict[str, CommentedValue | None]:
        """Return each key of the `[tool]` table the nested keys lead to, with the value and the comment trailing it."""
        return nested_values(load_document(self.toml(self.text())), "tool", *keys)


def _replace_by_placeholders(document: Document, config: PyprojectConfig) -> dict[_DeclarationPosition, str]:
    """Put a placeholder in the place of each declaration, and return the spec each position held.

    In Poetry's own tables, the placeholder replaces the version of an entry, or the whole entry where it has none.
    """
    specs: dict[_DeclarationPosition, str] = {}
    for position, spec in enumerate(_array_specs(document, config), start=1):
        specs[position] = spec.text
        spec.replace(_placeholder(position))
    for position, dependency in _poetry_dependencies(config).items():
        specs[position] = dependency.spec
        keys = dependency.version_keys if dependency.version_constraint else dependency.keys
        replace_nested_value(document, *keys, text=_placeholder(position))
    return specs


def _array_specs(document: Document, config: PyprojectConfig) -> Iterator[DocumentString]:
    """Yield each spec in the document's dependency arrays, in the order of their positions."""
    for dependency_array in config.dependency_arrays:
        yield from array_strings(document, *dependency_array.keys)


def _poetry_dependencies(config: PyprojectConfig) -> dict[_DeclarationPosition, PoetryDependency]:
    """Return the dependencies in Poetry's own tables by their positions, which follow those of the array specs."""
    in_arrays = sum(len(array.specs) for array in config.dependency_arrays)
    return dict(enumerate(config.poetry_dependencies, start=in_arrays + 1))


def _requirement(spec: str) -> Requirement | None:
    """Return the requirement the spec declares, or None when the spec does not parse as one."""
    try:
        return Requirement(spec)
    except InvalidRequirement:
        return None


def _placeholder(position: _DeclarationPosition) -> str:
    """Return the text put in a spec's place to find the line declaring it, distinct from every other spec's.

    The position is wrapped rather than appended, so one placeholder is never the start of another.
    """
    return f"update-time-spec-{position}-update-time-spec"


@dataclass(frozen=True, kw_only=True)
class Declaration(Reference):
    """A dependency a file declares, and where the file says its release comes from.

    `sourced` says the file names a source of its own for this dependency, in uv's `[tool.uv] sources` table or in
    Poetry's own table, so the manager resolves it from a path, a workspace member, a git repository, a URL, or an index
    of its own. `direct_url` says the declaration names a file, a git repository, a path, or a URL instead of a release.

    `build_requirement` says the declaration sits in the `[build-system] requires` array, which no package manager
    locks. `has_environment_marker` says the declaration applies to some environments alone, as one with
    `; python_version < "3.13"` after its version does. `extra` and `group` name the extra or the dependency group whose
    array holds the declaration.

    `position` says which spec of the file this declaration is, counting from one. `poetry_table` says the declaration
    sits in one of Poetry's own dependency tables, and `lacks_single_constraint` that it holds several version
    constraints there, or none.
    """

    sourced: bool
    direct_url: bool
    build_requirement: bool
    has_environment_marker: bool
    position: _DeclarationPosition
    poetry_table: bool = False
    lacks_single_constraint: bool = False
    extra: DependencyName | None = None
    group: DependencyName | None = None

    @property
    def names_a_release(self) -> bool:
        """Return whether the declaration points at a release of the package it names."""
        return not (self.direct_url or self.sourced)

    @property
    def pins_a_version(self) -> bool:
        """Return whether the declaration pins an exact version, so a check about that version has one to run on."""
        return bool(self.current_version)


def _pinned_version(requirement: Requirement) -> VersionString:
    """Return the version the requirement pins exactly, or the empty string when it pins none.

    A requirement pins one when its only specifier is an `==` naming a version rather than a wildcard, whatever the
    declaration spells around it: an extra, an environment marker, and spaces are all part of the declaration rather
    than of the version. Arbitrary equality (`===`) names a string the source need not resolve to a version, so it
    pins none either.
    """
    specifiers = list(requirement.specifier)
    if len(specifiers) == 1 and specifiers[0].operator == "==" and is_valid(specifiers[0].version):
        return specifiers[0].version
    return ""


def _marker(lines: list[Line], position: _DeclarationPosition, location: Location) -> Marker:
    """Return the marker steering the declaration at the position, read from the line holding its placeholder.

    The lines are the TOML's rather than the file's, so a marker inside a `# /// script` block is read without the
    `#` that comments the block out. They are located from the TOML's own start, so the declaration's location
    replaces the one its line was given.
    """
    return parse_marker(replace(next(line for line in lines if _placeholder(position) in line.text), location=location))


def _rewritten_spec(spec: str, declaration: Declaration, new_version: VersionString) -> str:
    """Return the spec with the version the declaration pins exactly replaced by the new version.

    A declaration pinning no exact version has none to replace, so its spec comes back as it was. Only the version is
    replaced, so whatever the declaration spells around it stays as it is. The spec of a declaration in Poetry's own
    table holds the version and, where the file writes one, its operator.
    """
    if not (current := declaration.current_version):
        return spec
    if declaration.poetry_table:
        return spec.replace(current, new_version)
    return re.sub(rf"(==\s*){re.escape(current)}", lambda match: match[1] + new_version, spec, count=1)


def _replaceable_specs(document: Document, config: PyprojectConfig) -> dict[_DeclarationPosition, DocumentString]:
    """Return the specs a new spec can replace, by their positions.

    The spec of an entry in Poetry's own table is its constraint on the version. A list of constraints does not have
    such a spec, and neither does a dependency on a git repository, a path, or a URL.
    """
    return dict(enumerate(_array_specs(document, config), start=1)) | {
        position: nested_string(document, *dependency.version_keys)
        for position, dependency in _poetry_dependencies(config).items()
        if dependency.version_constraint
    }


def _narrowed_constraint(constraint: str, bound: str) -> str:
    """Return the constraint of Poetry's narrowed by the bound, or as it is where the bound is empty.

    The bound joins each alternative of a union, since Poetry applies it to that alternative alone. One or two bars
    separate the alternatives.
    """
    if not bound:
        return constraint
    alternatives = [alternative.strip(", ") for alternative in constraint.split("|")]
    return " || ".join(f"{alternative},{bound}" for alternative in alternatives if alternative)


def names_a_release(reference: Reference) -> bool:
    """Return whether the reference names a release, as each reference in a requirements file does."""
    return not isinstance(reference, Declaration) or reference.names_a_release


def declarations_naming_a_release(declarations: Iterable[Declaration]) -> list[Declaration]:
    """Return the declarations that point at a release of the package they name."""
    return [declaration for declaration in declarations if declaration.names_a_release]
