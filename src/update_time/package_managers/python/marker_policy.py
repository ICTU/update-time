"""The policies for the markers of a pyproject.toml and of inline script metadata."""

from dataclasses import replace
from typing import Final

from update_time.domain.marker import Scope
from update_time.domain.marker_policy import MarkerPolicy
from update_time.domain.redundancy import Cause, Reason, bound_decides_nothing
from update_time.lock_files.python_lock import RecordedVersions, recorded_versions_of
lazy from update_time.domain.version import VersionString
lazy from update_time.manifests.python_dependency_toml import Declaration


def _unchecked_scopes(declaration: Declaration) -> dict[Scope, Cause]:
    """Return each warning scope that Update-time leaves unchecked for the declaration, with the reason.

    Where PyPI does not serve a release for the declaration, Update-time leaves every warning scope unchecked.
    """
    return {} if declaration.names_a_release else MarkerPolicy.every_warning_scope(Cause.NO_PYPI_RELEASE)


def _hold_back_redundancy(declaration: Declaration) -> Cause | None:
    """Return why an `ignore[update]` keeps nothing for the declaration.

    The manager resolves a version the declaration does not pin. Update-time leaves the pin of a build requirement as it
    is, and a pin with an environment marker too.
    """
    if not declaration.pins_a_version:
        return Cause.NO_SINGLE_CONSTRAINT if declaration.lacks_single_constraint else Cause.MANAGER_RESOLVES_THE_VERSION
    if declaration.build_requirement:
        return Cause.BUILD_REQUIREMENT_KEPT
    return Cause.ENVIRONMENT_MARKER_PIN if declaration.has_environment_marker else None


def _bound_redundancy(declaration: Declaration) -> Reason | None:
    """Return why a bound decides nothing for the declaration, or None where it narrows the requirement the lock holds.

    The manager does not lock a build requirement, and a direct URL does not name a version. Update-time leaves a
    dependency without a single version constraint to Poetry. It leaves an exact pin with an environment marker as it
    is, and an exact pin an `ignore[update]` holds back.
    """
    if declaration.build_requirement:
        return bound_decides_nothing(Cause.BUILD_REQUIREMENT_NOT_LOCKED)
    if declaration.direct_url:
        return bound_decides_nothing(Cause.URL_RATHER_THAN_VERSION)
    if not declaration.pins_a_version:
        return bound_decides_nothing(Cause.NO_SINGLE_CONSTRAINT) if declaration.lacks_single_constraint else None
    if declaration.has_environment_marker:
        return bound_decides_nothing(Cause.ENVIRONMENT_MARKER_PIN)
    return bound_decides_nothing(Cause.UPDATE_HELD_BACK) if declaration.marker.ignores(Scope.UPDATE) else None


def package_cooldown_redundancy(declaration: Declaration) -> Cause | None:
    """Return why a cooldown of its own holds nothing back for the declaration, where the manager takes one per package.

    Such a manager locks neither a build requirement nor a dependency in Poetry's own table, and PyPI does not serve a
    release for every dependency.
    """
    if declaration.build_requirement:
        return Cause.BUILD_REQUIREMENT_NOT_LOCKED
    if declaration.poetry_table:
        return Cause.POETRY_TABLE
    return None if declaration.names_a_release else Cause.NO_PYPI_RELEASE


def policy_leaving_poetry_tables(policy: MarkerPolicy[Declaration]) -> MarkerPolicy[Declaration]:
    """Return the policy for the markers of a file whose manager does not lock the dependencies in Poetry's own tables.

    Update-time leaves the versions in those tables as they are, so a directive steering their update decides nothing.
    """

    def hold_back_redundancy(declaration: Declaration) -> Cause | None:
        return Cause.POETRY_TABLE if declaration.poetry_table else policy.hold_back_redundancy(declaration)

    def bound_redundancy(declaration: Declaration) -> Reason | None:
        if declaration.poetry_table:
            return bound_decides_nothing(Cause.POETRY_TABLE)
        return policy.bound_redundancy(declaration)

    def level_redundancy(declaration: Declaration) -> Reason | None:
        return bound_redundancy(declaration) or policy.level_redundancy_of(declaration)

    return replace(
        policy,
        hold_back_redundancy=hold_back_redundancy,
        bound_redundancy=bound_redundancy,
        level_redundancy=level_redundancy,
    )


# How Update-time judges a marker without a lock. The manager resolves the version an exact pin names, so a pin
# Update-time leaves as the file writes it stays where it is. A bound narrows the lock.
_LOCKLESS_POLICY: Final[MarkerPolicy[Declaration]] = MarkerPolicy(
    hold_back_redundancy=_hold_back_redundancy,
    bound_redundancy=_bound_redundancy,
    unchecked_scopes=_unchecked_scopes,
)

