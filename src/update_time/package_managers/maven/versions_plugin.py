"""The versions plugin's goals, options, and rule sets, the pom settings winning over them, and a run's outcome."""

import re
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Self, cast
lazy from collections.abc import Generator
lazy from pathlib import Path

from update_time.domain.bound import BLOCK_ALL_UPDATES, NO_BOUND
from update_time.domain.dependency import DependencyVersion, PinnedDependency
from update_time.domain.name import DependencyName, maven_coordinates
from update_time.domain.reference import Reference
from update_time.io.file import temporary_file
from update_time.io.log import Logger, get_logger
from update_time.manifests.pom_xml import (
    Declaration,
    PluginSetting,
    is_resolved,
    plugin_settings,
)
from update_time.primitives.iterables import unique
from update_time.sources import maven_central
lazy from update_time.domain.version import VersionString
lazy from update_time.formats.xml import XmlElement

from .plugins import VERSIONS_ARTEFACT, VERSIONS_PLUGIN
from .version_range import maven_range

_LOG: Final[Logger] = get_logger("pom.xml")

# Numbers separated by dots, such as the `2.4.0` a version starts with. The versions plugin reads the patterns built
# from it as Java regexes. Python's `\d` matches any Unicode digit and Java's matches 0 to 9 alone, so `[0-9]` keeps
# both reading these patterns the same, where `update_time.domain.version.VERSION_NUMBERS` would not.
_NUMBER: Final[str] = r"[0-9]+(\.[0-9]+)*"

# The qualifier of a pre-release. Maven reads an `a`, `b`, or `m` followed directly by a number as `alpha`, `beta`,
# or `milestone`: https://maven.apache.org/pom.html#version-order-specification. The number after a qualifier can have
# dots in it, such as the `180830.0359` of `2.4.0-b180830.0359`.
_PRE_RELEASE_QUALIFIER: Final[str] = rf"[-.](alpha|beta|milestone|rc|cr|m|pre|preview|[ab][0-9])[-.]?({_NUMBER})?"

# The versions no goal may adopt. The versions plugin reads every version but a snapshot as a release, so both of
# its goals adopt a pre-release otherwise. The pattern must match a whole version string.
_PRE_RELEASES: Final[str] = f"(?i).*{_PRE_RELEASE_QUALIFIER}"

# The suffix Maven marks a snapshot with.
_SNAPSHOT: Final[str] = "-SNAPSHOT"

# The date of a build, such as the `v20250814` of `9.4.58.v20250814`. The date can have the time after it, such as the
# `-1726` of `3.10.0.v20140604-1726`.
_BUILD_DATE: Final[str] = r"v[0-9]{8}(-[0-9]{4})?"

# What follows the number of a plain release: nothing, a qualifier Maven reads as the release itself, such as the
# `.Final` of `4.2.19.Final`, or the date of the build. A service pack, such as the `.SP2` of `5.1.1.SP2`, and a
# revision, such as the `-1` of the WebJar `3.3.7-1`, leave the release plain too.
_PLAIN_RELEASE_QUALIFIER: Final[str] = rf"(?i:[-.](ga|final|release|sp[0-9]*|{_BUILD_DATE})|-[0-9]+)?"

# The versions plugin's goals take these options. `generateBackupPoms` stops the versions plugin writing a backup pom
# beside the one it rewrites. `processPlugins` has `use-latest-releases` advance plugins, which it leaves alone
# otherwise.
_VERSIONS_OPTIONS: Final[tuple[str, ...]] = (
    "-DgenerateBackupPoms=false",
    "-DprocessPlugins=true",
    f"-Dmaven.version.ignore={_PRE_RELEASES}",
)

# `use-latest-releases` advances the version in the `<version>` element of a dependency or plugin, `update-properties`
# the property a `<version>` element names.
VERSIONS_GOALS: Final[tuple[str, ...]] = (
    f"{VERSIONS_PLUGIN}:use-latest-releases",
    f"{VERSIONS_PLUGIN}:update-properties",
)

# `use-latest-releases` reports in this line that it skipped a release of a plugin, and why. An example of a reason is
# that the release requires a newer Maven than the project does.
_SKIPPED_RELEASE: Final[re.Pattern[str]] = re.compile(
    r"""
    Not\ updating\ (?P<plugin>[^:\s]+:[^:\s]+)  # the plugin's group and artifact
    :\S+                                        # its type and the version it is on
    \ to\ (?P<version>\S+)                      # the release skipped
    :\ (?P<reason>.+)                           # Maven's reason
    """,
    re.VERBOSE,
)


