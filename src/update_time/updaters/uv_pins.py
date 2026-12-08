"""The checks the updaters that delegate to uv run over the dependencies their files declare."""

from typing import TYPE_CHECKING

from update_time.manifests.python_dependency_toml import declarations_naming_a_release
from update_time.markers.report import warn_about_redundant_directives
from update_time.package_managers.uv.marker_policy import MARKER_POLICY
from update_time.package_managers.uv.workspace import declarations_of
from update_time.references.delegated import warn_about_delegated_checks
from update_time.sources.pypi import SOURCE

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from update_time.domain.marker_policy import MarkerPolicy
    from update_time.io.log import Logger
    from update_time.manifests.python_dependency_toml import Declaration, PythonDependencyToml


def warn_about_pins(
    files: Iterable[PythonDependencyToml],
    log: Logger,
    policies: Mapping[PythonDependencyToml, MarkerPolicy[Declaration]],
    *,
    left_out: Callable[[Declaration], bool] = lambda _declaration: False,
) -> None:
    """Run every check over the dependencies PyPI serves a release for, and report their markers, except those left out.

    The declarations are read from the files rather than from uv, so no check needs uv to run. Each file's
    declarations are read once and walked by every pass, so they are a list rather than a generator, which the
    passes after the first would find empty.
    """
    declared: list[Declaration] = []
    for file in files:
        declarations = [declaration for declaration in declarations_of(file) if not left_out(declaration)]
        warn_about_redundant_directives(declarations, log, policies.get(file, MARKER_POLICY))
        declared.extend(declarations)
    warn_about_delegated_checks(declarations_naming_a_release(declared), log, SOURCE)
