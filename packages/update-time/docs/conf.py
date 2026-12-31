"""Configuration of the documentation, which Sphinx runs. Running it writes the generated pages and the screenshot."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))  # The folder of the package holds `tools`

from tools.generate_architecture import write_architecture
from tools.generate_pages import write_pages

write_architecture()
write_pages()

project = "Update-time"
author = "ICTU"
copyright = "2026, ICTU"
language = "en"

extensions = ["myst_parser", "sphinx_design", "sphinxcontrib.mermaid"]

myst_enable_extensions = ["alert", "colon_fence"]
myst_fence_as_directive = ["mermaid"]
myst_heading_anchors = 4

html_theme = "furo"
html_title = "Update-time"
html_logo = "_static/logo.svg"
html_favicon = "_static/favicon.svg"
html_static_path = ["_static"]
