"""The specs that declare Python dependencies in TOML, each rewritten in the syntax of the place that holds it."""

import re
from dataclasses import dataclass
from typing import override

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

from update_time.formats.toml import Document, DocumentString, array_strings, nested_string, replace_nested_value
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString

lazy from .pyproject_config import PoetryDependency, PyprojectConfig


@dataclass(frozen=True, kw_only=True)
class DependencySpec:
    """A spec that declares a dependency, with what its place in the file says about the dependency.

    `text` is the spec as PEP 508 spells it. `string` is the string of the document that a new spec replaces, or None
    where the document does not hold one.
    """

    text: str
    string: DocumentString | None
    build_requirement: bool = False
    extra: DependencyName | None = None
    group: DependencyName | None = None
    sourced: bool = False
    direct_url: bool = False
    has_environment_marker: bool = False
    poetry_table: bool = False
    lacks_single_constraint: bool = False

    def put_placeholder(self, placeholder: str) -> None:
        """Put the placeholder in the document, on the line that declares the dependency."""
        raise NotImplementedError

    def with_version(self, current: VersionString, new_version: VersionString) -> str:
        """Return the new spec, with the version the spec pins exactly replaced and the rest as it was."""
        raise NotImplementedError

    def with_bound(self, minimum: str, bound: str) -> str:
        """Return the new spec, narrowed by the bound, with the minimum in the place of a pin unless it is empty."""
        raise NotImplementedError


def array_specs(document: Document, config: PyprojectConfig) -> list[DependencySpec]:
    """Return the specs in the document's dependency arrays."""
    return [
        _ArraySpec(
            text=string.text,
            string=string,
            build_requirement=array in config.build_requirements,
            extra=array.extra,
            group=array.group,
        )
        for array in config.dependency_arrays
        for string in array_strings(document, *array.keys)
    ]


@dataclass(frozen=True, kw_only=True, slots=True)
class _ArraySpec(DependencySpec):
    """A spec in a dependency array, which PEP 508 spells."""

    string: DocumentString

    @override
    def put_placeholder(self, placeholder: str) -> None:
        """Put the placeholder in the place of the spec."""
        self.string.replace(placeholder)

    @override
    def with_version(self, current: VersionString, new_version: VersionString) -> str:
        """Return the spec with the version it pins exactly replaced, and whatever it spells around it as it was."""
        return re.sub(rf"(==\s*){re.escape(current)}", lambda match: match[1] + new_version, self.text, count=1)

    @override
    def with_bound(self, minimum: str, bound: str) -> str:
        """Return the spec narrowed by the bound, with the minimum in the place of its specifier unless it is empty."""
        requirement = Requirement(self.text)
        if minimum:
            requirement.specifier = SpecifierSet(minimum)
        requirement.specifier &= SpecifierSet(bound)
        return str(requirement)


def poetry_specs(document: Document, config: PyprojectConfig) -> list[DependencySpec]:
    """Return the specs in Poetry's own tables."""
    return [
        _PoetrySpec(
            text=dependency.spec,
            string=nested_string(document, *dependency.version_keys) if dependency.version_constraint else None,
            sourced=dependency.is_sourced,
            direct_url=dependency.is_direct_url,
            has_environment_marker=dependency.has_environment_marker,
            poetry_table=True,
            lacks_single_constraint=dependency.lacks_single_constraint,
            document=document,
            dependency=dependency,
        )
        for dependency in config.poetry_dependencies
    ]


@dataclass(frozen=True, kw_only=True, slots=True)
class _PoetrySpec(DependencySpec):
    """An entry in Poetry's own tables, whose string holds the constraint on the version alone."""

    document: Document
    dependency: PoetryDependency

    @override
    def put_placeholder(self, placeholder: str) -> None:
        """Put the placeholder in the place of the entry's version, or of the whole entry where it has none."""
        keys = self.dependency.version_keys if self.dependency.version_constraint else self.dependency.keys
        replace_nested_value(self.document, *keys, text=placeholder)

    @override
    def with_version(self, current: VersionString, new_version: VersionString) -> str:
        """Return the constraint with its version replaced, and the operator, where it has one, as it was."""
        return self.dependency.version_constraint.replace(current, new_version)

    @override
    def with_bound(self, minimum: str, bound: str) -> str:
        """Return the constraint, or the minimum unless it is empty, narrowed by the bound unless that is empty.

        The bound joins each alternative of a union, since Poetry applies it to that alternative alone. One or two bars
        separate the alternatives.
        """
        constraint = minimum or self.dependency.version_constraint
        if not bound:
            return constraint
        alternatives = [alternative.strip(", ") for alternative in constraint.split("|")]
        return " || ".join(f"{alternative},{bound}" for alternative in alternatives if alternative)
