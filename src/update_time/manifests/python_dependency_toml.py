"""Read and rewrite the dependencies a file declares in TOML: a pyproject.toml, or PEP 723 inline script metadata.

The dependency TOML sits in the whole file or in the script's block, which the file's class says, so reading and
rewriting the dependencies works alike for both kinds of file. Formatting, comments, and quoting are preserved.
"""

from dataclasses import dataclass, replace
lazy from collections.abc import Callable, Iterable, Mapping
lazy from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement

from update_time.domain.marker_parser import parse_marker
from update_time.domain.name import DependencyName, normalized_python_name
from update_time.domain.reference import Reference
from update_time.domain.version import VersionString, is_valid, public_version
from update_time.formats.toml import (
    CommentedValue,
    Document,
    dumps,
    load_document,
    nested_values,
    parse_document,
    plain_table,
)
from update_time.io.file import read_text, write_text
from update_time.primitives.line import Line, located_lines
from update_time.primitives.location import Location
from update_time.primitives.text import line_number
lazy from update_time.domain.marker import Marker

from .dependency_spec import DependencySpec, array_specs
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

        A string spelled like a spec outside the places `specs` reads is not a declaration. A spec another declaration
        spells identically, and one TOML spells with an escape, are each located at their own line too. A spec that does
        not parse is left out, without shifting the positions of the declarations after it.
        """
        contents = self.text()
        if (parsed := self._parsed(contents)) is None:
            return []
        document, config = parsed
        specs = dict(enumerate(self.specs(document, config), start=1))
        for position, spec in specs.items():
            spec.put_placeholder(_placeholder(position))
        placed = self.with_toml(contents, dumps(document))
        requirements = {
            position: requirement
            for position, spec in specs.items()
            if (requirement := _requirement(spec.text)) is not None
        }
        names = {position: normalized_python_name(requirement.name) for position, requirement in requirements.items()}
        sourced = config.uv.sources | {name for position, name in names.items() if specs[position].sourced}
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
                sourced=names[position] in sourced,
                direct_url=bool(requirement.url) or specs[position].direct_url,
                build_requirement=specs[position].build_requirement,
                extra=specs[position].extra,
                group=specs[position].group,
                poetry_table=specs[position].poetry_table,
                has_environment_marker=bool(requirement.marker) or specs[position].has_environment_marker,
                lacks_single_constraint=specs[position].lacks_single_constraint,
                position=position,
                marker=_marker(lines, position, locations[position]),
            )
            for position, requirement in requirements.items()
        ]

    def _parsed(self, contents: str) -> tuple[Document, PyprojectConfig] | None:
        """Return the document and the config of the TOML, or None where it is not valid TOML or not well formed.

        The config is read from a copy of the document, so it stays the same when the document changes.
        """
        document = parse_document(self.toml(contents))
        if document is None or (config := from_table(plain_table(document))) is None:
            return None
        return document, config

    def specs(self, document: Document, config: PyprojectConfig) -> list[DependencySpec]:
        """Return the specs that declare the file's dependencies, in the order of their positions."""
        return array_specs(document, config)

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
        moved_pins = [
            declaration
            for declaration in versions
            if declaration.pins_a_version and versions[declaration] != declaration.current_version
        ]
        return self._with_replaced_specs(
            contents, moved_pins, lambda spec, pin: spec.with_version(pin.current_version, versions[pin])
        )

    def _with_replaced_specs(
        self,
        contents: str,
        declarations: Iterable[Declaration],
        new_spec: Callable[[DependencySpec, Declaration], str],
    ) -> str:
        """Return the contents with the spec of each declaration replaced by its new spec.

        A string spelled like a spec elsewhere in the file, and the comments, quoting, and whitespace around the specs,
        come back as they were. So does a file that is not valid TOML, or not well formed.
        """
        if (parsed := self._parsed(contents)) is None:
            return contents
        by_position = {declaration.position: declaration for declaration in declarations}
        document, config = parsed
        replaced = False
        for position, spec in enumerate(self.specs(document, config), start=1):
            if (declaration := by_position.get(position)) is not None and spec.string is not None:
                spec.string.replace(new_spec(spec, declaration))
                replaced = True
        return self.with_toml(contents, dumps(document)) if replaced else contents

    def with_locked_requirements(self, contents: str, bounds: Mapping[Declaration, str]) -> str:
        """Return the contents with the requirement of each declaration narrowed by the specifier `bounds` holds for it.

        An exact pin is relaxed from `==version` to `>=version` first. The label of a local version such as
        `2.1.0+cu118` goes, since PEP 440 does not allow one after `>=`. The name, the extras, and the environment
        marker stay, spelled the way `packaging` spells a requirement.
        """

        def new_spec(spec: DependencySpec, declaration: Declaration) -> str:
            minimum = f">={public_version(declaration.current_version)}" if declaration.pins_a_version else ""
            return spec.with_bound(minimum, bounds[declaration])

        return self._with_replaced_specs(contents, bounds, new_spec)

    def tool_table(self, *keys: str) -> dict[str, CommentedValue | None]:
        """Return each key of the `[tool]` table the nested keys lead to, with the value and the comment trailing it."""
        return nested_values(load_document(self.toml(self.text())), "tool", *keys)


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


def names_a_release(reference: Reference) -> bool:
    """Return whether the reference names a release, as each reference in a requirements file does."""
    return not isinstance(reference, Declaration) or reference.names_a_release


def declarations_naming_a_release(declarations: Iterable[Declaration]) -> list[Declaration]:
    """Return the declarations that point at a release of the package they name."""
    return [declaration for declaration in declarations if declaration.names_a_release]
