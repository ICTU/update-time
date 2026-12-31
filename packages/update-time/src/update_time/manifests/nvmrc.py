"""Read the Node version an `.nvmrc` file names."""

import re
from typing import Final

# The dependency every `.nvmrc` names. The file holds only a bare version, so the name is not on the line to be
# captured.
NODE: Final[str] = "node"

# An `.nvmrc` line that is a Node version `X`, `X.Y`, or `X.Y.Z`, with or without a `v` before it, and alone on its line
# except for whitespace and a trailing `#` comment. That comment is what lets an inline `# update-time:` marker be
# recognised.
NVMRC_REFERENCE: Final[re.Pattern[str]] = re.compile(
    r"""
    ^\s*  # whitespace, if any
    v?  # a `v`, if any
    (?P<version>\d+(?:\.\d+){0,2})  # the version
    \s*(?:\#.*)?$  # a comment, if any, to the end of the line
    """,
    re.VERBOSE,
)
