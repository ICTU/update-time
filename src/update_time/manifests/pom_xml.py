"""Read the dependencies, plugins, plugin settings, markers, properties, parent, and source repository of a pom.xml."""

import re
from dataclasses import dataclass, replace
from typing import Final, Self, cast, override
lazy from collections.abc import Mapping
lazy from pathlib import Path

from update_time.domain.dependency import PinnedDependency
from update_time.domain.name import DependencyName, maven_artefact, maven_coordinates
from update_time.domain.reference import Reference
from update_time.formats.parse_error import parse_error
from update_time.formats.xml import FORMAT, XmlDocument, XmlElement, parse_document
from update_time.io.file import File, read_bytes
from update_time.markers.parser import parse_marker
from update_time.primitives.line import Line
from update_time.primitives.location import Location
from update_time.primitives.path import normalized_path
lazy from update_time.domain.marker import Marker

# An element naming one of the pom's properties rather than holding its own value, such as `${spring.version}`.
_PROPERTY_REFERENCE: Final[re.Pattern[str]] = re.compile(r"\$\{(?P<name>[^}]+)\}")

# Maven's verbose effective pom writes an input location after each element: the pom and the line declaring it.
_INPUT_LOCATION: Final[re.Pattern[str]] = re.compile(r"(?P<pom>\S+), line (?P<line>\d+)")

# The elements that declare an artefact, keyed by tag. Each maps to the group Maven gives it where it names none.
# A dependency names its own group.
_ARTEFACT_ELEMENTS: Final[frozendict[str, str]] = frozendict({"dependency": "", "plugin": "org.apache.maven.plugins"})

# Maven's own prefix on an `<scm>` value: `scm:<provider>:` in front of the URL that provider reads.
_SCM_PREFIX: Final[re.Pattern[str]] = re.compile(r"^scm:[^:]+:")

# Update-time reads these children of `<scm>`, in this order, to find where the project's source lives.
_SCM_URL_TAGS: Final[tuple[str, ...]] = ("url", "connection", "developerConnection")

# The name of the file holding a pom.
_POM_XML: Final[str] = "pom.xml"

# The children that name an artefact and its version, in the order `groupId:artifactId` names them.
_COORDINATE_TAGS: Final[tuple[str, ...]] = ("groupId", "artifactId", "version")


def pom_name(path: Path) -> str:
    """Return the name Maven's input locations give the pom at the path, or an empty name where it cannot be read."""
    return "" if (pom := _read_pom(path)) is None else pom.name


def _read_pom(path: Path) -> Pom | None:
    """Return the project the pom at the path declares, or None where the file cannot be read or does not parse."""
    return None if (project := read_xml(path)) is None else Pom(project)


def read_xml(path: Path) -> XmlElement | None:
    """Return the root element of the file's XML, or None where the file cannot be read or does not parse."""
    return None if (pom := PomXml.readable(path)) is None else pom.document.root


