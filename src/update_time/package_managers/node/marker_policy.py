"""The policy for the markers of a package.json and of a file holding catalogs, and a file judged by it."""

from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Final

from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import Cause, bound_decides_nothing, scopes_the_source_cannot_apply
from update_time.lock_files.node_lock import WorkspaceLinks
from update_time.sources.npmjs import SOURCE
lazy from update_time.domain.marker import Scope
lazy from update_time.manifests.catalogs_yaml import CatalogsYaml
lazy from update_time.manifests.npm_declaration import Catalogs, Declaration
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

    The links are the dependencies that the lock links to a member of the file's workspace, rather than fetches.
    """

    file: FileT
    policy: MarkerPolicy[Declaration]
    links: WorkspaceLinks = field(default_factory=WorkspaceLinks)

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

    def judged_by(self, catalogs: Catalogs) -> CheckedFile[FileT]:
        """Return the package.json, with a policy checking a `catalog:` dependency where the catalogs hold its entry."""
        policy = self.policy.policy_leaving_unchecked(
            lambda declaration: declaration.catalog is not None and catalogs.location_of(declaration) is None,
            Cause.CATALOG_ENTRY_NOT_FOUND,
        )
        return replace(self, policy=policy)

    def linked_to(self, links: WorkspaceLinks) -> CheckedFile[FileT]:
        """Return the file, with the links of its lock, and a policy leaving a linked dependency unchecked."""
        policy = self.policy.policy_leaving_unchecked(links.holds, Cause.WORKSPACE_MEMBER)
        return replace(self, policy=policy, links=links)
