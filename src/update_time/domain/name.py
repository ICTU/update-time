"""A dependency's name, how Python package indexes spell one, and how Maven names an artefact."""

import re
from typing import Final

# The name of a dependency as it appears in a manifest: a Docker image (`cimg/python`), a GitHub action
# (`actions/checkout`), a PyPI or npm package, etc.
type DependencyName = str

# The characters a Python distribution's name treats as one and the same separator (see `normalized_python_name`).
_NAME_SEPARATORS: Final[re.Pattern[str]] = re.compile(r"[-_.]+")


def normalized_python_name(name: DependencyName) -> DependencyName:
    """Return the name as a Python package index spells it, so a name is matched however a manifest spells it.

    An index names a distribution in lower case with each run of `-`, `_`, and `.` collapsed to a single `-`, as
    https://peps.python.org/pep-0503/#normalized-names prescribes, and uv reports a package by that name. So a
    `typing_extensions` pin and the `typing-extensions` uv reports for it are the same dependency.
    """
    return _NAME_SEPARATORS.sub("-", name).lower()


def maven_coordinates(artefact: DependencyName) -> tuple[str, str]:
    """Split an artefact's `groupId:artifactId` name into its group and its artifact."""
    group_id, _, artifact_id = artefact.partition(":")
    return group_id, artifact_id


def maven_artefact(group_id: str, artifact_id: str) -> DependencyName:
    """Join a group and an artifact into the artefact's `groupId:artifactId` name."""
    return f"{group_id}:{artifact_id}"
