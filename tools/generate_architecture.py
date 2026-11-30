"""Generate docs/architecture.md, which draws the layers of the package, and the modules of each layer and package."""

from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from archunitpython.graph import project_graph

from tools.generated_files import write_or_check

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from archunitpython.graph.graph_reporter import GraphReportEdge

_ROOT: Final[Path] = Path(__file__).parents[1]
_ARCHITECTURE: Final[Path] = _ROOT / "docs" / "architecture.md"

# The package whose folders are the layers, and the folder depth that collapses each module into its layer.
_PACKAGE: Final[str] = "update_time"
_LAYER_DEPTH: Final[int] = 2

# How many folders deep a section's package lies: a layer, such as `sources`, or a package below one, such as
# `sources/github`.
_SECTION_DEPTHS: Final[tuple[int, ...]] = (1, 2)

_INTRODUCTION: Final[str] = (
    "# Architecture\n\n"
    "The package has a folder per layer. An arrow points from a layer to a layer it imports. The architecture tests in "
    "`tests/update_time/test_architecture.py` let a layer import only the layers ranked before it. Each layer, and "
    "each package below a layer, gets a diagram of its modules too. There, an arrow points from a module to another "
    "module that it imports, and a package below the layer is one node. Run `just architecture` to regenerate this "
    "document.\n"
)


def _layer(label: str) -> str:
    """Return the layer a folder of the package is, named without the package."""
    return label.removeprefix(f"{_PACKAGE}/")


def _diagram(edges: Iterable[GraphReportEdge], node: Callable[[str], str], nodes: Iterable[str] = ()) -> str:
    """Return the Mermaid flowchart of the edges, top down, with one arrow from each node to each node it imports.

    Each of the nodes that no arrow touches is drawn on a line of its own, after the arrows.
    """
    edges = tuple(edges)
    arrows = dict.fromkeys(f"  {node(edge.source)} --> {node(edge.target)}" for edge in edges)
    drawn = {node(label) for edge in edges for label in (edge.source, edge.target)}
    alone = [f"  {name}" for name in nodes if name not in drawn]
    return f"{'\n'.join(['flowchart TD', *arrows, *alone])}\n"


def _packages(files: Iterable[str]) -> list[str]:
    """Return the layers, and the packages below a layer, that hold the files, by path."""
    return sorted(
        {
            "/".join(parts[1 : depth + 1])
            for label in files
            for depth in _SECTION_DEPTHS
            if (parts := PurePosixPath(label).parts)[0] == _PACKAGE and len(parts) > depth + 1
        }
    )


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


def _package_heading(package: str) -> str:
    """Return the heading of the package's section, which names the package by its path, and says if it is a layer."""
    return f"## The `{package}` {'package' if '/' in package else 'layer'}\n"


def _section(text: str, diagram: str) -> str:
    """Return the text with the diagram below it, in a Mermaid fence."""
    return f"{text}\n```mermaid\n{diagram}```\n"


def main() -> None:
    """Write the document, or, given `--check`, report it when it is out of date without writing it."""
    graph = project_graph(str(_ROOT / "src"))
    layers = _diagram(graph.collapse_to_folder_depth(_LAYER_DEPTH).snapshot().edges, _layer)
    snapshot = graph.snapshot()
    modules, files = tuple(snapshot.edges), tuple(node.label for node in snapshot.nodes)
    packages = [
        _section(_package_heading(package), _package_diagram(modules, files, package)) for package in _packages(files)
    ]
    write_or_check({_ARCHITECTURE: "\n".join([_section(_INTRODUCTION, layers), *packages])}, _ROOT, "just architecture")


if __name__ == "__main__":
    main()
