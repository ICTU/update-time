"""The version of a GitHub Action or pre-commit hook to update to, and the version tag a pinned commit carries."""

from functools import cache, partial
from typing import Final
lazy from collections.abc import Iterable, Mapping

from packaging.version import Version

from update_time.domain.changelog import NO_CHANGES, Changes
from update_time.domain.cooldown import CooldownWalk, first_eligible
from update_time.domain.dependency import DependencyVersion, PinnedDependency, Unserved
from update_time.domain.github_repository import GitHubRepository
from update_time.io.log import Logger, get_logger
lazy from update_time.domain.bound import VersionBound
lazy from update_time.domain.name import DependencyName
lazy from update_time.domain.version import VersionString

from .tags import TaggedVersion, highest_version_at, repository_versions

_LOG: Final[Logger] = get_logger("github")


def version_at_tag(dependency: DependencyName, version: VersionString) -> VersionString:
    """Return the highest version tagging the commit the version's own tag points at, or the version itself."""
    repository = GitHubRepository.of(dependency)
    own_tag = _own_tag(repository_versions(repository) or (), Version(version))
    if own_tag is None or (highest := highest_version_at(repository, own_tag.sha)) is None:
        return version
    return highest.version_string


def _own_tag(tagged_versions: Iterable[TaggedVersion], version: Version) -> TaggedVersion | None:
    """Return the listed tag spelled as precisely as the version: `v4` for version `4`, whatever `v4.0.0` tags."""
    return next(
        (
            tagged
            for tagged in tagged_versions
            if tagged.sha
            and tagged.has_valid_version
            and tagged.version == version
            and len(tagged.version.release) == len(version.release)
        ),
        None,
    )


@cache
def get_latest_version(pinned: PinnedDependency, version_bound: VersionBound, cooldown_days: int) -> DependencyVersion:
    """Return the latest eligible version of the GitHub repository, or the current version unchanged.

    Where the repository does not tag a release to update to, the current version comes back marked as unserved.

    The current version is a candidate too, so a reference to a version tag is pinned to its commit without an update.
    Neither the cooldown nor a bound holds the current version back, since the reference uses it already. A level
    anchors at the most precise version tag on the commit of the current one, so `v4` takes the patch updates of the
    release it points at.
    """
    action, current_version = pinned.name, pinned.version
    tagged_versions = repository_versions(GitHubRepository.of(action))
    if tagged_versions is None:  # Couldn't reach GitHub; the fetches already logged a warning.
        return DependencyVersion(current_version)
    valid_versions = [version for version in tagged_versions if version.is_candidate]
    if not valid_versions:
        return DependencyVersion(current_version, unserved=Unserved.RELEASES)
    current = Version(current_version)
    own_tag = _own_tag(tagged_versions, current)
    on_its_commit = [version for version in valid_versions if own_tag is not None and version.sha == own_tag.sha]
    anchor = str(max(on_its_commit).version) if on_its_commit else current_version
    candidates = [
        version
        for version in valid_versions
        if version.version >= current
        and (version.version == current or version_bound.keeps(version.version, anchor))
        and not _tags_another_commit(version, own_tag)
    ]
    changes_by_version = {version.version: version.body for version in valid_versions if version.body}

    return first_eligible(
        candidates,
        lambda version, walk: _eligible_version(version, walk, changes_by_version, current_version),
        lambda version: version.version == current,
        current_version,
        cooldown_days,
    )


def _tags_another_commit(tagged_version: TaggedVersion, own_tag: TaggedVersion | None) -> bool:
    """Return whether the version equals the own tag's but tags another commit, as `v4.0.0` can beside `v4`."""
    return own_tag is not None and tagged_version.version == own_tag.version and tagged_version.sha != own_tag.sha


def _eligible_version(
    tagged_version: TaggedVersion,
    walk: CooldownWalk,
    changes_by_version: Mapping[Version, Changes],
    current_version: VersionString,
) -> DependencyVersion | None:
    """Return the candidate with the changes of its version, or None when it is not eligible.

    Eligible means past the cooldown, and with a commit SHA to pin to. A cooldown that applies holds back a candidate
    that cannot be dated, and every one between it and the current version. A `v4.3.0` tag without a release takes the
    changes of a `v4.3` release, since the two name an equal version.
    """
    dependency, tag_name = tagged_version.dependency, tagged_version.tag_name
    report_undated = partial(_LOG.undated_commit, dependency, tag_name, current_version)
    version = str(tagged_version.version)
    if not walk.past(version, tagged_version.publication, report_undated):
        return None
    if (sha := tagged_version.commit_sha) is None:
        return None
    changes = changes_by_version.get(tagged_version.version, NO_CHANGES)
    return DependencyVersion(version, changes, sha, tagged_version.publication, tag_name=tagged_version.tag_name)
