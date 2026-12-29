"""A dependency's versions, and what sources resolve for one."""

from dataclasses import dataclass, replace
from enum import StrEnum, auto
from typing import Final
lazy from collections.abc import Callable
lazy from datetime import datetime

from update_time.primitives.lookup import LookedUp, Lookup
from update_time.primitives.timestamp import utc_date_and_time

from .changelog import NO_CHANGES, Changes
from .yank import Yank
lazy from .name import DependencyName
lazy from .release import Release
lazy from .version import VersionString


@dataclass(frozen=True)
class PinnedDependency:
    """A dependency and the version a file pins it to, which is what a source is asked about."""

    name: DependencyName
    version: VersionString


class FloatingPin(StrEnum):
    """What a source made of a reference with a floating pin and why, if the pin was not resolved."""

    RESOLVED = auto()
    NOT_LISTED = "%(tag)s is not among the tags listed for the image"
    NOT_AMONG_EXAMINED = "%(tag)s is not among the newest tags examined for the image"
    NO_MANIFEST = "the registry does not serve a manifest for %(tag)s, so what that tag serves is unknown"
    NO_VERSION_TAG = "no tag naming a version serves the same image"
    NO_VERSION_TAG_EXAMINED = "no tag naming a version among the newest examined serves the same image"

    @property
    def unserved(self) -> Unserved | None:
        """Return what the registry does not serve, where this reason says it does not serve the tag."""
        return Unserved.VERSION if self in (FloatingPin.NOT_LISTED, FloatingPin.NO_MANIFEST) else None

    def explained(self, tag: str) -> str:
        """Return the reason with the tag the source looked up filled in."""
        return self % {"tag": tag}


class Unserved(StrEnum):
    """What the source does not serve of the dependency a reference names."""

    VERSION = "the registry serves the repository, but not the tag the reference names"
    REPOSITORY = "the registry does not serve the image's repository"
    RELEASES = "the repository does not tag a release to update to"
    VERSION_TAG = "no version tag points at its commit"
    VERSION_TAG_ON_THE_FIRST_PAGE = "no version tag on the first page of tags points at its commit"


def tag_of(version: VersionString, separator: str = ":") -> str:
    """Return the version with the separator attaching it to a dependency's name, or nothing when it names none."""
    return f"{separator}{version}" if version else ""


# What a version carries when its source does not date it.
UNDATED: Final[LookedUp[datetime]] = LookedUp(None)


@dataclass(frozen=True)
class DependencyVersion:
    """A version of a dependency."""

    # The version the source offers (PyPI, Docker Hub, GitHub releases, ...), or else the tag or branch the reference
    # names, such as `latest` or `main`, and nothing for a commit that only its SHA names
    version: VersionString
    changes: Changes = NO_CHANGES  # What the changelog records for this version
    sha: str = ""
    publication: Lookup[datetime] = UNDATED  # When the source says the version was published, or why it can't say
    yank: Yank | None = None  # The version's withdrawal state (yanked on PyPI, deprecated on npm), None if unknown
    floating: FloatingPin | None = None  # What happened to the floating pin if the reference had one
    unserved: Unserved | None = None  # What the source does not serve, if anything
    tag_name: str = ""  # The version's tag as the repository spells it (`v6.0.0`), where the source reads tags
    fresh_release: Release | None = None  # The newest release inside the cooldown, if any
    excluded_version: VersionString = ""  # The newest version outside the bound, unless this version is newer

    def __str__(self) -> str:
        """Render the version as its version string, followed by its publication date in UTC when that is known."""
        if (published := self.publication.value) is None:
            return self.version
        return f"{self.version}, published: {utc_date_and_time(published)}"

    @property
    def is_yanked(self) -> bool:
        """Return whether the source reports the version as yanked."""
        return self.yank is not None and self.yank.yanked

    def with_yank_state(
        self, pinned: PinnedDependency, yank_state: Callable[[PinnedDependency], Yank | None]
    ) -> DependencyVersion:
        """Return the version carrying the withdrawal state of the version the run left the reference on.

        A source skips a withdrawn release when it picks a new version, so a version the run moved to was not withdrawn.
        A lookup costs a request, so only a version the reference stayed on is looked up.
        """
        if self.version != pinned.version:
            return replace(self, yank=Yank())
        return replace(self, yank=yank_state(pinned))


# A reference carries this version where the run does not resolve one for it.
NO_VERSION: Final[DependencyVersion] = DependencyVersion(version="")