@contextmanager
def versions_options(declarations: list[Declaration]) -> Generator[tuple[str, ...]]:
    """Yield the options the versions plugin's goals take, naming a rule set where anything is held back.

    `update-properties` advances a property wherever in the reactor it is declared or named. So a run over a module
    advances its parent's properties, and a run over the parent advances the properties only its modules name. The
    options limit the goal to the properties the declarations name, which the rule set covers. With an empty list, the
    goal does not advance any property.
    """
    properties = unique(filter(None, (declaration.version_property for declaration in declarations)))
    options = (*_VERSIONS_OPTIONS, f"-DincludeProperties={','.join(properties)}")
    rules = _rules(declarations)
    if not rules:
        yield options
        return
    # The rule set the versions plugin reads, which holds a rule per artefact. The plugin filters releases neither by
    # age nor by variant, so the rule set names the versions it may not adopt. Both of its goals honour it, beside the
    # pre-release pattern above rather than instead of it.
    rule_set = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ruleset xmlns="http://mojo.codehaus.org/versions-maven-plugin/rule/2.0.0">\n'
        "  <rules>\n{rules}  </rules>\n"
        "</ruleset>\n"
    )
    with temporary_file(".xml", rule_set.format(rules="".join(map(str, rules)))) as path:
        yield (*options, f"-Dmaven.version.rules={path.as_uri()}")


def _rules(declarations: list[Declaration]) -> list[_Rule]:
    """Return a rule per artefact whose versions anything holds back.

    An artefact several declarations name gets one rule. The rule holds back what each of their markers holds back, and
    keeps the artefact on any of their variants.
    """
    declarations_by_artefact: dict[DependencyName, list[Declaration]] = {}
    for declaration in declarations:
        declarations_by_artefact.setdefault(declaration.dependency, []).append(declaration)
    declared = (
        _DeclaredArtefact(artefact=artefact, declarations=tuple(declarations_of_artefact))
        for artefact, declarations_of_artefact in declarations_by_artefact.items()
    )
    return [rule for artefact in declared if (rule := artefact.rule()) is not None]


@dataclass(frozen=True, slots=True, kw_only=True)
class _DeclaredArtefact:
    """An artefact, with the declarations naming it."""

    artefact: DependencyName
    declarations: tuple[Declaration, ...]

    def rule(self) -> _Rule | None:
        """Return the rule holding back what the markers, the variants, and the cooldown do, or None where none does.

        A marker that holds every version back does not have a range, and leaves the repository unasked.
        """
        held_back_ranges = [
            held_back for declaration in self.declarations if (held_back := range_held_back(declaration)) != ""
        ]
        if None in held_back_ranges:
            return _Rule(artefact=self.artefact, ignored=(_EVERY_VERSION,))
        ranges = (
            _IgnoredVersion(text=held_back, matching=_Matching.RANGE)
            for held_back in cast("list[str]", held_back_ranges)  # None is ruled out above
        )
        ignored = unique((*ranges, *self._variant_versions(), *self._cooldown_versions()))
        return _Rule(artefact=self.artefact, ignored=tuple(ignored)) if ignored else None

    def _variant_versions(self) -> tuple[_IgnoredVersion, ...]:
        """Return the ignored version matching every version on a variant none of the declarations is on, if any."""
        other_variants = _other_variants(*(declaration.current_version for declaration in self.declarations))
        return (_IgnoredVersion(text=other_variants, matching=_Matching.REGEX),) if other_variants else ()

    def _cooldown_versions(self) -> tuple[_IgnoredVersion, ...]:
        """Return an ignored version for each of the artefact's versions published inside the cooldown.

        The repository is not asked at all for a cooldown that holds nothing back.
        """
        if self.cooldown_days <= 0:
            return ()
        versions = maven_central.versions_held_back(self.artefact, self.cooldown_days)
        return tuple(_IgnoredVersion(text=version) for version in versions)

    @property
    def cooldown_days(self) -> int:
        """Return the longest cooldown among the declarations."""
        return max(declaration.cooldown_days for declaration in self.declarations)


def range_held_back(declaration: Declaration) -> str | None:
    """Return the Maven range of the versions the declaration's marker holds back, or None where it holds every one.

    The range is empty where the marker does not hold any version back. Where the rule set cannot express a bound,
    the marker holds every version back, so Maven never crosses the bound.
    """
    if (bound := declaration.bound_in_force) == BLOCK_ALL_UPDATES:
        return None
    return "" if bound == NO_BOUND else maven_range(bound, declaration.current_version)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Rule:
    """A rule of the rule set: the versions of the artefact that the versions plugin may not adopt."""

    artefact: DependencyName
    ignored: tuple[_IgnoredVersion, ...]

    def __str__(self) -> str:
        """Return the rule as the rule set spells it."""
        group_id, artifact_id = maven_coordinates(self.artefact)
        ignored = "".join(f"        {ignored_version}\n" for ignored_version in self.ignored)
        return (
            f'    <rule groupId="{group_id}" artifactId="{artifact_id}">\n'
            f"      <ignoreVersions>\n{ignored}      </ignoreVersions>\n"
            "    </rule>\n"
        )


