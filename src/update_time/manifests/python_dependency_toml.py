"""Read and rewrite the dependencies a file declares in TOML: a pyproject.toml, or PEP 723 inline script metadata.

The dependency TOML sits in the whole file or in the script's block, which the file's class says, so reading and
rewriting the dependencies works alike for both kinds of file. Formatting, comments, and quoting are preserved.
"""

import re
from dataclasses import dataclass, replace
from typing import NamedTuple
lazy from collections.abc import Callable, Iterable, Mapping
lazy from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet

from update_time.domain.name import normalized_python_name
from update_time.domain.reference import Reference
from update_time.domain.version import VersionString, is_valid
from update_time.formats.toml import dumps, is_string, nested_array, nested_table, parse_document, replace_value, string
from update_time.io.file import read_text, write_text
from update_time.markers.parser import parse_marker
from update_time.primitives.line import Line, located_lines
from update_time.primitives.location import Location
from update_time.primitives.text import line_number
lazy from update_time.domain.marker import Marker

from .pyproject_config import PyprojectConfig, from_table

type _DeclarationPosition = int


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

        Only the dependency arrays, and the names in Poetry's own dependency tables, are read, so a string spelled like
        a spec elsewhere in the file is not one. A spec another declaration spells identically, and one TOML spells with
        an escape, are each located at their own line too. A spec that does not parse is left out, without shifting the
        positions of the declarations after it.
        """
        contents = self.text()
        specs: dict[_DeclarationPosition, str] = {}

        def place(position: _DeclarationPosition, spec: str) -> str:
            specs[position] = spec
            return _placeholder(position)

        if (rewrite := self._replaced_specs(contents, place)) is None:
            return []
        placed, config = rewrite
        # Positions run through the resolved arrays first, then the build requirements, and Poetry's tables last.
        resolved = sum(len(array.specs) for array in config.resolved_dependency_arrays)
        in_arrays = sum(len(array.specs) for array in config.dependency_arrays)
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
                direct_url=bool(requirement.url),
                build_requirement=resolved < position <= in_arrays,
                poetry_table=position > in_arrays,
                environment_marker=str(requirement.marker or ""),
                position=position,
                marker=_marker(lines, position, locations[position]),
            )
            for position, requirement in requirements.items()
        ]

    def _replaced_specs(
        self, contents: str, replace: Callable[[_DeclarationPosition, str], str | None]
    ) -> _Rewrite | None:
        """Return the file's text with each declared spec `replace` gives a replacement for, or None when it gives none.

        Every call walks the arrays, and then Poetry's own dependency tables, in the same order, so a spec has the same
        position in each of them. An entry of Poetry's tables is handed over by its name, and its value is what changes.

        Only the specs in the dependency arrays, and the values in Poetry's tables, change. A string spelled like a
        spec elsewhere in the file, and the comments, quoting, and whitespace around the specs, come back as they were.
        A file that is not valid TOML, or not well formed, comes back as None as well, so one malformed file does not
        abort the run.
        """
        document = parse_document(self.toml(contents))
        if document is None or (config := self.config(document)) is None:
            return None
        replaced = False
        position = 0
        for dependency_array in config.dependency_arrays:
            array = nested_array(document, *dependency_array.keys)
            for index, spec in enumerate(array):
                if not is_string(spec):
                    continue
                position += 1
                if (new_spec := replace(position, spec)) is not None:
                    array[index] = string(new_spec, quoted_as=spec)
                    replaced = True
        for dependency_table in config.poetry_dependency_tables:
            table = nested_table(document, *dependency_table.keys)
            for name in dependency_table.names:
                position += 1
                if (new_value := replace(position, name)) is not None:
                    replace_value(table, name, new_value)
                    replaced = True
        return _Rewrite(self.with_toml(contents, dumps(document)), config) if replaced else None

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

        return contents if (rewrite := self._replaced_specs(contents, new_spec)) is None else rewrite.text

    def with_locked_requirements(self, contents: str, bounds: Mapping[Declaration, str]) -> str:
        """Return the contents with the requirement of each declaration narrowed by the specifier `bounds` holds for it.

        An exact pin is relaxed from `==version` to `>=version` first. The name, the extras, and the environment marker
        stay, spelled the way `packaging` spells a requirement.
        """
        by_position = {declaration.position: declaration for declaration in bounds}

        def new_spec(position: _DeclarationPosition, spec: str) -> str | None:
            if (declaration := by_position.get(position)) is None:
                return None
            requirement = Requirement(spec)
            if current_version := declaration.current_version:
                requirement.specifier = SpecifierSet(f">={current_version}")
            requirement.specifier &= SpecifierSet(bounds[declaration])
            return str(requirement)

        return contents if (rewrite := self._replaced_specs(contents, new_spec)) is None else rewrite.text


def _placeholder(position: _DeclarationPosition) -> str:
    """Return the text put in a spec's place to find the line declaring it, distinct from every other spec's.

    The position is wrapped rather than appended, so one placeholder is never the start of another.
    """
    return f"update-time-spec-{position}-update-time-spec"


def _requirement(spec: str) -> Requirement | None:
    """Return the requirement the spec declares, or None when the spec does not parse as one."""
    try:
        return Requirement(spec)
    except InvalidRequirement:
        return None


@dataclass(frozen=True, kw_only=True)
class Declaration(Reference):
    """A dependency a file declares, and where the file says its release comes from.

    `sourced` says the file names a source of its own for this dependency, in uv's `[tool.uv] sources` table or in
    Poetry's own table, so the manager resolves it from a path, a workspace member, a git repository, a URL, or an
    index of its own. `direct_url` says the declaration points at a URL or a git repository rather than at a release.
    `build_requirement` says the declaration sits in the `[build-system] requires` array, which no package manager
    locks. `environment_marker` is the condition after the `;`, such as `python_version < "3.13"`, or the empty string
    where the declaration has none.

    `position` says which spec of the file this declaration is, counting from one. `poetry_table` says the declaration
    sits in one of Poetry's own dependency tables, which Update-time reads the name of the package from alone.
    """

    sourced: bool
    direct_url: bool
    build_requirement: bool
    environment_marker: str
    position: _DeclarationPosition
    poetry_table: bool = False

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


class _Rewrite(NamedTuple):
    """The file's text with specs replaced, and the config of the TOML whose specs were replaced."""

    text: str
    config: PyprojectConfig


def _rewritten_spec(spec: str, declaration: Declaration, new_version: VersionString) -> str:
    """Return the spec with the version the declaration pins exactly replaced by the new version.

    A declaration pinning no exact version has none to replace, so its spec comes back as it was. Only the version is
    replaced, so whatever the declaration spells around it stays as it is.
    """
    if not (current := declaration.current_version):
        return spec
    return re.sub(rf"(==\s*){re.escape(current)}", lambda match: match[1] + new_version, spec, count=1)


def locked_declarations(declarations: Iterable[Declaration]) -> list[Declaration]:
    """Return the declarations a manager locks at a release: those pointing at one, less the build requirements."""
    return [
        declaration for declaration in declarations_naming_a_release(declarations) if not declaration.build_requirement
    ]


def declarations_naming_a_release(declarations: Iterable[Declaration]) -> list[Declaration]:
    """Return the declarations that point at a release of the package they name."""
    return [declaration for declaration in declarations if declaration.names_a_release]
