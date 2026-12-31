"""A repository on GitHub, and the URLs and dependency names that name one."""

import re
from dataclasses import dataclass
from typing import Final, Self
from urllib.parse import urlparse

lazy from .name import DependencyName

# The host showing a repository's pages to a person.
GITHUB: Final[str] = "https://github.com"

# Matches `git@github.com:` in `git@github.com:owner/repo.git`, capturing the user and host.
_SCP_LIKE_RE: Final[re.Pattern[str]] = re.compile(r"^([^/@]+@[^/:]+):")
# GitHub serves its sponsorship pages under this path, which it reserves, so no owner can go by this name.
_GITHUB_SPONSORS_PATH: Final[str] = "sponsors"


@dataclass(frozen=True)
class GitHubRepository:
    """A repository on GitHub, named by its owner and its name."""

    owner: str
    name: str

    @classmethod
    def of(cls, dependency: DependencyName) -> Self:
        """Return the repository the dependency names, dropping any path below the repository.

        `actions/checkout/sub-action` names an action in a subdirectory of the `actions/checkout` repository.
        """
        owner, name, *_path = dependency.split("/")
        return cls(owner, name)

    @classmethod
    def from_url(cls, url: str) -> Self | None:
        """Return the repository a URL names, or None where it names none.

        Accepts `git+https`, `git+ssh`, and `.git` URLs, and git's scp-like `git@github.com:owner/repo` form. A
        `github.com/sponsors/…` URL names a sponsorship page rather than a repository, so it parses as none.
        """
        try:
            parsed = urlparse(_SCP_LIKE_RE.sub(r"ssh://\1/", url.removeprefix("git+")))
        except ValueError:  # The URL isn't valid, as where its host holds an unclosed bracket
            return None
        if parsed.hostname == "github.com":
            path_parts = parsed.path.lstrip("/").split("/")
            if len(path_parts) > 1 and path_parts[0] != _GITHUB_SPONSORS_PATH:
                owner, name = path_parts[0], path_parts[1].removesuffix(".git")
                if owner and name:
                    return cls(owner, name)
        return None

    def __str__(self) -> str:
        """Return the repository as GitHub spells it: `owner/name`."""
        return f"{self.owner}/{self.name}"

    def casefold(self) -> GitHubRepository:
        """Return the repository with its owner and name casefolded, since GitHub ignores their case."""
        return GitHubRepository(self.owner.casefold(), self.name.casefold())
