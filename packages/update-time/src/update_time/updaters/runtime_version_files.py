"""The update of the runtime version in a file, within the ranges of versions that the project declares."""

from dataclasses import dataclass, replace
lazy import re
lazy from collections.abc import Callable, Iterable
lazy from pathlib import Path

from update_time.domain.bound import VersionBound, joint_bound
from update_time.references.file import update_file
from update_time.references.match import matched_references
from update_time.sources.oci import SOURCE, bounded_tag_getter
lazy from update_time.domain.reference import Reference
lazy from update_time.io.log import Logger, VersionRange


@dataclass(frozen=True, slots=True, kw_only=True)
class RuntimeVersionFiles:
    """The files naming the version of a runtime, and the kind of range a project declares for that version."""

    regexp: re.Pattern[str]
    runtime: str
    version_range: VersionRange
    bound: Callable[[str], VersionBound]
    log: Logger

    def update(self, path: Path, declarations: Iterable[Reference]) -> None:
        """Update the versions in the file within each declared range, and report the versions a range excludes."""
        bounds = {declaration: self.bound(declaration.current_version) for declaration in declarations}
        source = replace(SOURCE, new_version=bounded_tag_getter(joint_bound(*bounds.values())))
        lines = update_file(path, self.regexp, source=source, logger=self.log, dependency=self.runtime)
        for declaration, bound in bounds.items():
            for reference in matched_references(lines, self.regexp, self.runtime):
                if not bound.admits(reference.current_version):
                    self.log.incompatible_runtime_version(reference, declaration, self.version_range)
                elif reference.is_held_back_by(bound):
                    self.log.held_back_by_range(reference, declaration, self.version_range)

    def readable(self, declaration: Reference) -> Reference | None:
        """Return the declaration, or None after warning that its range cannot be read."""
        try:
            self.bound(declaration.current_version)
        except ValueError:
            self.log.version_range_ignored(declaration, self.version_range)
            return None
        return declaration
