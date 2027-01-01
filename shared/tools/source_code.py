"""The syntax trees of Python source code, each parsed once, and the assignments in them."""

import ast
from functools import cache
lazy from collections.abc import Iterator


@cache
def syntax_nodes(source: str) -> tuple[ast.AST, ...]:
    """Return every node of the source's syntax tree, walking each source once."""
    return tuple(ast.walk(syntax_tree(source)))


@cache
def syntax_tree(source: str) -> ast.Module:
    """Return the syntax tree of the source, parsing each source once."""
    return ast.parse(source)


def module_level_assignments(tree: ast.Module) -> Iterator[tuple[list[ast.expr], ast.expr | None]]:
    """Yield the targets and assigned value of each module-level assignment, annotated or not.

    An annotation without a value (`NAME: int`) assigns nothing, so its value is None.
    """
    for node in tree.body:
        if isinstance(node, ast.Assign):
            yield node.targets, node.value
        elif isinstance(node, ast.AnnAssign):
            yield [node.target], node.value
