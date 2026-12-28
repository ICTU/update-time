"""Generate the screenshot, and the pages that have a template, by filling in the template's placeholders."""

import contextlib
import io
import os
import sys
from pathlib import Path
from typing import Final
lazy from collections.abc import Mapping

from update_time.domain.dependency_type import DEPENDENCY_TYPES
from update_time.io.cli import parse_args
from update_time.io.filesystem import ALWAYS_IGNORED_DIRECTORIES
from update_time.package_managers.manager_version import MINIMUM_VERSIONS
from update_time.primitives.text import prose_list
lazy from update_time.domain.file_type import FileType

from .generate_log_svg import generate
from .log_index import LOG_INDEX, generate_log_index
from .log_samples import sample_log_lines

_DOCS: Final[Path] = Path(__file__).parents[1] / "docs"
_SCREENSHOT: Final[Path] = _DOCS / "_static" / "log-output.svg"


def write_pages() -> None:
    """Write the screenshot, and each page that has a template."""
    samples = sample_log_lines()
    log_output = generate()
    _SCREENSHOT.write_text(log_output.svg)
    values = _placeholder_values(log_output.text, samples.blocks)
    for template in _DOCS.glob("*.md.in"):
        page = template.with_suffix("")
        is_log_index = page == LOG_INDEX
        page.write_text(
            generate_log_index(samples.by_name) if is_log_index else _filled_template(template.read_text(), values)
        )


def _placeholder_values(log_output: str, sample_blocks: Mapping[str, str]) -> dict[str, str]:
    """Return the value of each placeholder a template can hold, given the text of the log output and the samples."""
    docker_image_files = [  # A row per file Docker images are declared in, saying how Update-time finds it
        f"| {file_type.name} | {_globs(file_type)} | {_folder(file_type)} | {'✅' if file_type.recursive else ''} |"
        for file_type in DEPENDENCY_TYPES.docker_images.file_types
    ]
    docker_header = ["| Files | Globs | Folder | Recursive |", "| :---- | :---- | :----- | :-------: |"]
    return {
        "@@ALWAYS_IGNORED_DIRECTORIES@@": prose_list(f"`{directory}`" for directory in ALWAYS_IGNORED_DIRECTORIES),
        "@@DOCKER_IMAGE_FILES_TABLE@@": "\n".join([*docker_header, *docker_image_files]),
        "@@HELP_OUTPUT@@": _help_output(),
        "@@LOG_OUTPUT@@": log_output,
        "@@MINIMUM_VERSIONS_TABLE@@": _minimum_versions_table(),
        **sample_blocks,
    }


def _globs(file_type: FileType) -> str:
    """Return the file type's glob patterns, in code."""
    return ", ".join(f"`{pattern}`" for pattern in file_type.patterns)


def _folder(file_type: FileType) -> str:
    """Return the folder the file type is walked in, in code, or the scan root itself where it names none."""
    return f"`{file_type.start}/`" if file_type.start else "the scan root"


def _help_output() -> str:
    """Return the `update-time -h` output, wrapped to 80 columns (argparse renders it two narrower)."""
    os.environ["COLUMNS"] = "80"  # argparse reads this to size its help
    # ...and this to keep the color argparse would otherwise add out of the captured help. Without it the pages
    # would carry escape sequences whenever they are generated somewhere color is wanted, such as from a terminal.
    os.environ["PYTHON_COLORS"] = "0"

    original_argv, sys.argv = sys.argv, ["update-time", "-h"]
    buffer = io.StringIO()
    try:
        # `-h` makes argparse print the help to stdout and raise SystemExit; capture the former, swallow the latter.
        with contextlib.redirect_stdout(buffer), contextlib.suppress(SystemExit):
            parse_args()
    finally:
        sys.argv = original_argv
    return buffer.getvalue().rstrip()


def _minimum_versions_table() -> str:
    """Return a table with a row per package manager, naming its minimum version and the feature that sets it."""
    rows = [f"| `{manager}` | {minimum.version} | {minimum.feature} |" for manager, minimum in MINIMUM_VERSIONS.items()]
    header = ["| Package manager | Minimum version | The first version that |", "| :--- | :--- | :--- |"]
    return "\n".join([*header, *rows])


def _filled_template(template: str, values: Mapping[str, str]) -> str:
    """Return the template with each placeholder replaced by its value."""
    for placeholder, value in values.items():
        template = template.replace(placeholder, value)
    return template
