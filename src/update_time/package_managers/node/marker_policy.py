"""The policy for the markers of a package.json and of a file holding catalogs, and a file judged by it."""

from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Final
lazy from collections.abc import Mapping, Sequence

from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import Cause, bound_decides_nothing, scopes_the_source_cannot_apply
from update_time.lock_files.node_lock import WorkspaceLinks
from update_time.manifests.npm_declaration import Catalogs, Declaration
from update_time.sources.npmjs import SOURCE
lazy from update_time.domain.marker import Scope
lazy from update_time.domain.version import VersionString
lazy from update_time.manifests.catalogs_yaml import CatalogsYaml
lazy from update_time.manifests.package_json import PackageJson


def _unchecked_scopes(declaration: Declaration) -> dict[Scope, Cause]:
    """Return each warning scope that Update-time leaves unchecked for the declaration, with the reason.

    Where the declaration names a release, those are the scopes the npm registry cannot apply. Elsewhere, Update-time
    leaves every warning scope unchecked. A version that a catalog names is checked at the catalog's entry instead.
    """
    if declaration.names_a_release:
        return scopes_the_source_cannot_apply(SOURCE, declaration.pinned)
    if declaration.catalog is not None:
        return MarkerPolicy.every_warning_scope(Cause.CHECKED_AT_THE_CATALOG)
    return MarkerPolicy.every_warning_scope(Cause.NO_NPM_RELEASE)


# npm, pnpm, yarn, and bun move a dependency within the range its package.json declares, whatever a marker says.
MARKER_POLICY: Final[MarkerPolicy[Declaration]] = MarkerPolicy(
    hold_back_redundancy=lambda _declaration: Cause.MANAGER_RESOLVES_THE_VERSION,
    bound_redundancy=lambda _declaration: bound_decides_nothing(Cause.MANAGER_RESOLVES_THE_VERSION),
    unchecked_scopes=_unchecked_scopes,
)


@dataclass(frozen=True)
class CheckedFile[FileT: PackageJson | CatalogsYaml]:
    """A file to check, as its package manager left it, with the policy its markers are judged by.

    The links are the dependencies that the lock links to a member of the file's workspace, rather than fetches. The
    catalogs are those of the file's workspace. The versions to check are the versions a lock records for each
    dependency without an exact pin.
    """

    file: FileT
    policy: MarkerPolicy[Declaration]
    links: WorkspaceLinks = field(default_factory=WorkspaceLinks)
    catalogs: Catalogs = field(default_factory=Catalogs)
    versions_to_check: Mapping[Declaration, Sequence[VersionString]] = field(default_factory=dict)

    @property
    def registry_declarations(self) -> list[Declaration]:
        """Return the dependencies the file declares that resolve to a release on the npm registry."""
        return [
            declaration
            for declaration in self.declarations
            if declaration.names_a_release and not self.links.holds(declaration)
        ]

    @cached_property
    def declarations(self) -> list[Declaration]:
        """Return the dependencies the file declares, read once for every check."""
        return list(self.file.declarations())

    @property
    def locked_references(self) -> list[Declaration]:
        """Return each dependency without an exact pin once at each of the versions to check it at."""
        return [*declaration.at_versions(versions) for declaration, versions in self.versions_to_check.items()]

    def judged_by(self, catalogs: Catalogs) -> CheckedFile[FileT]:
        """Return the file, with its workspace's catalogs, and a policy checking a `catalog:` dependency they hold."""
        policy = self.policy.policy_leaving_unchecked(
            lambda declaration: declaration.catalog is not None and catalogs.location_of(declaration) is None,
            Cause.CATALOG_ENTRY_NOT_FOUND,
        )
        return replace(self, policy=policy, catalogs=catalogs)

    def linked_to(self, links: WorkspaceLinks) -> CheckedFile[FileT]:
        """Return the file, with the links of its lock, and a policy leaving a linked dependency unchecked."""
        policy = self.policy.policy_leaving_unchecked(links.holds, Cause.WORKSPACE_MEMBER)
        return replace(self, policy=policy, links=links)

    def locked_at(self, versions_to_check: Mapping[Declaration, Sequence[VersionString]]) -> CheckedFile[FileT]:
        """Return the file, with the versions to check its dependencies at, and a policy checking those dependencies."""
        policy = self.policy.policy_checking_versions(versions_to_check)
        return replace(self, policy=policy, versions_to_check=versions_to_check)
