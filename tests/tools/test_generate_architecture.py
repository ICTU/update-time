"""Unit tests for generating the architecture document from the dependencies in the package."""

import re
import sys
import unittest
from typing import Final
from unittest.mock import Mock, patch

from archunitpython.graph.graph_reporter import GraphReportEdge, GraphReportNode
from tools.generate_architecture import (
    _diagram,
    _layer,
    _package_diagram,
    _packages,
    main,
)

from mutation_time.mutation import kills

_TEST_EACH_LAYER_IS_NAMED_ONCE_WITHOUT_THE_PACKAGE_PATTERN: Final[re.Pattern[str]] = re.compile(r"\b[a-z_]+\b")
# A Mermaid diagram in the document, its fences left out.
_TEST_DIAGRAM_PATTERN: Final[re.Pattern[str]] = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)
# The heading of a section, naming a layer or a package by its path below the package of the layers.
_TEST_HEADING_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"""
    ^\#\#\ The\ `       # the heading, and the quote opening the path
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

    @kills.replace(
        _diagram,
        "dict.fromkeys(",
        "list(",
        "a module importing two modules of one package gets two arrows to it, drawn on top of each other",
    )
    def test_imports_into_two_modules_of_one_package_draw_one_arrow(self):
        """Test that a module importing two modules of a package below the layer gets one arrow to that package."""
        edges = [
            _edge("sources/maven_central.py", "sources/github/changelog.py"),
            _edge("sources/maven_central.py", "sources/github/project.py"),
        ]
        self.assertEqual(_package_diagram(edges, (), "sources"), "flowchart TD\n  maven_central --> github\n")

    @kills.delete(
        _package_diagram,
        ' and name != "__init__"',
        "a package's own `__init__.py` is drawn as one of its modules",
    )
    def test_a_module_no_import_inside_the_package_touches_is_drawn_as_a_node(self):
        """Test that a module of the package without an arrow is drawn on its own, and an `__init__.py` is not."""
        edges = [_edge("lock_files/bun_lock.py", "lock_files/locked_versions.py")]
        files = [f"update_time/{path}" for path in ("lock_files/__init__.py", "lock_files/uv_lock.py", "io/fetch.py")]
        self.assertEqual(
            _package_diagram(edges, files, "lock_files"), "flowchart TD\n  bun_lock --> locked_versions\n  uv_lock\n"
        )


def _edge(source: str, target: str, count: int = 1) -> GraphReportEdge:
    """Return an edge between two folders or two files of the package, as the graph reports it."""
    return GraphReportEdge(f"update_time/{source}", f"update_time/{target}", count, external=False, import_kinds=())


@patch("tools.generate_architecture.project_graph")
class MainTest(unittest.TestCase):
    """Unit tests for regenerating the architecture document from the project's dependencies."""

    def test_stale_document_is_named_with_the_recipe_that_regenerates_it(self, project_graph: Mock):
        """Test that the document is drawn from the project's dependencies, and named with `just architecture`."""
        _serve_edges(project_graph, layers=(_edge("io", "domain"),))
        with (
            patch.object(sys, "argv", ["generate_architecture", "--check"]),
            patch("pathlib.Path.is_file", Mock(return_value=False)),
            self.assertRaises(SystemExit) as raised,
        ):
            main()
        self.assertIn("docs/architecture.md out of date, run `just architecture` to regenerate", str(raised.exception))

    @kills.replace(
        _packages,
        "(parts := PurePosixPath(label).parts)[0] == _PACKAGE and len(parts)",
        "len(parts := PurePosixPath(label).parts)",
        "a folder outside the package of the layers gets a section, as if it were a layer",
    )
    @patch("tools.generate_architecture.write_or_check")
    def test_the_document_draws_every_layer_and_package_below_the_layers(
        self, write_or_check: Mock, project_graph: Mock
    ):
        """Test that each layer and package below one gets a section, by path, whether its modules import each other."""
        _serve_edges(
            project_graph,
            layers=(_edge("io", "domain"),),
            modules=(
                _edge("sources/github/refs.py", "sources/github/api.py"),
                _edge("package_managers/uv/lock.py", "package_managers/uv/uv.py"),
                _edge("package_managers/uv/lock.py", "sources/github/api.py"),
                _edge("package_managers/maven/reactor.py", "io/process.py"),
            ),
            files=("update_time/formats/xml.py", "mutation_time/checks/mutation.py"),
        )
        main()
        document = next(iter(write_or_check.call_args.args[0].values()))
        self.assertEqual(
            _TEST_HEADING_PATTERN.findall(document),
            [
                ("formats", "layer"),
                ("io", "layer"),
                ("package_managers", "layer"),
                ("package_managers/maven", "package"),
                ("package_managers/uv", "package"),
                ("sources", "layer"),
                ("sources/github", "package"),
            ],
        )
        self.assertEqual(
            _TEST_DIAGRAM_PATTERN.findall(document),
            [
                "flowchart TD\n  io --> domain\n",
                "flowchart TD\n  xml\n",
                "flowchart TD\n  process\n",
                "flowchart TD\n  maven\n  uv\n",
                "flowchart TD\n  reactor\n",
                "flowchart TD\n  lock --> uv\n",
                "flowchart TD\n  github\n",
                "flowchart TD\n  refs --> api\n",
            ],
        )

    @patch("tools.generate_architecture.write_or_check")
    def test_a_layers_section_comes_before_its_packages_and_draws_each_as_one_node(
        self, write_or_check: Mock, project_graph: Mock
    ):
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
        main()
        document = next(iter(write_or_check.call_args.args[0].values()))
        self.assertEqual(
            _TEST_HEADING_PATTERN.findall(document),
            [("domain", "layer"), ("io", "layer"), ("sources", "layer"), ("sources/github", "package")],
        )
        self.assertEqual(
            _TEST_DIAGRAM_PATTERN.findall(document),
            [
                "flowchart TD\n  io --> domain\n",
                "flowchart TD\n  marker --> name\n",
                "flowchart TD\n  fetch\n",
                "flowchart TD\n  oci --> github\n",
                "flowchart TD\n  refs --> api\n",
            ],
        )


def _serve_edges(
    project_graph: Mock,
    *,
    layers: tuple[GraphReportEdge, ...],
    modules: tuple[GraphReportEdge, ...] = (),
    files: tuple[str, ...] = (),
) -> None:
    """Have the project graph report the edges between the layers, and the modules and their edges where it is not.

    The modules are the files the edges join, as the graph lists every file an import touches, and the other files.
    """
    project_graph.return_value.collapse_to_folder_depth.return_value.snapshot.return_value.edges = layers
    project_graph.return_value.snapshot.return_value.edges = modules
    labels = dict.fromkeys([*(label for edge in modules for label in (edge.source, edge.target)), *files])
    project_graph.return_value.snapshot.return_value.nodes = tuple(
        GraphReportNode(id=f"n{index}", label=label) for index, label in enumerate(labels)
    )
