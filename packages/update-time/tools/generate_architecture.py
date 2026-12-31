"""Generate docs/architecture.md, which draws the layers of the package, and the modules of each layer and package."""

from collections import Counter
from functools import partial
from math import lcm
from pathlib import Path, PurePosixPath
from typing import Final
lazy from collections.abc import Callable, Collection, Iterable, Mapping

from archunitpython.graph import project_graph
lazy from archunitpython.graph.graph_reporter import GraphReportEdge

_ROOT: Final[Path] = Path(__file__).parents[1]
_ARCHITECTURE: Final[Path] = _ROOT / "docs" / "architecture.md"

# The package whose folders are the layers, and the folder depth that collapses each module into its layer.
_PACKAGE: Final[str] = "update_time"
_LAYER_DEPTH: Final[int] = 2

_INTRODUCTION: Final[str] = (
    "# Architecture\n\n"
    "The package has a folder per layer. The blocks stack the layers, with the outermost layer on top. The "
    "architecture tests in `tests/update_time/test_architecture.py` let a layer import only the layers further in. "
    "Layers that share a row do not import each other.\n"
)

_IMPORTS: Final[str] = (
    "In the next diagram, an arrow points from a layer to a layer it imports. Each layer, and each package below a "
    "layer, gets a diagram of its modules too. There, an arrow points from a module to another module that it imports, "
    "and a nested package is one node. The sections run from the outermost layer to the innermost, and the packages of "
    "a layer follow it.\n"
)


def write_architecture() -> None:
    """Write the document."""
    graph = project_graph(str(_ROOT / "src"))
    layer_edges = tuple(graph.collapse_to_folder_depth(_LAYER_DEPTH).snapshot().edges)
    imports = {(_layer(edge.source), _layer(edge.target)) for edge in layer_edges}
    heights = {layer: _height(layer, imports) for layer in {*pair for pair in imports}}
    layers = [_section(_INTRODUCTION, _blocks(heights)), _section(_IMPORTS, _diagram(layer_edges, _layer))]
    snapshot = graph.snapshot()
    modules, files = tuple(snapshot.edges), tuple(node.label for node in snapshot.nodes)
    packages = [
        _section(_package_heading(package), _package_diagram(modules, files, package))
        for package in _outermost_first(_packages(files), heights)
    ]
    _ARCHITECTURE.write_text("\n".join([*layers, *packages]))


def _layer(label: str) -> str:
    """Return the layer a folder of the package is, named without the package."""
    return label.removeprefix(f"{_PACKAGE}/")


def _height(layer: str, imports: Collection[tuple[str, str]]) -> int:
    """Return how many imports the longest chain from the layer to an innermost layer has."""
    return max((1 + _height(imported, imports) for importer, imported in imports if importer == layer), default=0)


def _section(text: str, diagram: str) -> str:
    """Return the text with the diagram below it, in a Mermaid fence."""
    return f"{text}\n```mermaid\n{diagram}```\n"


def _blocks(heights: Mapping[str, int]) -> str:
    """Return the Mermaid block diagram of the layers, outermost on top, with the layers of one height in one row."""
    row_lengths = Counter(heights.values())
    columns = lcm(*row_lengths.values())
    blocks = [
        f"  {layer}:{columns // row_lengths[heights[layer]]}" for layer in _outermost_first(sorted(heights), heights)
    ]
    return f"{'\n'.join(['block-beta', f'  columns {columns}', *blocks])}\n"


def _diagram(edges: Iterable[GraphReportEdge], node: Callable[[str], str], nodes: Iterable[str] = ()) -> str:
    """Return the Mermaid flowchart of the edges, top down, with one arrow from each node to each node it imports.

    Each of the nodes that no arrow touches is drawn on a line of its own, after the arrows.
    """
    edges = tuple(edges)
    arrows = dict.fromkeys(f"  {node(edge.source)} --> {node(edge.target)}" for edge in edges)
    drawn = {node(label) for edge in edges for label in (edge.source, edge.target)}
    alone = [f"  {name}" for name in nodes if name not in drawn]
    return f"{'\n'.join(['flowchart TD', *arrows, *alone])}\n"


def _package_heading(package: str) -> str:
    """Return the heading of the package's section, a level below the heading of the layer or package holding it.

    A horizontal line sets the section of a layer apart from the one above it.
    """
    depth = package.count("/")
    line, kind = ("", "package") if depth else ("---\n\n", "layer")
    return f"{line}{'#' * (depth + 2)} The `{package}` {kind}\n"


def _package_diagram(edges: Iterable[GraphReportEdge], files: Iterable[str], package: str) -> str:
    """Return the Mermaid flowchart of the nodes the files of the package are in, with the imports between them alone.

    The package's own `__init__.py` holds its docstring alone, so it is not drawn.
    """
    node = partial(_node_in, package=package)
    nodes = sorted({name for label in files if (name := node(label)) and name != "__init__"})
    inside = [
        edge for edge in edges if (source := node(edge.source)) and (target := node(edge.target)) and source != target
    ]
    return _diagram(inside, node, nodes)


def _node_in(label: str, package: str) -> str:
    """Return the module or the package that holds the file directly below the package, or nothing outside it."""
    prefix = f"{_PACKAGE}/{package}/"
    return PurePosixPath(label.removeprefix(prefix)).parts[0].removesuffix(".py") if label.startswith(prefix) else ""


def _outermost_first(packages: Iterable[str], heights: Mapping[str, int]) -> list[str]:
    """Return the packages by the height of their layer, highest first, keeping the order of those at one height."""
    return sorted(packages, key=lambda package: -heights.get(package.split("/")[0], 0))


def _packages(files: Iterable[str]) -> list[str]:
    """Return the layers, and the packages at any depth below a layer, that hold the files, by path."""
    return sorted(
        {
            "/".join(parts[1:end])
            for label in files
            if (parts := PurePosixPath(label).parts)[0] == _PACKAGE
            for end in range(2, len(parts))
        }
    )
