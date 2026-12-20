"""What each Python package manager prints when asked for its version."""

from typing import Final

# What each tool that recompiles a requirements file prints when asked for its version, at its minimum version.
PRINTED_MINIMUM_VERSIONS: Final[frozendict[str, str]] = frozendict(
    {"uv": "uv 0.9.17 (fb9ce1e5b 2025-12-10 aarch64-apple-darwin)", "pip-compile": "pip-compile, version 7.6.0"}
)
