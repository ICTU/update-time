"""Unit tests for generating the architecture document from the dependencies in the package."""

import re
import unittest
from typing import Final
from unittest.mock import Mock, patch

from archunitpython.graph.graph_reporter import GraphReportEdge, GraphReportNode
from mutation_time.mutation import kills
from tools.generate_architecture import (
    _blocks,
    _diagram,
    _layer,
    _package_diagram,
    _package_heading,
    _packages,
    write_architecture,
)

_TEST_EACH_LAYER_IS_NAMED_ONCE_WITHOUT_THE_PACKAGE_PATTERN: Final[re.Pattern[str]] = re.compile(r"\b[a-z_]+\b")
# A Mermaid diagram in the document, its fences left out.
_TEST_DIAGRAM_PATTERN: Final[re.Pattern[str]] = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)
# The marks that open a section: a horizontal line where it has one, and the number signs of its heading.
_TEST_SECTION_OPENING_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(?:---\n\n)?#{2,}", re.MULTILINE)
# The heading of a section, naming a layer or a package by its path below the package of the layers.
_TEST_HEADING_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
    ^\#{2,}\ The\ `     # the heading, and the quote opening the path
    ([^`]+)             # the path of the layer or the package
    `\ (layer|package)$ # the quote closing the path, and what the path names
    """,
    re.MULTILINE | re.VERBOSE,
)


class DiagramTest(unittest.TestCase):
    """Unit tests for drawing the layers, the modules of a package below a layer, and the dependencies between them."""

    def test_each_layer_is_named_once_without_the_package(self):
        """Test that each layer an edge ends at is named once, without the package it sits in."""
        drawn = _diagram([_edge("io", "domain"), _edge("domain", "primitives")], _layer)
        self.assertEqual(
            sorted(set(_TEST_EACH_LAYER_IS_NAMED_ONCE_WITHOUT_THE_PACKAGE_PATTERN.findall(drawn)) - {"flowchart"}),
            ["domain", "io", "primitives"],
        )

    def test_an_edge_is_one_arrow_without_its_count_of_imports(self):
        """Test that the layers one layer imports from another get one arrow, which does not count the imports."""
        self.assertEqual(_diagram([_edge("io", "domain", count=13)], _layer), "flowchart TD\n  io --> domain\n")

    def test_a_package_diagram_draws_the_imports_between_its_modules_alone(self):
        """Test that a package's diagram names its modules, leaving out an import crossing its border."""
        edges = [
            _edge("sources/github/refs.py", "sources/github/api.py"),
            _edge("sources/github/api.py", "io/fetch.py"),
            _edge("references/git_ref.py", "sources/github/refs.py"),
        ]
        self.assertEqual(_package_diagram(edges, (), "sources/github"), "flowchart TD\n  refs --> api\n")

    @kills.replace(_diagram, "dict.fromkeys(", "list(")
    def test_imports_into_two_modules_of_one_package_draw_one_arrow(self):
        """Test that a module importing two modules of a package below the layer gets one arrow to that package."""
        edges = [
            _edge("sources/maven_central.py", "sources/github/changelog.py"),
            _edge("sources/maven_central.py", "sources/github/project.py"),
        ]
        self.assertEqual(_package_diagram(edges, (), "sources"), "flowchart TD\n  maven_central --> github\n")

    @kills.delete(_package_diagram, ' and name != "__init__"')
    def test_a_module_no_import_inside_the_package_touches_is_drawn_as_a_node(self):
        """Test that a module of the package without an arrow is drawn on its own, and an `__init__.py` is not."""
        edges = [_edge("lock_files/bun_lock.py", "lock_files/locked_versions.py")]
        files = [f"update_time/{path}" for path in ("lock_files/__init__.py", "lock_files/uv_lock.py", "io/fetch.py")]
        diagram = _package_diagram(edges, files, "lock_files")
        self.assertEqual(diagram, "flowchart TD\n  bun_lock --> locked_versions\n  uv_lock\n")


def _edge(source: str, target: str, count: int = 1) -> GraphReportEdge:
    """Return an edge between two folders or two files of the package, as the graph reports it."""
    return GraphReportEdge(f"update_time/{source}", f"update_time/{target}", count, external=False, import_kinds=())


@patch("tools.generate_architecture.project_graph")
class WriteArchitectureTest(unittest.TestCase):
    """Unit tests for writing the architecture document from the project's dependencies."""

    @kills.delete(_packages, "[0] == _PACKAGE")
    def test_the_document_draws_every_layer_and_package_below_the_layers(self, project_graph: Mock):
        """Test that each layer and package below one gets a section, by path, whether its modules import each other."""
        _serve_edges(
            project_graph,
            layers=(_edge("io", "domain"),),
            modules=(
                _edge("sources/github/refs.py", "sources/github/api.py"),
                _edge("package_managers/python/uv/lock.py", "package_managers/python/uv/cooldown.py"),
                _edge("package_managers/python/uv/lock.py", "sources/github/api.py"),
                _edge("package_managers/maven/reactor.py", "io/process.py"),
            ),
            files=("update_time/formats/xml.py", "mutation_time/checks/mutation.py"),
        )
        document = self.written_document()
        self.assertEqual(
            _TEST_HEADING_PATTERN.findall(document),
            [
                ("io", "layer"),
                ("formats", "layer"),
                ("package_managers", "layer"),
                ("package_managers/maven", "package"),
                ("package_managers/python", "package"),
                ("package_managers/python/uv", "package"),
                ("sources", "layer"),
                ("sources/github", "package"),
            ],
        )
        self.assertEqual(
            _TEST_DIAGRAM_PATTERN.findall(document),
            [
                "block-beta\n  columns 1\n  io:1\n  domain:1\n",
                "flowchart TD\n  io --> domain\n",
                "flowchart TD\n  process\n",
                "flowchart TD\n  xml\n",
                "flowchart TD\n  maven\n  python\n",
                "flowchart TD\n  reactor\n",
                "flowchart TD\n  uv\n",
                "flowchart TD\n  lock --> cooldown\n",
                "flowchart TD\n  github\n",
                "flowchart TD\n  refs --> api\n",
            ],
        )

    def written_document(self) -> str:
        """Return the document, asserting that it is written to the architecture page."""
        with patch("pathlib.Path.write_text", autospec=True) as write_text:
            write_architecture()
        write_text.assert_called_once()
        path, document = write_text.call_args.args
        self.assertEqual(path.parts[-2:], ("docs", "architecture.md"))
        return document

    def test_the_sections_run_from_the_outermost_layer_to_the_innermost(self, project_graph: Mock):
        """Test that a layer comes before those it imports, its packages follow it, and siblings are alphabetical."""
        _serve_edges(
            project_graph,
            layers=(_edge("lock_files", "io"), _edge("references", "sources"), _edge("sources", "io")),
            modules=(
                _edge("lock_files/uv_lock.py", "io/file.py"),
                _edge("references/resolve.py", "sources/oci.py"),
                _edge("sources/github/api.py", "io/fetch.py"),
            ),
        )
        self.assertEqual(
            _TEST_HEADING_PATTERN.findall(self.written_document()),
            [
                ("references", "layer"),
                ("lock_files", "layer"),
                ("sources", "layer"),
                ("sources/github", "package"),
                ("io", "layer"),
            ],
        )

    @kills.replace(_package_heading, "'#' * (depth + 2)", "'##'")
    def test_a_line_sets_a_layer_apart_and_a_package_has_a_lower_heading(self, project_graph: Mock):
        """Test that a layer opens with a line, and a package's heading is a level below that of what holds it."""
        _serve_edges(
            project_graph,
            layers=(_edge("package_managers", "io"),),
            modules=(_edge("package_managers/python/uv/lock.py", "io/process.py"),),
        )
        self.assertEqual(
            _TEST_SECTION_OPENING_PATTERN.findall(self.written_document()),
            ["---\n\n##", "###", "####", "---\n\n##"],
        )

    @kills.replace(_blocks, "columns // row_lengths[heights[layer]]", "columns")
    def test_the_blocks_stack_the_layers_with_siblings_in_one_row(self, project_graph: Mock):
        """Test that each layer fills a row above the layers it imports, and siblings divide a row between them."""
        _serve_edges(
            project_graph,
            layers=(_edge("lock_files", "io"), _edge("references", "sources"), _edge("sources", "io")),
            modules=(),
        )
        self.assertEqual(
            _TEST_DIAGRAM_PATTERN.findall(self.written_document())[0],
            "block-beta\n  columns 2\n  references:2\n  lock_files:1\n  sources:1\n  io:2\n",
        )

    def test_a_layers_section_comes_before_its_packages_and_draws_each_as_one_node(self, project_graph: Mock):
        """Test that a layer's section comes before its packages' sections, and draws each package as one node."""
        _serve_edges(
            project_graph,
            layers=(_edge("io", "domain"),),
            modules=(
                _edge("domain/marker.py", "domain/name.py"),
                _edge("sources/oci.py", "sources/github/api.py"),
                _edge("sources/github/refs.py", "sources/github/api.py"),
                _edge("sources/oci.py", "io/fetch.py"),
            ),
        )
        document = self.written_document()
        self.assertEqual(
            _TEST_HEADING_PATTERN.findall(document),
            [("io", "layer"), ("domain", "layer"), ("sources", "layer"), ("sources/github", "package")],
        )
        self.assertEqual(
            _TEST_DIAGRAM_PATTERN.findall(document),
            [
                "block-beta\n  columns 1\n  io:1\n  domain:1\n",
                "flowchart TD\n  io --> domain\n",
                "flowchart TD\n  fetch\n",
                "flowchart TD\n  marker --> name\n",
                "flowchart TD\n  oci --> github\n",
                "flowchart TD\n  refs --> api\n",
            ],
        )


def _serve_edges(
    project_graph: Mock,
    *,
    layers: tuple[GraphReportEdge, ...],
    modules: tuple[GraphReportEdge, ...],
    files: tuple[str, ...] = (),
) -> None:
    """Have the project graph report the edges between the layers, and the modules and their edges where it is not.

    The modules are the files the edges join, as the graph lists every file an import touches, and the other files.
    """
    project_graph.return_value.collapse_to_folder_depth.return_value.snapshot.return_value.edges = layers
    project_graph.return_value.snapshot.return_value.edges = modules
    labels = dict.fromkeys([*(*(edge.source, edge.target) for edge in modules), *files])
    nodes = tuple(GraphReportNode(id=f"n{index}", label=label) for index, label in enumerate(labels))
    project_graph.return_value.snapshot.return_value.nodes = nodes