# The policy for the markers of a pyproject.toml and of an inline script metadata block, judged without a lock.
MARKER_POLICY: Final[MarkerPolicy[Declaration]] = policy_leaving_poetry_tables(_LOCKLESS_POLICY)


# The policy for the markers of a pyproject.toml that no manager runs for. Update-time leaves its dependencies as they
# are, so a directive steering their update decides nothing.
UNMANAGED_FILE_POLICY: Final[MarkerPolicy[Declaration]] = replace(
    _LOCKLESS_POLICY,
    hold_back_redundancy=lambda _declaration: Cause.UNMANAGED_FILE,
    bound_redundancy=lambda _declaration: bound_decides_nothing(Cause.UNMANAGED_FILE),
    cooldown_redundancy=lambda _declaration: Cause.UNMANAGED_FILE,
)


def kept_lock_policy(locked_as_written: RecordedVersions | None) -> MarkerPolicy[Declaration]:
    """Return the policy for the markers of a member's file, where the run keeps the lock.

    An `ignore[update]` keeps a declaration where it has a version to keep: an exact pin, or the version the manager
    locks as written for a declaration whose bound narrows the lock. Such an `ignore[update]` leaves the bound beside it
    nothing to decide. A level needs that version to anchor at.
    """

    def hold_back_redundancy(declaration: Declaration) -> Cause | None:
        if declaration.pins_a_version or not is_narrowable(declaration):
            return _hold_back_redundancy(declaration)
        return _current_version_redundancy(declaration, locked_as_written)

    def bound_redundancy(declaration: Declaration) -> Reason | None:
        if (reason := _bound_redundancy(declaration)) or locked_as_written is None:
            return reason
        if declaration.marker.ignores(Scope.UPDATE) and hold_back_redundancy(declaration) is None:
            return bound_decides_nothing(Cause.UPDATE_HELD_BACK)
        return None

    def level_redundancy(declaration: Declaration) -> Reason | None:
        return bound_redundancy(declaration) or _current_version_redundancy(declaration, locked_as_written)

    return replace(
        _LOCKLESS_POLICY,
        hold_back_redundancy=hold_back_redundancy,
        bound_redundancy=bound_redundancy,
        level_redundancy=level_redundancy,
    )


def is_narrowable(declaration: Declaration) -> bool:
    """Return whether Update-time can narrow the requirement the manager locks for the declaration by a bound."""
    return _bound_redundancy(declaration) is None


def _current_version_redundancy(declaration: Declaration, locked_as_written: RecordedVersions | None) -> Cause | None:
    """Return why a directive needing the declaration's current version does not have one, or None where it has one.

    Without the versions locked as written, nothing says whether it has one, so the directive goes unjudged.
    """
    if locked_as_written is None or current_version(declaration, locked_as_written):
        return None
    several = len(_versions_locked_for(declaration, locked_as_written)) > 1
    return Cause.SEVERAL_LOCKED_VERSIONS if several else Cause.NO_LOCKED_VERSION


def current_version(declaration: Declaration, locked_as_written: RecordedVersions | None) -> VersionString:
    """Return the version the declaration pins, or else the one version locked for it as written, if there is one."""
    if declaration.current_version:
        return declaration.current_version
    versions = _versions_locked_for(declaration, locked_as_written)
    return versions.pop() if len(versions) == 1 else ""


def _versions_locked_for(declaration: Declaration, locked_as_written: RecordedVersions | None) -> set[VersionString]:
    """Return the versions locked for the declaration's dependency as written."""
    return set(recorded_versions_of(locked_as_written or {}, declaration.dependency))


def _unkept_lock_bound_redundancy(declaration: Declaration) -> Reason | None:
    """Return why a bound decides nothing where the run does not keep the lock: uv resolves a range afresh each run."""
    if reason := _bound_redundancy(declaration):
        return reason
    return None if declaration.pins_a_version else bound_decides_nothing(Cause.MANAGER_RESOLVES_THE_VERSION)


# A run can remove the lock it created. What uv locks for a dependency without an exact pin then lasts for the run
# alone, so an `ignore[update]` or a bound on one holds nothing back. This policy judges the markers of such a run.
UNKEPT_LOCK_POLICY: Final[MarkerPolicy[Declaration]] = policy_leaving_poetry_tables(
    replace(_LOCKLESS_POLICY, bound_redundancy=_unkept_lock_bound_redundancy)
)

# A run leaves some projects as they are. This policy judges their markers as for a kept lock, without the versions the
# lock records. A later run may update such a project, so a directive that steers that run is not redundant. Without
# those versions, this policy does not report a directive that needs the version the lock records for a dependency, as
# a level does, where the lock records several versions or none.
LATER_RUN_POLICY: Final[MarkerPolicy[Declaration]] = policy_leaving_poetry_tables(kept_lock_policy(None))
