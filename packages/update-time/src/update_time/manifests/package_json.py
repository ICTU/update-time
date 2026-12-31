"""Read package.json files: their dependency entries, Node engine, package manager, and `update-time` field."""

import json
import re
from dataclasses import dataclass, replace
from typing import Final, Self, override
lazy from collections.abc import Iterable, Iterator
lazy from pathlib import Path

from update_time.domain.marker import Marker, Scope
from update_time.domain.marker_parser import parse_directives
from update_time.domain.reference import Reference
from update_time.formats.json import JSONObject, entry_offset, is_array, is_object, json_object, object_at
from update_time.io.file import File, read_text
from update_time.primitives.location import Location
from update_time.primitives.text import column, line_number
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString

from .npm_declaration import (
    CATALOG,
    NAMED_CATALOGS,
    CatalogEntry,
    Catalogs,
    Declaration,
    catalog_name,
    declaration,
    is_registry_spec,
)

# The dependency sections whose entries Update-time checks.
DEPENDENCY_SECTIONS: Final[tuple[str, ...]] = ("dependencies", "devDependencies", "optionalDependencies")

# A path of keys from the top of a package.json to an object in it, such as a dependency section.
type _KeyPath = tuple[str, ...]

# The paths of the dependency sections.
_DEPENDENCY_SECTION_PATHS: Final[tuple[_KeyPath, ...]] = tuple((section,) for section in DEPENDENCY_SECTIONS)

# A peer dependency states a range its consumer has to satisfy, so Update-time does not check it.
_PEER_SECTION: Final[str] = "peerDependencies"

# The dependency sections npm, pnpm, yarn, and bun install from.
_INSTALLED_SECTIONS: Final[tuple[str, ...]] = (*DEPENDENCY_SECTIONS, _PEER_SECTION)

# The field a package.json names its markers in. JSON has no comments, so a marker cannot sit beside the reference
# it steers, and npm keeps a field it does not know, so the file can carry one.
_MARKER_FIELD: Final[str] = "update-time"

# The innermost braces of a workspace pattern, and the choices between them.
_BRACES: Final[re.Pattern[str]] = re.compile(r"\{(?P<choices>[^{}]*)\}")

# The section a package.json declares the Node engine in, and the name it declares it under. Its marker is named
# the same way, in the file's `update-time` field.
_ENGINES: Final[str] = "engines"
NODE_ENGINE: Final[str] = "node"
# A Node engine that names a version rather than a range, such as `24.22.1`.
_ENGINE_VERSION: Final[str] = r"[\d\.]+"
NODE_ENGINE_REFERENCE: Final[re.Pattern[str]] = re.compile(
    rf'"(?P<dependency>{NODE_ENGINE})": "(?P<version>{_ENGINE_VERSION})"'
)


def package_json_workspace_root(directory: Path) -> Path:
    """Return the nearest ancestor whose package.json declares the directory a workspace member, else the directory."""
    return next(
        (
            ancestor
            for ancestor in directory.parents
            if (readable := PackageJson.readable(ancestor / "package.json")) is not None
            and readable.declares_member(directory)
        ),
        directory,
    )