def _other_variants(*versions: VersionString) -> str:
    """Return the pattern matching every version on a variant none of the versions is on.

    The pattern is empty where any of the versions does not start with a number. Such a version does not name a variant.
    """
    if not all(re.prefixmatch(_NUMBER, version) for version in versions):
        return ""
    same_variants = "|".join(unique(map(_variant_pattern, versions)))
    return f"(?!{_NUMBER}({same_variants})$).*"


def _variant_pattern(version: VersionString) -> str:
    """Return the pattern matching the variant of the version, such as the `-jdk5` of `1.18.14-jdk5`."""
    # A snapshot and a pre-release are on the variant of their release. A qualifier running on into a letter is the
    # start of a variant, such as the `-m` of `-mysql`.
    variant = re.sub(rf"(?i)^{_NUMBER}({_PRE_RELEASE_QUALIFIER}(?![a-z]))?", "", version.removesuffix(_SNAPSHOT))
    # `re.escape` leaves letters, digits, and underscores alone, and Java reads a backslash before any other character
    # as that character itself, so the versions plugin reads the escaped variant literally.
    return _PLAIN_RELEASE_QUALIFIER if re.fullmatch(_PLAIN_RELEASE_QUALIFIER, variant) else re.escape(variant)


class _Matching(StrEnum):
    """How the versions plugin reads the text of an ignored version: as a version, a pattern, or a range."""

    EXACT = ""  # Without a `type` attribute, so a version is never read as a pattern
    REGEX = "regex"
    RANGE = "range"


@dataclass(frozen=True, slots=True, kw_only=True)
class _IgnoredVersion:
    """What a rule keeps the versions plugin from adopting: a version, a pattern of versions, or a range of them."""

    text: str
    matching: _Matching = _Matching.EXACT

    def __str__(self) -> str:
        """Return the ignored version as the rule set spells it."""
        type_attribute = f' type="{self.matching}"' if self.matching else ""
        return f"<ignoreVersion{type_attribute}>{self.text}</ignoreVersion>"


# The ignored version matching every version, which holds an artefact's update back whatever the repository offers.
_EVERY_VERSION: Final[_IgnoredVersion] = _IgnoredVersion(text=".*", matching=_Matching.REGEX)


class OverrideConsequence(StrEnum):
    """What changes once a pom overrides an option of the versions plugin that Update-time sets or relies on."""

    RULES = (
        "Maven may adopt versions of another variant, versions inside the cooldown, and versions a marker holds back"
    )
    PRE_RELEASES = "Maven may adopt pre-releases"
    PROPERTIES = "Maven may advance properties that the rule set Update-time passes does not cover"
    BACKUP_POMS = "Maven leaves a pom.xml.versionsBackup beside each pom it rewrites"
    SNAPSHOTS = "Maven may advance a property to a snapshot"
    PARENT = "Maven may update the version of the parent pom, which neither the cooldown nor a marker holds back"
    PLUGINS = "Maven does not update a plugin whose version element holds a version"


# The settings of the versions plugin's configuration that win over an option Update-time sets or relies on, and the
# consequence. A rules URI or a rule set replaces the rule set, ignored versions the pre-release pattern, and included
# properties the properties the declarations name. Generating backup poms, allowing snapshots, and processing the parent
# switch on what Update-time keeps off, and processing plugins can switch off what Update-time switches on.
_OVERRIDING_SETTINGS: Final[frozendict[str, OverrideConsequence]] = frozendict(
    {
        "rulesUri": OverrideConsequence.RULES,
        "ruleSet": OverrideConsequence.RULES,
        "ignoredVersions": OverrideConsequence.PRE_RELEASES,
        "includeProperties": OverrideConsequence.PROPERTIES,
        "generateBackupPoms": OverrideConsequence.BACKUP_POMS,
        "allowSnapshots": OverrideConsequence.SNAPSHOTS,
        "processParent": OverrideConsequence.PARENT,
        "processPlugins": OverrideConsequence.PLUGINS,
    }
)

# An empty setting takes the value of the property Update-time passes. A rule set does not have a property, so an
# empty one is a rule set without rules, which still replaces the rule set Update-time passes.
_OVERRIDING_WHEN_EMPTY: Final[tuple[str, ...]] = ("ruleSet",)