@dataclass(frozen=True, slots=True, kw_only=True)
class PomXml(File):
    """A pom.xml and its XML document."""

    document: XmlDocument

    @override
    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the pom at the path, raising a `ValueError` where its XML does not parse."""
        if (document := parse_document(read_bytes(path))) is None:
            raise parse_error(FORMAT)
        return cls(path=path, document=document)

    def declarations(self, effective_pom: XmlElement | None = None) -> list[Declaration]:
        """Return a declaration of each dependency and plugin the pom declares.

        An element that does not name its artifact is left out, and so is a dependency that does not name its group. A
        plugin that does not name its group is in Maven's default plugin group. Maven's effective pom, where one is
        given, supplies the coordinates and the version the pom leaves to Maven to resolve.
        """
        pom = Pom(self.document.root)
        property_elements = pom.resolvable_elements
        effective_artefacts = pom.effective_artefacts(effective_pom)
        declared = (
            self._declaration(element, property_elements, effective_artefacts, default_group)
            for tag, default_group in _ARTEFACT_ELEMENTS.items()
            for element in pom.project.descendants(tag)
        )
        return [
            replace(declaration, marker=_marker(self.document.lines, declaration.location))
            for declaration in declared
            if declaration is not None
        ]

    def _declaration(
        self,
        element: XmlElement,
        property_elements: dict[str, XmlElement],
        effective_artefacts: _EffectiveArtefacts,
        default_group: str,
    ) -> Declaration | None:
        """Return the declaration of the element, or None where it leaves out its artifact or its group.

        A `<dependency>` and a `<plugin>` name their artefact alike, as `groupId:artifactId`, and version it alike. The
        coordinates and the version are the ones the effective pom gives the element, and the pom's own where the
        effective pom gives the element none. An element without a `<version>` is located at its own line.
        """
        group = element.child("groupId")
        artifact = element.child("artifactId")
        version = element.child("version")
        if artifact is None:
            return None
        group_name = default_group if group is None else _interpolated(group.text, property_elements)
        artifact_name = _interpolated(artifact.text, property_elements)
        if not group_name or not artifact_name:
            return None
        versioned_by = element if version is None else _element_holding(version, property_elements)
        own_version = "" if version is None else _interpolated(version.text, property_elements)
        effective = effective_artefacts.get(artifact)
        pinned = (
            effective.pinned if effective else PinnedDependency(maven_artefact(group_name, artifact_name), own_version)
        )
        managed_at = effective.version_managed_at if effective and version is None else _InputLocation()
        location = Location(self.path, versioned_by.line, versioned_by.column)
        versioned_by_its_pom = bool(own_version) and is_resolved(own_version)
        named_property = None if version is None else _PROPERTY_REFERENCE.fullmatch(version.text)
        return Declaration(
            pinned.name,
            pinned.version,
            location,
            version_managed_at=managed_at,
            version_property="" if named_property is None else named_property["name"],
            versioned_by_its_pom=versioned_by_its_pom,
            literal_plugin_version=versioned_by_its_pom and element.tag == "plugin" and versioned_by is version,
            resolved_by_effective_pom=effective is not None,
        )


def _marker(lines: list[str], location: Location) -> Marker:
    """Return the marker at the end of the line at the location.

    The line above is left out, because a pom's marker sits on the declaration's own line.
    """
    line_number = cast("int", location.line_number)  # A declaration is always located at a line.
    return parse_marker(Line(lines[line_number - 1], "", location))


def _interpolated(text: str, property_elements: dict[str, XmlElement]) -> str:
    """Return the text with each `${name}` it holds replaced by the text of the element declaring that property."""
    return _substituted(text, {name: element.text for name, element in property_elements.items()})


def _substituted(text: str, values: Mapping[str, str]) -> str:
    """Return the text with each `${name}` it holds replaced by the value of that name, where there is one."""
    return _PROPERTY_REFERENCE.sub(lambda reference: values.get(reference["name"], reference[0]), text)


def _element_holding(element: XmlElement, property_elements: dict[str, XmlElement]) -> XmlElement:
    """Return the element holding the value: the element itself, or the property it names.

    An element naming a property this pom does not declare, such as one a parent holds, stays as it is.
    """
    named_property = _PROPERTY_REFERENCE.fullmatch(element.text)
    if named_property is None:
        return element
    return property_elements.get(named_property["name"], element)


def is_resolved(value: str) -> bool:
    """Return whether the pom resolved every property the value names."""
    return not _PROPERTY_REFERENCE.search(value)


@dataclass(frozen=True, slots=True)
class Pom:
    """The project a pom declares: its properties, its coordinates, its parent, and where its source lives."""

    project: XmlElement  # The pom's `<project>` element

    @property
    def name(self) -> str:
        """Return the name Maven's input locations give the pom, or an empty name where the pom does not name itself.

        The name is the pom's `groupId:artifactId:version` as written. The pom may leave its group and its version to
        its `<parent>` element, but never its artifact.
        """
        if self.project.child("artifactId") is None:
            return ""
        parent_element = self.project.child("parent")
        parts = [_coordinate(self.project, tag) or _coordinate(parent_element, tag) for tag in _COORDINATE_TAGS]
        return ":".join(parts) if all(parts) else ""

    @property
    def modules(self) -> list[str]:
        """Return the path of each module the pom's own `<modules>` element lists, relative to the pom's directory.

        A profile's modules are left out, since they join the reactor only where Maven activates that profile.
        """
        listed = self.project.child("modules")
        return [] if listed is None else [module.text for module in listed.children]

    @property
    def parent(self) -> PinnedDependency | None:
        """Return the artefact and version the pom's `<parent>` element names in full, or None where it does not."""
        element = self.project.child("parent")
        group_id, artifact_id, version = (_coordinate(element, tag) for tag in _COORDINATE_TAGS)
        pinned = PinnedDependency(maven_artefact(group_id, artifact_id), version)
        return pinned if _fully_resolved(pinned) else None

    def source_urls(self, artefact: DependencyName) -> list[str]:
        """Return the URLs that may name where the artefact's source lives, the `<scm>` URLs first.

        The project's own `<url>` comes after them, because a module's `<url>` may name its umbrella project. Each URL
        has the pom's properties and the artefact's coordinates filled in, as in
        `https://github.com/${org}/${artifactId}`.
        """
        urls = self.scm_urls
        project_url = self.project.child("url")
        named = urls if project_url is None else [*urls, project_url.text]
        values = self.property_values | _coordinate_values(artefact)
        return [_substituted(url, values) for url in named]

    @property
    def scm_urls(self) -> list[str]:
        """Return the URLs the pom's `<scm>` element names.

        Each loses the `scm:<provider>:` prefix Maven writes in front of it, leaving the URL that provider reads.
        """
        scm = self.project.child("scm")
        named = [] if scm is None else [scm.child(tag) for tag in _SCM_URL_TAGS]
        return [_SCM_PREFIX.sub("", url.text) for url in named if url is not None]

    @property
    def property_values(self) -> dict[str, str]:
        """Return the value of each property the pom holds, keyed by name."""
        return {name: element.text for name, element in self.property_elements.items()}

    @property
    def property_elements(self) -> dict[str, XmlElement]:
        """Return the element declaring each property the pom holds, keyed by name, the project's own winning.

        A profile declares properties of its own, and whether that profile is active is Maven's to decide, so a name
        the project itself declares wins over a profile's.
        """
        sections = self.project.descendants("properties")
        anywhere = {element.tag: element for section in sections for element in section.children}
        own = self.project.child("properties")
        return anywhere | ({element.tag: element for element in own.children} if own else {})

    def effective_artefacts(self, effective_pom: XmlElement | None) -> _EffectiveArtefacts:
        """Return the coordinates and version of each artefact the pom declares, and where that version is managed.

        The effective pom gives all three. Maven lists a profile it does not activate as the pom writes it, so an entry
        there may lack a version. Such an entry takes the version that the profile's management section lists for the
        artefact, else the project's, as it would on activation.
        """
        if effective_pom is None:
            return _EffectiveArtefacts(artefacts={}, property_elements={})
        effective_pom_name = _effective_pom_name(effective_pom)
        property_elements = self.resolvable_elements
        effective_property_elements = Pom(effective_pom).resolvable_elements
        own_versions = self.own_versions(effective_property_elements)
        management = _management(effective_pom)
        profile_management = _profile_management(effective_pom, management)
        entries = (
            (tag, entry, default_group)
            for tag, default_group in _ARTEFACT_ELEMENTS.items()
            for entry in effective_pom.descendants(tag)
        )
        artefacts = {}
        for tag, entry, default_group in entries:
            artifact = entry.child("artifactId")
            if _input_location(artifact).pom_name != effective_pom_name or artifact is None:
                continue  # Another pom, such as the parent, declares the entry, or the entry does not name an artifact.
            name = _entry_artefact(entry, default_group)
            artifact_at_line = _artifact_at_line(entry)
            entry_management = profile_management.get(artifact_at_line, management)
            if (version := entry.child("version") or entry_management.get((tag, name))) is not None:
                version_location = _input_location(version)
                artifact_at_version_line = _ArtifactAtLine(artifact=artifact.text, line=version_location.line)
                own_element = (
                    own_versions.get(artifact_at_version_line)
                    if version_location.pom_name == effective_pom_name
                    else None
                )
                pin = PinnedDependency(name, _version_as_left(version, own_element, property_elements))
                artefacts[artifact_at_line] = _EffectiveArtefact(pinned=pin, version_managed_at=version_location)
        return _EffectiveArtefacts(artefacts=artefacts, property_elements=effective_property_elements)

    @property
    def resolvable_elements(self) -> dict[str, XmlElement]:
        """Return the element each `${name}` the pom resolves itself names: its properties and its own coordinates."""
        own_coordinates = {
            f"project.{tag}": element for tag in _COORDINATE_TAGS if (element := self.project.child(tag)) is not None
        }
        return self.property_elements | own_coordinates

    def own_versions(self, property_elements: dict[str, XmlElement]) -> dict[_ArtifactAtLine, XmlElement]:
        """Return the `<version>` element of each dependency and plugin declaring one, keyed by where it sits."""
        return {
            _ArtifactAtLine(artifact=_interpolated(artifact.text, property_elements), line=version.line): version
            for tag in _ARTEFACT_ELEMENTS
            for element in self.project.descendants(tag)
            if (artifact := element.child("artifactId")) is not None
            and (version := element.child("version")) is not None
        }


