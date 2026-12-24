"""Bump exact-pinned dependencies in the PEP 723 inline script metadata of standalone .py files, using uv."""

from typing import Final

from update_time.domain.file_type import INLINE_SCRIPT_METADATA
from update_time.formats.inline_script_metadata import has_block
from update_time.io.file import readable_text
from update_time.io.filesystem import glob_for
from update_time.io.log import FileContent, Logger, get_logger
from update_time.manifests.inline_script import InlineScript
from update_time.package_managers.python.uv.lock import updatable_scripts, update_scripts
from update_time.updaters.python_dependency_checks import warn_about_python_dependencies

_LOG: Final[Logger] = get_logger("python inline script metadata")


def _update_python_inline_script_metadatas() -> None:
    """Find all .py files with inline script metadata and update the exact pins in their `# /// script` blocks.

    A script whose uv is not on the path or too old is not checked.
    """
    scripts = updatable_scripts(_scripts(), _LOG)
    results = update_scripts(scripts, _LOG)
    warn_about_python_dependencies(
        scripts, _LOG, {script: result.policy for script, result in results.items()}, lock_results=results
    )


def _scripts() -> list[InlineScript]:
    """Return the .py files carrying a `# /// script` block, each logged as checked, and warn about unreadable ones."""
    scripts = []
    for path in glob_for(INLINE_SCRIPT_METADATA):
        if (text := readable_text(path, _LOG, FileContent.INLINE_SCRIPT_METADATA)) and has_block(text):
            _LOG.path(path)
            scripts.append(InlineScript(path))
    return scripts


if __name__ == "__main__":
    _update_python_inline_script_metadatas()
