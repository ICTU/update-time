"""The checks the updaters that delegate to uv run over the dependencies their files declare."""

lazy from collections.abc import Callable, Iterable, Mapping

from update_time.manifests.python_dependency_toml import (
    Declaration,
    PythonDependencyToml,
    declarations_naming_a_release,
)
from update_time.markers.report import warn_about_redundant_directives
from update_time.package_managers.python.marker_policy import MARKER_POLICY
from update_time.package_managers.python.uv.workspace import declarations_of
from update_time.references.delegated import warn_about_delegated_checks
from update_time.sources.pypi import SOURCE
lazy from update_time.domain.marker_policy import MarkerPolicy
lazy from update_time.domain.version import VersionString
lazy from update_time.io.log import Logger
lazy from update_time.package_managers.python.lock_update import LockResult


def warn_about_pins(
    files: Iterable[PythonDependencyToml],
    log: Logger,
    policies: Mapping[PythonDependencyToml, MarkerPolicy[Declaration]],
    *,
    left_out: Callable[[Declaration], bool] = lambda _declaration: False,
    lock_results: Mapping[PythonDependencyToml, LockResult] = frozendict(),
) -> None:
    """Run every check over the dependencies PyPI serves a release for, and report their markers, except those left out.

    The declarations are read from the files rather than from uv, so no check needs uv to run. A dependency without an
    exact pin is checked for a yank and a vulnerability at each version its file's lock result holds for it, except
    where another file pins its version, as a compiled file does. Each file's declarations are read once and walked by
    every pass, so they are a list rather than a generator, which the passes after the first would find empty.
    """
    declared: list[Declaration] = []
    locked_references: list[Declaration] = []
    for file in files:
        declarations = [declaration for declaration in declarations_of(file) if not left_out(declaration)]
        file_policy = policies.get(file, MARKER_POLICY)
        versions_to_check = _versions_to_check(
            [declaration for declaration in declarations if not file_policy.versions_checked_elsewhere(declaration)],
            lock_results.get(file),
        )
        warn_about_redundant_directives(declarations, log, file_policy.policy_checking_versions(versions_to_check))
        declared.extend(declarations)
        locked_references.extend(
            [*declaration.at_versions(versions) for declaration, versions in versions_to_check.items()]
        )
    served = declarations_naming_a_release(declared)
    warn_about_delegated_checks(served, log, SOURCE, locked_references=locked_references)


def _versions_to_check(
    declarations: Iterable[Declaration], lock_result: LockResult | None
) -> dict[Declaration, list[VersionString]]:
    """Return the versions the lock records for each declaration without an exact pin, where it records one."""
    if lock_result is None:
        return {}
    versions_per_declaration = (
        (declaration, lock_result.versions_locked_for(declaration))
        for declaration in declarations_naming_a_release(declarations)
        if not declaration.current_version
    )
    return {
        declaration: locked_versions for declaration, locked_versions in versions_per_declaration if locked_versions
    }