@dataclass(frozen=True, slots=True)
class OverridingSettings:
    """The settings of a pom's versions plugin configuration that win over Update-time, by name."""

    settings: frozendict[str, PluginSetting]

    @classmethod
    def of(cls, effective_pom: XmlElement | None) -> Self:
        """Return the settings of the effective pom's versions plugin configuration that win over Update-time."""
        settings = {} if effective_pom is None else plugin_settings(effective_pom, VERSIONS_ARTEFACT)
        return cls(
            frozendict(
                (name, setting)
                for name, setting in settings.items()
                if name in _OVERRIDING_SETTINGS and _overrides_the_option(name, setting)
            )
        )

    @property
    def names_rules_of_its_own(self) -> bool:
        """Return whether the pom names rules that replace Update-time's rule set."""
        return self._has_consequence(OverrideConsequence.RULES)

    def _has_consequence(self, consequence: OverrideConsequence) -> bool:
        """Return whether any of the settings has the consequence."""
        return any(_OVERRIDING_SETTINGS[name] == consequence for name in self.settings)

    @property
    def switches_plugin_updates_off(self) -> bool:
        """Return whether the pom keeps Maven from updating the plugins whose `<version>` element holds a version."""
        return self._has_consequence(OverrideConsequence.PLUGINS)

    def report(self, pom_xml: Path) -> None:
        """Report each setting, with what changes now that it wins over Update-time."""
        for name, setting in self.settings.items():
            consequence, set_at = _OVERRIDING_SETTINGS[name], setting.set_at
            _LOG.option_overridden_by_the_pom(pom_xml, name, consequence, set_at.pom_name, set_at.line)


def _overrides_the_option(name: str, setting: PluginSetting) -> bool:
    """Return whether the setting of that name wins over Update-time."""
    switched_on = setting.text.lower() == "true"  # Maven reads every other value as switched off.
    if name in ("generateBackupPoms", "allowSnapshots", "processParent"):
        return switched_on
    if name == "processPlugins" and switched_on:
        return False
    return name in _OVERRIDING_WHEN_EMPTY or not setting.is_empty


def report_skipped_releases(pom_xml: Path, output: str) -> None:
    """Report each plugin release that Maven's output says it skipped, with Maven's reason."""
    for skipped in _SKIPPED_RELEASE.finditer(output):
        _LOG.plugin_release_skipped(pom_xml, skipped["plugin"], skipped["version"], skipped["reason"])


def report_new_versions(before: list[Declaration], after: list[Declaration], resolved: list[Declaration]) -> None:
    """Report each dependency and plugin whose version differs between the two readings, with its changes and date.

    The name is the one the effective pom gives the declaration, where it resolves one. Two declarations of one
    artefact naming one property read the same in each reading, so they are reported once. The new version of an
    artefact Maven Central does not serve goes unreported, where a served artefact names its property too.
    """
    updates = [
        _Update(old=old, new=new, effective=effective)
        for old, new, effective in unique(zip(before, after, resolved, strict=True))
        if old.current_version != new.current_version
    ]
    unreportable = _unreportable_updates(updates)
    for update in updates:
        reference, new = update.reference, update.new
        if update in unreportable:
            _LOG.new_version_not_reported(reference, new.version_property, new.current_version)
            continue
        _LOG.new_version(reference, update.new_version())


@dataclass(frozen=True, slots=True, kw_only=True)
class _Update:
    """A declaration Maven updated, as the pom held it before and after the update and as the effective pom lists it."""

    old: Declaration
    new: Declaration
    effective: Declaration

    @property
    def reference(self) -> Reference:
        """Return the reference at the version it had, named as the effective pom names it."""
        return Reference(self.effective.dependency, self.old.current_version, self.new.location)

    @property
    def is_resolvable(self) -> bool:
        """Return whether the effective pom names the artefact whole, so a repository can be asked about it."""
        return is_resolved(self.effective.dependency)

    def new_version(self) -> DependencyVersion:
        """Return the version Maven moved to, with its changes and publication date where the coordinates resolve."""
        artefact, version = self.effective.dependency, self.new.current_version
        if not self.effective.is_fully_resolved:
            return DependencyVersion(version)
        return maven_central.SOURCE.dependency_version(PinnedDependency(artefact, version))


def _unreportable_updates(updates: list[_Update]) -> list[_Update]:
    """Return the updates of an artefact Maven Central does not serve, whose property a served artefact names too.

    Maven moves a property to a version that every artefact naming it has, so the move says nothing about an artefact
    whose versions Maven does not find.
    """
    candidates = [update for update in updates if update.new.version_property and update.is_resolvable]
    artefacts = {update.effective.dependency for update in candidates}
    off_central = {artefact for artefact in artefacts if not maven_central.serves(artefact)}
    properties_on_central = {
        update.new.version_property for update in candidates if update.effective.dependency not in off_central
    }
    return [
        update
        for update in candidates
        if update.effective.dependency in off_central and update.new.version_property in properties_on_central
    ]
