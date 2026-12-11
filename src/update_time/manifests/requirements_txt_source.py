"""Read the sources a tool compiles a requirements file from."""

lazy from collections.abc import Sequence
lazy from pathlib import Path

lazy from update_time.domain.reference import Reference

from . import requirements_txt
from .pyproject_toml import PyprojectToml


def declarations(source: Path) -> Sequence[Reference]:
    """Return the requirements the source declares."""
    if is_pyproject_toml(source):
        return PyprojectToml(source).declarations()
    return requirements_txt.declarations(source)


def is_pyproject_toml(source: Path) -> bool:
    """Return whether the source is a pyproject.toml rather than a requirements file."""
    return source.name == "pyproject.toml"