def _coordinate(element: XmlElement | None, tag: str) -> str:
    """Return the text of the element's child with the tag, or an empty text where either is missing."""
    child = None if element is None else element.child(tag)
    return "" if child is None else child.text


def _fully_resolved(pinned: PinnedDependency) -> bool:
    """Return whether the pom named the pinned dependency whole: its group, its artifact, and its version.

    A part that still names a property, such as `${spring.version}`, counts as unnamed.
    """
    group_id, artifact_id = maven_coordinates(pinned.name)
    return all(part and is_resolved(part) for part in (group_id, artifact_id, pinned.version))


def _coordinate_values(artefact: DependencyName) -> dict[str, str]:
    """Return the artefact's group and artifact, keyed by each name a pom refers to them by."""
    group_id, artifact_id = maven_coordinates(artefact)
    values = {"groupId": group_id, "artifactId": artifact_id}
    return values | {f"project.{name}": value for name, value in values.items()}


@dataclass(frozen=True, slots=True, kw_only=True)
class _EffectiveArtefacts:
    """Holds the coordinates and version of each artefact the pom declares, and where that version is managed."""

    artefacts: Mapping[_ArtifactAtLine, _EffectiveArtefact]
    # The properties Maven resolved the pom with, the parent's included.
    property_elements: dict[str, XmlElement]

    def get(self, artifact: XmlElement) -> _EffectiveArtefact | None:
        """Return the coordinates and version of the artefact the `<artifactId>` declares, and where it is managed."""
        return self.artefacts.get(
            _ArtifactAtLine(artifact=_interpolated(artifact.text, self.property_elements), line=artifact.line)
        )