@dataclass(frozen=True)
class PackageJson(File):
    """A package.json: its dependency entries, its Node engine, and the markers its `update-time` field names.

    The file is read once. Finding an entry reads its text and reading a value its parsed contents.
    """

    text: str
    contents: JSONObject

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the package.json at the path, raising a `ValueError` where its JSON is not an object."""
        text = read_text(path)
        return cls(path, text, json_object(text))

    def declares_a_node_engine(self) -> bool:
        """Return whether the package.json declares a Node engine."""
        engines = self.contents.get(_ENGINES)
        return is_object(engines) and NODE_ENGINE in engines

    def node_engine_range(self) -> str | None:
        """Return the range the Node engine declares, or None where the file lacks one.

        An engine naming a version is a range only where its marker holds the engine's update back.
        """
        engines = self.contents.get(_ENGINES)
        engine = engines.get(NODE_ENGINE) if is_object(engines) else None
        if not isinstance(engine, str):
            return None
        if re.fullmatch(_ENGINE_VERSION, engine) and not self.node_engine().marker.ignores(Scope.UPDATE):
            return None
        return engine

    def node_engine(self) -> Reference:
        """Return the reference to the entry declaring the Node engine, steered by the marker the package.json names.

        The engine is the entry the `engines` section declares under `node`. A `node` version another section
        declares — a Volta pin, a dependency of that name — is neither taken for the engine nor steered by the
        engine's marker.
        """
        return self._entry_reference((_ENGINES,), NODE_ENGINE)

    def _entry_reference(self, section: _KeyPath, name: DependencyName) -> Reference:
        """Return the reference to the entry declaring the name, steered by the marker the `update-time` field names."""
        return Reference(name, "", self._entry_location(*section, name), marker=_marker(self.contents, section, name))

    def _entry_location(self, *keys: str) -> Location:
        """Return the location of the entry that the keys name, down to the column.

        Where the file declares no such entry, it is located at the file rather than at a line guessed from elsewhere.
        """
        offset = entry_offset(self.text, *keys)
        if offset is None:
            return Location(self.path)
        return Location(self.path, line_number(self.text, offset), column(self.text, offset))

    def package_name(self) -> DependencyName | None:
        """Return the name of the package the package.json declares, or None where it declares none."""
        name = self.contents.get("name")
        return name if isinstance(name, str) else None

    def package_version(self) -> VersionString | None:
        """Return the version of the package the package.json declares, or None where it declares none."""
        version = self.contents.get("version")
        return version if isinstance(version, str) else None

    def declared_manager(self) -> str:
        """Return the name of the manager the corepack `packageManager` field names, or an empty string if none."""
        declared = self.contents.get("packageManager")
        return declared.split("@", maxsplit=1)[0] if isinstance(declared, str) else ""

    def declares_a_dependency(self) -> bool:
        """Return whether the package.json declares a dependency for its package manager to install."""
        return any(self.contents.get(section) for section in _INSTALLED_SECTIONS)

    def declares_workspaces(self) -> bool:
        """Return whether the package.json declares the members of a workspace."""
        return bool(self.workspace_patterns())

    def workspace_patterns(self) -> list[str]:
        """Return the glob patterns naming the workspace's members, in an array or in the `packages` of an object."""
        workspaces = self.contents.get("workspaces")
        patterns = workspaces.get("packages") if is_object(workspaces) else workspaces
        return [pattern for pattern in patterns if isinstance(pattern, str)] if is_array(patterns) else []

    def declares_member(self, directory: Path) -> bool:
        """Return whether the workspace this package.json declares has the directory as a member."""
        return _is_workspace_member(directory.relative_to(self.path.parent), self.workspace_patterns())

    def declarations(self) -> Iterator[Declaration]:
        """Yield a declaration for each entry of the dependency sections and the catalogs.

        Each declaration carries the exact version its entry pins, if any, and the marker the `update-time` field
        names for its entry.
        """
        yield from self._declarations(self._declaring_sections())

    def _declarations(self, sections: Iterable[_KeyPath]) -> Iterator[Declaration]:
        """Yield a declaration for each entry of the sections."""
        for section in sections:
            for name, spec in self._entries(section).items():
                location = self._entry_location(*section, name)
                yield declaration(name, spec, location, _marker(self.contents, section, name))

    def _entries(self, section: _KeyPath) -> JSONObject:
        """Return the entries of the section, or an empty object where a level of its path is not an object."""
        return object_at(self.contents, *section) or {}

    def _declaring_sections(self) -> Iterator[_KeyPath]:
        """Yield the path of each section whose entries are declarations: the dependency sections and the catalogs."""
        yield from _DEPENDENCY_SECTION_PATHS
        yield from (section for _catalog, section in self._catalogs())

    def _catalogs(self) -> Iterator[tuple[str, _KeyPath]]:
        """Yield the name of each catalog, empty for the unnamed one, and the path of its section.

        A named catalog is yielded where the file or its `update-time` field names it.
        """
        holder = self._catalog_holder()
        yield "", (*holder, CATALOG)
        named_catalogs = (*holder, NAMED_CATALOGS)
        declared = object_at(self.contents, *named_catalogs) or {}
        marked = _section_markers(self.contents, named_catalogs) or {}
        yield from ((catalog_name(name), (*named_catalogs, name)) for name in declared.keys() | marked.keys())

    def _catalog_holder(self) -> _KeyPath:
        """Return the path of the object holding the catalogs: `workspaces` where it holds one, else the top level."""
        # The object of a package.json that holds its catalogs where it holds a catalog at all. bun reads the top level
        # instead where this object holds neither.
        workspace_keys: _KeyPath = ("workspaces",)
        workspaces = object_at(self.contents, *workspace_keys) or {}
        return workspace_keys if CATALOG in workspaces or NAMED_CATALOGS in workspaces else ()

    def peer_pins(self) -> list[Declaration]:
        """Return a declaration for each peer dependency with an exact pin."""
        return [each for each in self._declarations([(_PEER_SECTION,)]) if each.current_version]

    def undeclared_references(self) -> Iterator[Reference]:
        """Yield a reference to each name the `update-time` field gives under a section that does not declare it.

        Each reference is located at the line in the field that names it.
        """
        for section in self._declaring_sections():
            entries = self._entries(section)
            for name in _section_markers(self.contents, section) or {}:
                if name not in entries:
                    location = self._entry_location(_MARKER_FIELD, *section, name)
                    yield Reference(name, "", location, marker=_marker(self.contents, section, name))

    def dependency_references(self, catalogs: Catalogs) -> dict[DependencyName, list[Reference]]:
        """Return a reference to each entry declaring a direct registry dependency, keyed by the name it declares.

        A name declared in several sections carries a reference per entry, so none of the lines it sits on is lost. A
        dependency that takes its version from a catalog is located at the catalog's entry. The reference names the
        registry package, which is the one an alias names.
        """
        references: dict[DependencyName, list[Reference]] = {}
        for dependency_declaration in self._declarations(_DEPENDENCY_SECTION_PATHS):
            if dependency_declaration.names_a_release:
                location: Location | None = dependency_declaration.location
            else:
                location = catalogs.location_of(dependency_declaration)
            if location is not None:
                reference = Reference(dependency_declaration.dependency, "", location)
                references.setdefault(dependency_declaration.declared_name, []).append(reference)
        return references

    def catalog_dependencies(self) -> list[CatalogEntry]:
        """Return the catalog entry each dependency that takes its version from a catalog takes it from."""
        return [
            CatalogEntry(declaration.catalog, declaration.dependency)
            for declaration in self._declarations(_DEPENDENCY_SECTION_PATHS)
            if declaration.catalog is not None
        ]

    def declared_ranges(self) -> dict[tuple[_KeyPath, DependencyName], Reference]:
        """Return a reference to the range each registry dependency declares, keyed by its section and name."""
        return {
            (section, name): Reference(name, spec, self._entry_location(*section, name))
            for section in _DEPENDENCY_SECTION_PATHS
            for name, spec in self._entries(section).items()
            if is_registry_spec(spec)
        }

    def catalogs(self) -> Catalogs:
        """Return the catalogs the package.json holds, without the entries whose range is not a string."""
        return Catalogs(
            {
                CatalogEntry(catalog, name): Reference(name, spec, self._entry_location(*section, name))
                for catalog, section in self._catalogs()
                for name, spec in self._entries(section).items()
                if isinstance(spec, str)
            }
        )


