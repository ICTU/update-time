"""Images as references name them, the variables in such a name, and the registries the images are on."""

from dataclasses import dataclass
from typing import Final, Self

lazy from .name import DependencyName

# A variable or a template standing in for part of a reference, whose value Update-time does not know: a `$VAR` or
# `${VAR}`, a Helm `{{ .Values.tag }}`, or a CircleCI `<< parameters.tag >>`. A `$VAR` takes every word character
# after its `$` and gives none back. Otherwise the regex tries every split between a variable and the characters
# around it, which takes seconds on a line that holds several variables and does not match.
VARIABLE: Final[str] = r"\$\w++|\$\{[^}]*\}|\{\{[^}]*\}\}|<<[^>]*>>"


@dataclass(frozen=True, slots=True, kw_only=True)
class Image:
    """An image as references name it: its name, the registry host its name gives, and its repository on that host."""

    name: DependencyName
    host: str | None  # None where the name does not give a host, which puts the image on Docker Hub
    repository: str  # The namespace and repository below the host, as `library/node` for a bare `node`

    @classmethod
    def of(cls, name: DependencyName) -> Self:
        """Return the image the name names, its registry host split off as Docker's reference parser does.

        The first path component is a registry host when it contains a `.` or `:`, equals `localhost`, or contains an
        uppercase character, since repository namespaces are lowercase. That is the rule of `splitDockerDomain` in
        https://github.com/distribution/reference/blob/main/normalize.go. So `registry.gitlab.com/group/image` is on
        `registry.gitlab.com`, and `cimg/go` does not name a host. A repository on Docker Hub without a namespace lives
        under the implicit `library/` one, so `node` is `library/node`.
        """
        first, _, remainder = name.partition("/")
        if "." in first or ":" in first or first == "localhost" or first != first.lower():
            host, path = first, remainder
        else:
            host, path = None, name
        if _is_docker_hub(host) and "/" not in path:
            path = f"library/{path}"
        return cls(name=name, host=host, repository=path)

    @property
    def on_docker_hub(self) -> bool:
        """Return whether the image is on Docker Hub: a name without a host, or with a `docker.io` one."""
        return _is_docker_hub(self.host)


def _is_docker_hub(host: str | None) -> bool:
    """Return whether the registry host is Docker Hub's, where a name without a host counts as one."""
    return host is None or host.endswith("docker.io")