def _effective_pom_name(effective_pom: XmlElement) -> str:
    """Return the name the effective pom's input locations give the scanned pom, or an empty name where they give none.

    A project never inherits its own `<artifactId>`, so the input location of that element names the scanned pom.
    """
    return _input_location(effective_pom.child("artifactId")).pom_name


def _management(element: XmlElement) -> _Management:
    """Return the management of the effective pom, or of one of its profiles: each `<version>` its sections list.

    A profile's entry without a version leaves the version to the effective pom's entry.
    """
    build = element.child("build")
    sections = {
        "dependency": element.child("dependencyManagement"),
        "plugin": build and build.child("pluginManagement"),
    }
    return {
        (tag, _entry_artefact(entry, _ARTEFACT_ELEMENTS[tag])): version
        for tag, section in sections.items()
        if section is not None
        for entry in section.descendants(tag)
        if (version := entry.child("version")) is not None
    }


def _profile_management(effective_pom: XmlElement, management: _Management) -> dict[_ArtifactAtLine, _Management]:
    """Return the management each profile's entries take, keyed by where each entry's `<artifactId>` sits.

    A profile's own management wins over the effective pom's.
    """
    profiles = effective_pom.child("profiles")
    entry_management = {}
    for profile in () if profiles is None else profiles.children:
        own = _management(profile)
        for tag in _ARTEFACT_ELEMENTS:
            for entry in profile.descendants(tag):
                entry_management[_artifact_at_line(entry)] = management | own
    return entry_management


def _input_location(element: XmlElement | None) -> _InputLocation:
    """Return the input location Maven writes after the element."""
    input_location = _INPUT_LOCATION.fullmatch(element.comment) if element else None
    if input_location is None:
        return _InputLocation()
    return _InputLocation(pom_name=input_location["pom"], line=int(input_location["line"]))


def _entry_artefact(entry: XmlElement, default_group: str) -> DependencyName:
    """Return the artefact an entry of the effective pom names, in the default group where it names none."""
    return maven_artefact(_coordinate(entry, "groupId") or default_group, _coordinate(entry, "artifactId"))


