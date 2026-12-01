"""Images as references name them, the registries they are on, and why Update-time does not look one up."""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from .name import DependencyName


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


class ImageNotLookedUp(StrEnum):
    """Why Update-time does not ask a registry about the image a reference names."""

    BUILT_IMAGE = "the Compose file builds this image"
    MACHINE_EXECUTOR_IMAGE = "it names a CircleCI machine executor rather than an image a registry serves"
    EMPTY_BASE_IMAGE = "it names the empty base image Docker builds from, which no registry serves"
    BUILD_STAGE = "it names one of the Dockerfile's own build stages"
    THROUGH_A_VARIABLE = "it names its image or tag through a variable or a template"
    VERSION_ACROSS_LINES = "it writes its version across more than one line of the Dockerfile"
    DIGEST_OVERRULES_BUILD_ARGUMENTS = "its digest overrules the build arguments it names"
    ARGUMENT_SHARED_WITH_ANOTHER_FROM_LINE = (
        "it shares its build argument with a FROM line that names another image or tag, or carries another marker"
    )