def _marker(contents: JSONObject, section: _KeyPath, name: DependencyName) -> Marker:
    """Return the marker the `update-time` field names for the reference, or an empty one where it names none.

    The field mirrors the file's sections, so `{"update-time": {"engines": {"node": "ignore[update]"}}}` steers the
    Node engine. Each value is a directive list, as a comment writes it after `# update-time:`. Where the field leaves
    a level out, the marker is empty. Where a level or a value has the wrong shape, the marker holds an invalid item.
    The marker is spelled as the JSON of the whole field.
    """
    references = _section_markers(contents, section)
    directives = references.get(name, "") if references is not None else None
    if not isinstance(directives, str):
        return Marker(invalid_items=(".".join((_MARKER_FIELD, *section, name)),), spelling=_field_spelling(contents))
    marker = parse_directives(directives)
    return replace(marker, spelling=_field_spelling(contents)) if marker.raw else marker


def _field_spelling(contents: JSONObject) -> str:
    """Return the `update-time` field as JSON, which spells each marker the field names."""
    return json.dumps(contents[_MARKER_FIELD], ensure_ascii=False)


def _is_workspace_member(member: Path, workspace_patterns: list[str]) -> bool:
    """Return whether the workspace's patterns name the folder, relative to the workspace root, as a member.

    A pattern that starts with `!` takes out the directories it matches, wherever it sits among the patterns. A pattern
    with braces, such as `packages/{a,b}`, stands for each of the choices between them. A pattern such as `packages/**`
    does not name the packages installed in a `node_modules`.
    """
    if "node_modules" in member.parts:
        return False
    patterns = [*_without_braces(pattern) for pattern in workspace_patterns]
    excluded = any(member.full_match(pattern.removeprefix("!")) for pattern in patterns if pattern.startswith("!"))
    return not excluded and any(member.full_match(pattern) for pattern in patterns if not pattern.startswith("!"))


def _without_braces(pattern: str) -> list[str]:
    """Return the patterns the braces in the pattern stand for, such as `a` and `b` for `{a,b}`, or else the pattern."""
    if (braces := _BRACES.search(pattern)) is None:
        return [pattern]
    head, tail = pattern[: braces.start()], pattern[braces.end() :]
    return [*_without_braces(head + choice + tail) for choice in braces["choices"].split(",")]


def _section_markers(contents: JSONObject, section: _KeyPath) -> JSONObject | None:
    """Return what the `update-time` field holds for the section, or None where a level on its path is not an object."""
    return object_at(contents, _MARKER_FIELD, *section)


def workspace_members(root: Path, workspace_patterns: list[str]) -> list[Path]:
    """Return the folders below the workspace root that the workspace's patterns name as members."""
    patterns = [*_without_braces(pattern) for pattern in workspace_patterns]
    folders = {*root.glob(pattern) for pattern in patterns if not pattern.startswith("!")}
    return [folder for folder in folders if _is_workspace_member(folder.relative_to(root), workspace_patterns)]