def _artifact_at_line(entry: XmlElement) -> _ArtifactAtLine:
    """Return the `<artifactId>` of an entry of the effective pom, and the line its input location names."""
    return _ArtifactAtLine(
        artifact=_coordinate(entry, "artifactId"), line=_input_location(entry.child("artifactId")).line
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class _ArtifactAtLine:
    """An `<artifactId>` text and the line of that element or of its `<version>`, which an input location names.

    The line alone is not enough, since two dependencies can be declared on one line.
    """

    artifact: str
    line: int


def _version_as_left(
    version: XmlElement, own_element: XmlElement | None, property_elements: dict[str, XmlElement]
) -> str:
    """Return the version the pom's own `<version>` element holds, where there is one, else the effective pom's.

    The pom may have changed since Maven wrote the effective pom, so the pom's own value wins. A version naming a
    property only the parent declares keeps the effective pom's value.
    """
    held = None if own_element is None else _interpolated(own_element.text, property_elements)
    return held if held is not None and is_resolved(held) else version.text


@dataclass(frozen=True, slots=True, kw_only=True)
class _EffectiveArtefact:
    """What the effective pom gives a declaration: its coordinates, its version, and where that version is managed."""

    pinned: PinnedDependency
    version_managed_at: _InputLocation


def module_directories(path: Path) -> list[Path]:
    """Return the directory of each module the pom's own `<modules>` element lists."""
    pom = _read_pom(path)
    return [] if pom is None else [_module_directory(path.parent / module) for module in pom.modules]


def _module_directory(module: Path) -> Path:
    """Return the module's directory, whether the path names that directory or its pom, with each `..` collapsed."""
    normalized = normalized_path(module)
    return normalized.parent if normalized.name == _POM_XML else normalized


@dataclass(frozen=True, slots=True, kw_only=True)
class _InputLocation:
    """The pom and the line that Maven's verbose effective pom names after an element, or neither where it names none.

    The pom is named `groupId:artifactId:version`, as the pom writes its coordinates.
    """

    pom_name: str = ""
    line: int = 0


# The management sections list a `<version>` element per artefact. This keys each by the artefact's tag and name.
type _Management = dict[tuple[str, DependencyName], XmlElement]


def plugin_settings(effective_pom: XmlElement, plugin: DependencyName) -> dict[str, PluginSetting]:
    """Return each setting of the configuration Maven applies to the plugin's goals run from the command line."""
    entry = _plugin_entry(effective_pom, plugin)
    configuration = None if entry is None else _command_line_configuration(entry)
    settings = () if configuration is None else configuration.children
    return {
        setting.tag: PluginSetting(_first_input_location(setting), setting.text, not (setting.text or setting.children))
        for setting in settings
    }


def _plugin_entry(effective_pom: XmlElement, plugin: DependencyName) -> XmlElement | None:
    """Return the plugin's own entry in the effective pom, or else its managed entry, where it has either.

    The effective pom gives the own entry what the managed entry and the parents contribute, so Maven applies the own
    entry alone.
    """
    build = effective_pom.child("build")
    management = None if build is None else build.child("pluginManagement")
    sections = (
        None if build is None else build.child("plugins"),
        None if management is None else management.child("plugins"),
    )
    entries = (
        entry
        for section in sections
        if section is not None
        for entry in section.children
        if _entry_artefact(entry, _ARTEFACT_ELEMENTS["plugin"]) == plugin
    )
    return next(entries, None)


def _command_line_configuration(plugin: XmlElement) -> XmlElement | None:
    """Return the configuration Maven applies to the plugin's goals run from the command line, if any.

    That is the configuration of the plugin's execution for the command line where it has one, which the effective pom
    gives what the plugin's own configuration contributes, and the plugin's own configuration otherwise.
    """
    executions = plugin.child("executions")
    command_line = next(
        (
            execution
            for execution in (() if executions is None else executions.children)
            if _coordinate(execution, "id") == _COMMAND_LINE_EXECUTION
        ),
        None,
    )
    return (plugin if command_line is None else command_line).child("configuration")


@dataclass(frozen=True)
class PluginSetting:
    """Where a pom sets a setting of a plugin's configuration, and what the setting holds."""

    set_at: _InputLocation
    text: str
    is_empty: bool


def _first_input_location(element: XmlElement) -> _InputLocation:
    """Return the input location of the element, or else the first one Maven writes inside it.

    Maven locates an element holding a value, so an element holding others is located where the first of them is.
    """
    if (own := _input_location(element)).pom_name or not element.children:
        return own
    return _first_input_location(element.children[0])


# The execution whose configuration Maven applies to the goals run from the command line.
_COMMAND_LINE_EXECUTION: Final[str] = "default-cli"


def has_input_locations(effective_pom: XmlElement) -> bool:
    """Return whether the effective pom names the pom declaring each element, as Maven writes it when verbose."""
    return bool(_effective_pom_name(effective_pom))


def with_resolved_coordinates(declared: list[Declaration]) -> list[Declaration]:
    """Return the declarations whose coordinates resolve, since a repository serves nothing under the others."""
    return [declaration for declaration in declared if is_resolved(declaration.dependency)]


def without_versions_left_to(declared: list[Declaration], poms: Mapping[str, Path]) -> list[Declaration]:
    """Return the declarations, except those that leave their version to one of the poms."""
    managing_poms = {declaration.version_managed_at.pom_name for declaration in declared} & poms.keys()
    managed_versions = {pom: _managed_versions(poms[pom]) for pom in managing_poms}
    return [declaration for declaration in declared if not _left_to(declaration, managed_versions)]


def _managed_versions(path: Path) -> dict[_ArtifactAtLine, str]:
    """Return the versions the pom declares, keyed by where each sits and resolved with the pom's own properties."""
    pom = _read_pom(path)
    if pom is None:
        return {}
    property_elements = pom.resolvable_elements
    own_versions = pom.own_versions(property_elements)
    return {at: _interpolated(version.text, property_elements) for at, version in own_versions.items()}


def _left_to(declaration: Declaration, managed_versions: Mapping[str, dict[_ArtifactAtLine, str]]) -> bool:
    """Return whether one of the poms manages the declaration's version, and resolves it to that version itself.

    The versions differ where the declaring pom overrides a property that the managed version names.
    """
    managed_at = declaration.version_managed_at
    _, artifact = maven_coordinates(declaration.dependency)
    managed = managed_versions.get(managed_at.pom_name, {}).get(
        _ArtifactAtLine(artifact=artifact, line=managed_at.line)
    )
    return managed == declaration.current_version


def leaves_coordinates_unresolved(path: Path) -> bool:
    """Return whether the pom declares a dependency or plugin by a group or an artifact it does not resolve itself."""
    return not all(is_resolved(declaration.dependency) for declaration in _artefact_declarations(path))


def _artefact_declarations(path: Path, effective_pom: XmlElement | None = None) -> list[Declaration]:
    """Return the pom's declarations, or an empty list where it cannot be read or does not parse."""
    return [] if (pom := PomXml.readable(path)) is None else pom.declarations(effective_pom)


@dataclass(frozen=True, kw_only=True)
class Declaration(Reference):
    """A dependency or plugin a pom declares, its marker, and where the version the declaration leaves out is managed.

    The input location is empty where the declaration declares a version, or where the effective pom, if any, does not
    give it one. `versioned_by_its_pom` tells whether the declaring pom gives the version, in the `<version>` element
    or in one of its own properties. `literal_plugin_version` tells whether a plugin's `<version>` element holds the
    version itself. `version_property` names the property the `<version>` element names, if any.
    `resolved_by_effective_pom` tells whether the effective pom gives the declaration its coordinates and version.
    """

    version_managed_at: _InputLocation = _InputLocation()
    version_property: str = ""
    versioned_by_its_pom: bool = False
    literal_plugin_version: bool = False
    resolved_by_effective_pom: bool = False

    @property
    def is_fully_resolved(self) -> bool:
        """Return whether the pom names the declaration whole: its group, its artifact, and its version."""
        return _fully_resolved(self.pinned)

    @property
    def maven_updates_the_version(self) -> bool:
        """Return whether Maven updates the version the declaration gives."""
        return self.versioned_by_its_pom and not self.literal_plugin_version


def versioned_declarations(path: Path, effective_pom: XmlElement | None = None) -> list[Declaration]:
    """Return the declaration of each dependency and plugin whose version Maven updates.

    The effective pom, where one is given, supplies the coordinates.
    """
    declared = _artefact_declarations(path, effective_pom)
    return [
        declaration
        for declaration in declared
        if declaration.maven_updates_the_version and is_resolved(declaration.dependency)
    ]


def properties(path: Path) -> dict[str, str]:
    """Return the value of each property the pom at the path declares, or none where the pom cannot be read."""
    pom = _read_pom(path)
    return {} if pom is None else pom.property_values
