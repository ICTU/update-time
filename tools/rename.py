"""Rename a name and every reference to it in the files named, and fail when a file is left holding the old one."""

import ast
import dataclasses
import re
import subprocess  # nosec
import sys
from fnmatch import fnmatch
from functools import partial
from pathlib import Path, PurePath
from typing import Final, override
lazy from collections.abc import Callable, Iterable

import libcst
from libcst.codemod import CodemodContext
from libcst.codemod.commands.rename import RenameCommand
from libcst.helpers import get_full_name_for_node
from libcst.metadata import (
    ImportAssignment,
    MetadataWrapper,
    ParentNodeProvider,
    PositionProvider,
    QualifiedNameProvider,
    ScopeProvider,
)

# What the rename exits with when it did not land, so the recipe that runs it stops.
_FAILED: Final[int] = 1

# A name as prose refers to one, in the backticks the docstrings and the documentation quote it in.
_MENTION: Final[re.Pattern[str]] = re.compile(r"`([\w.]+)`")

# Where the prose that can mention a renamed name lives, which is rarely the files the rename was given.
_PROSE_ROOTS: Final[tuple[str, ...]] = ("src", "tests", "tools", "docs", ".claude")


def _surviving_occurrences(name: str, source: str) -> list[int]:
    """Return the lines of the source where the name is an identifier, each line once however often it occurs."""
    lines = (_occurrence_line(node, name) for node in ast.walk(ast.parse(source)))
    return sorted({line for line in lines if line is not None})


def _occurrence_line(node: ast.AST, name: str) -> int | None:
    """Return the line where the node uses the name as an identifier, or None where it does not use it.

    A reference, an attribute, and a definition carry the name directly, while an import carries it as the name
    imported or as the name it is bound to. Anywhere else it is text, which a rename leaves.
    """
    match node:
        case (
            ast.Name(id=carried)
            | ast.Attribute(attr=carried)
            | ast.FunctionDef(name=carried)
            | ast.AsyncFunctionDef(name=carried)
            | ast.ClassDef(name=carried)
        ):
            return node.lineno if carried == name else None
        case ast.alias(name=imported, asname=bound):
            return node.lineno if name in (imported.rsplit(".", 1)[-1], bound) else None
        case _:
            return None


class _ReferenceFinder(libcst.CSTVisitor):
    """Find the lines where a name still refers to what sits at module level, rather than to a local of that name."""

    METADATA_DEPENDENCIES = (ParentNodeProvider, PositionProvider, ScopeProvider)

    def __init__(self, name: str) -> None:
        """Remember the name to look for."""
        super().__init__()
        self._name = name
        self.lines: set[int] = set()

    @override
    def visit_Name(self, node: libcst.Name) -> None:
        """Record the line of the name where it refers to what sits at module level.

        An attribute does where the code reads it through an import. Another name does unless a function or a class
        binds it between the name and the module.
        """
        if node.value != self._name:
            return
        parent = self.get_metadata(ParentNodeProvider, node, None)
        if isinstance(parent, libcst.Attribute) and parent.attr is node:
            refers = self._read_through_an_import(parent)
        else:
            refers = not self._bound_locally(node)
        if refers:
            self.lines.add(self.get_metadata(PositionProvider, node).start.line)

    def _read_through_an_import(self, attribute: libcst.Attribute) -> bool:
        """Return whether the attribute is read through a name an import binds, as a module's name is."""
        root = attribute.value
        while isinstance(root, libcst.Attribute):
            root = root.value
        if not isinstance(root, libcst.Name) or (scope := self.get_metadata(ScopeProvider, root, None)) is None:
            return False
        return any(isinstance(assignment, ImportAssignment) for assignment in scope[root.value])

    def _bound_locally(self, node: libcst.Name) -> bool:
        """Return whether a scope between the name and the module binds the name, as a parameter or a local does."""
        scope = self.get_metadata(ScopeProvider, node, None)
        while scope is not None and scope is not scope.globals:
            if self._name in scope.assignments:
                return True
            scope = scope.parent
        return False


def _surviving_references(name: str, source: str) -> list[int]:
    """Return the lines of the source where the name still refers to what sits at module level."""
    finder = _ReferenceFinder(name)
    MetadataWrapper(libcst.parse_module(source).visit(_EagerImports())).visit(finder)
    return sorted(finder.lines)


# An import as the source spells it, such as `from .m` or `import a.b`, and how many such imports precede it, plus one.
type _ImportKey = tuple[str, int]


class _ImportCounter(libcst.CSTTransformer):
    """Tell the imports of a module apart by what they import, and by how many imports alike precede each."""

    def __init__(self) -> None:
        """Start before the module's first import."""
        super().__init__()
        self._preceding: dict[str, int] = {}

    def key(self, node: libcst.Import | libcst.ImportFrom | libcst.LazyImport | libcst.LazyImportFrom) -> _ImportKey:
        """Return the key of the import, the next one in the module."""
        if isinstance(node, (libcst.Import, libcst.LazyImport)):
            spelling = f"import {', '.join(get_full_name_for_node(alias.name) or '' for alias in node.names)}"
        else:
            module = get_full_name_for_node(node.module) if node.module else ""
            spelling = f"from {'.' * len(node.relative)}{module}"
        self._preceding[spelling] = self._preceding.get(spelling, 0) + 1
        return spelling, self._preceding[spelling]


def _as_kind[Kind: libcst.CSTNode](node: libcst.CSTNode, kind: type[Kind]) -> Kind:
    """Return the import as the other kind, lazy or eager, with what both kinds hold kept as it was."""
    return kind(
        **{field.name: getattr(node, field.name) for field in dataclasses.fields(kind) if hasattr(node, field.name)}
    )


class _EagerImports(_ImportCounter):
    """Make each lazy import eager, since LibCST's scope analysis does not read the names a lazy import binds."""

    def __init__(self) -> None:
        """Start with no lazy import seen."""
        super().__init__()
        self.lazy: set[_ImportKey] = set()

    @override
    def leave_Import(self, original_node: libcst.Import, updated_node: libcst.Import) -> libcst.Import:
        """Return the import as it is, counted."""
        self.key(original_node)
        return updated_node

    @override
    def leave_ImportFrom(self, original_node: libcst.ImportFrom, updated_node: libcst.ImportFrom) -> libcst.ImportFrom:
        """Return the import as it is, counted."""
        self.key(original_node)
        return updated_node

    @override
    def leave_LazyImport(self, original_node: libcst.LazyImport, updated_node: libcst.LazyImport) -> libcst.Import:
        """Return the import made eager, remembered as lazy."""
        self.lazy.add(self.key(original_node))
        return _as_kind(updated_node, libcst.Import)

    @override
    def leave_LazyImportFrom(
        self, original_node: libcst.LazyImportFrom, updated_node: libcst.LazyImportFrom
    ) -> libcst.ImportFrom:
        """Return the import made eager, remembered as lazy."""
        self.lazy.add(self.key(original_node))
        return _as_kind(updated_node, libcst.ImportFrom)


class _LazyImports(_ImportCounter):
    """Make the imports that were lazy lazy again."""

    def __init__(self, lazy: set[_ImportKey]) -> None:
        """Remember which imports were lazy."""
        super().__init__()
        self._lazy = lazy

    @override
    def leave_Import(
        self, original_node: libcst.Import, updated_node: libcst.Import
    ) -> libcst.Import | libcst.LazyImport:
        """Return the import made lazy where it was lazy, or as it is otherwise."""
        return _as_kind(updated_node, libcst.LazyImport) if self.key(original_node) in self._lazy else updated_node

    @override
    def leave_ImportFrom(
        self, original_node: libcst.ImportFrom, updated_node: libcst.ImportFrom
    ) -> libcst.ImportFrom | libcst.LazyImportFrom:
        """Return the import made lazy where it was lazy, or as it is otherwise."""
        return _as_kind(updated_node, libcst.LazyImportFrom) if self.key(original_node) in self._lazy else updated_node


def _stale_mentions(name: str, files: Iterable[Path]) -> list[str]:
    """Return where the files mention the name in backticks, which a rename leaves as it found them.

    A rename resolves the name against each module's scopes, so prose about it is left alone — rightly, since the
    same word is a parameter or a local elsewhere and means something else there.
    """
    return [f"{path}:{line}" for path in files for line in _mentioned_lines(name, _prose(path))]


def _prose(path: Path) -> str:
    """Return the file's text, or none where git lists a file the working tree no longer holds."""
    try:
        return path.read_text()
    except FileNotFoundError:
        return ""


def _mentioned_lines(name: str, text: str) -> list[int]:
    """Return the lines of the text that mention the name in backticks, qualified or bare."""
    return [
        number
        for number, line in enumerate(text.splitlines(), start=1)
        if any(mention.rsplit(".", 1)[-1] == name for mention in _MENTION.findall(line))
    ]


def _prose_files() -> list[Path]:
    """Return every version-controlled file whose prose can mention a name."""
    command = ["git", "ls-files", "-z", *_PROSE_ROOTS]
    listed = subprocess.run(command, check=False, capture_output=True, text=True).stdout  # noqa: S603 # nosec
    tracked = (Path(entry) for entry in listed.split("\0") if entry)
    prose_files = ("*.py", "*.md", "*.in")
    return [path for path in tracked if any(fnmatch(path.name, pattern) for pattern in prose_files)]


class _InPlaceRenameCommand(RenameCommand):
    """Rename a name as `RenameCommand` does, but in place where a line imports it or its module reaches it.

    `RenameCommand` deletes the name from such a line and imports the new name at the top of the module instead. That
    moves an import out of the `if TYPE_CHECKING:` block it sat in, and drops the trailing comma of an import that
    names several names.
    """

    @override
    def leave_ImportFrom(
        self, original_node: libcst.ImportFrom, updated_node: libcst.ImportFrom
    ) -> libcst.Import | libcst.ImportFrom:
        """Return the import with the old name renamed in place where it imports that name, its alias dropped."""
        names = updated_node.names
        if updated_node.module is None or isinstance(names, libcst.ImportStar):
            return super().leave_ImportFrom(original_node, updated_node)
        module = "." * len(updated_node.relative) + (get_full_name_for_node(updated_node.module) or "")
        matches = [f"{module}.{get_full_name_for_node(alias.name)}" == self.old_name for alias in names]
        if not any(matches):
            return super().leave_ImportFrom(original_node, updated_node)
        self.bypass_import = True  # The import stands renamed, so `leave_Module` does not import the new name again
        for alias, match in zip(names, matches, strict=True):
            if match and (bound := alias.evaluated_alias) is not None:
                # What the alias stands for, so `leave_Name` renames a reference to the alias as one to the name
                self.as_name = (bound, alias.evaluated_name)
        new_name = libcst.Name(self.new_name.rpartition(".")[-1])
        renamed = [
            alias.with_changes(name=new_name, asname=None) if match else alias
            for alias, match in zip(names, matches, strict=True)
        ]
        return updated_node.with_changes(names=renamed)

    @override
    def leave_Attribute(
        self, original_node: libcst.Attribute, updated_node: libcst.Attribute
    ) -> libcst.Name | libcst.Attribute:
        """Return the attribute with the old name renamed where the code reads it through its module's name.

        `RenameCommand` imports the new name directly instead, which a local of that name can then shadow. A node
        without a qualified name sits inside an import statement, which `RenameCommand` renames as it does.
        """
        qualified = self.get_metadata(QualifiedNameProvider, original_node, set())
        if qualified and QualifiedNameProvider.has_name(self, original_node, self.old_name):
            self.bypass_import = True  # The module's name still reaches the new name, so `leave_Module` imports nothing
            return updated_node.with_changes(attr=libcst.Name(self.new_name.rpartition(".")[-1]))
        return super().leave_Attribute(original_node, updated_node)


def _renamed(old: str, new: str, source: str, context: CodemodContext | None = None) -> str:
    """Return the source with the old name renamed to the new one, resolved against the source's own scopes.

    A source that never uses the old name stays as it is. `RenameCommand` would import the new name into it when the
    source imports the old name's module. A source holding a relative import needs the context naming its package.
    A lazy import is renamed as an eager one, and stays lazy.
    """
    command = _InPlaceRenameCommand(context or CodemodContext(), old, new)
    eager = _EagerImports()
    renamed = command.transform_module(libcst.parse_module(source).visit(eager)).visit(_LazyImports(eager.lazy))
    return renamed.code if _surviving_occurrences(old.rpartition(".")[-1], source) else source


class _AttributeRenamer(libcst.CSTTransformer):
    """Rename each attribute, keyword argument, and method of one name, whatever it belongs to, and leave the rest."""

    def __init__(self, old: str, new: str) -> None:
        """Remember the name to rename, and what to rename it to."""
        super().__init__()
        self._old, self._new = old, new

    @override
    def visit_Import(self, node: libcst.Import) -> bool:
        """Leave an import as it is, since the dotted names it holds are modules rather than attributes."""
        return False

    @override
    def visit_ImportFrom(self, node: libcst.ImportFrom) -> bool:
        """Leave a `from` import as it is, since the dotted name it holds is a module rather than an attribute."""
        return False

    @override
    def visit_LazyImport(self, node: libcst.LazyImport) -> bool:
        """Leave a lazy import as it is, since the dotted names it holds are modules rather than attributes."""
        return False

    @override
    def visit_LazyImportFrom(self, node: libcst.LazyImportFrom) -> bool:
        """Leave a lazy `from` import as it is, since the dotted name it holds is a module rather than an attribute."""
        return False

    @override
    def leave_Attribute(self, original_node: libcst.Attribute, updated_node: libcst.Attribute) -> libcst.Attribute:
        """Return the attribute renamed when it carries the old name, or as it is otherwise."""
        return updated_node.with_changes(attr=self._renamed(original_node.attr))

    def _renamed(self, node: libcst.BaseExpression) -> libcst.BaseExpression:
        """Return the new name when the node is the old name, or the node as it is otherwise."""
        return libcst.Name(self._new) if isinstance(node, libcst.Name) and node.value == self._old else node

    @override
    def leave_Arg(self, original_node: libcst.Arg, updated_node: libcst.Arg) -> libcst.Arg:
        """Return the argument renamed when its keyword is the old name, or as it is otherwise."""
        if original_node.keyword is None:
            return updated_node
        return updated_node.with_changes(keyword=self._renamed(original_node.keyword))

    @override
    def leave_ClassDef(self, original_node: libcst.ClassDef, updated_node: libcst.ClassDef) -> libcst.ClassDef:
        """Return the class with its members of the old name renamed."""
        body = [self._renamed_member(statement) for statement in updated_node.body.body]
        return updated_node.with_changes(body=updated_node.body.with_changes(body=body))

    def _renamed_member(
        self, statement: libcst.BaseStatement | libcst.BaseSmallStatement
    ) -> libcst.BaseStatement | libcst.BaseSmallStatement:
        """Return the class body's statement with the method it defines or the attributes it sets renamed."""
        if isinstance(statement, libcst.FunctionDef):
            decorators = [self._renamed_decorator(decorator) for decorator in statement.decorators]
            return statement.with_changes(name=self._renamed(statement.name), decorators=decorators)
        if isinstance(statement, libcst.SimpleStatementLine):
            return statement.with_changes(body=[self._renamed_assignment(small) for small in statement.body])
        return statement

    def _renamed_decorator(self, decorator: libcst.Decorator) -> libcst.Decorator:
        """Return the decorator with the property it extends renamed, as `@old.setter` extends `old`."""
        if isinstance(expression := decorator.decorator, libcst.Attribute):
            return decorator.with_changes(decorator=expression.with_changes(value=self._renamed(expression.value)))
        return decorator

    def _renamed_assignment(self, statement: libcst.BaseSmallStatement) -> libcst.BaseSmallStatement:
        """Return the statement with the attribute it sets renamed, when it is an assignment."""
        if isinstance(statement, libcst.AnnAssign):
            return statement.with_changes(target=self._renamed(statement.target))
        if isinstance(statement, libcst.Assign):
            targets = [target.with_changes(target=self._renamed(target.target)) for target in statement.targets]
            return statement.with_changes(targets=targets)
        return statement


def _renamed_attributes(old: str, new: str, _path: str, source: str) -> str:
    """Return the source with each attribute, keyword argument, and method of the old name renamed to the new one."""
    bare_old, bare_new = old.rpartition(".")[-1], new.rpartition(".")[-1]
    return libcst.parse_module(source).visit(_AttributeRenamer(bare_old, bare_new)).code


def _renamed_module_level(old: str, new: str, path: str, source: str) -> str:
    """Return the source with the module-level name renamed, spelled the way the file at the path reaches it.

    A file can also reach the name by a relative import, so it is renamed in that spelling as well, in the context of
    its own package, which the relative import is resolved against.
    """
    renamed = _renamed(*_names_for(path, old, new), source)
    if (relative := _relative_names(path, old, new)) is None:
        return renamed
    context = CodemodContext(full_package_name=PurePath(path).parent.as_posix().replace("/", "."))
    return _renamed(*relative, renamed, context)


def _relative_names(path: str, old: str, new: str) -> tuple[str, str] | None:
    """Return the pair of names spelled as a relative import in the file at the path reaches them.

    The import climbs from the file's package to the nearest package that holds the old name's module or is it. The
    pair is None where the old name is bare, or where its module lies outside every package above the file.
    """
    module, _, bare_old = old.rpartition(".")
    parts = module.split(".")
    for level, package in enumerate(PurePath(path).parents, start=1):
        for end in range(len(parts), 0, -1):
            if _is_module(f"{package.as_posix()}/__init__.py", ".".join(parts[:end])):
                relative = "." * level + ".".join(parts[end:])
                separator = "." if end < len(parts) else ""
                return f"{relative}{separator}{bare_old}", f"{relative}{separator}{new.rpartition('.')[-1]}"
    return None


def _names_for(path: str, old: str, new: str) -> tuple[str, str]:
    """Return the pair of names to rename the file at the path with, both spelled the way it reaches them.

    LibCST reads the new name the way it reads the old, taking the module to import from out of it, so the two are
    spelled alike: a new name given bare beside a qualified old one leaves that module empty, which LibCST fails to
    parse.
    """
    bare_new = new.rpartition(".")[-1]
    if (inside := _inside_module(path, old)) is not None:
        return inside, bare_new
    module = old.rpartition(".")[0]
    return old, f"{module}.{bare_new}" if module else bare_new


def _inside_module(path: str, old: str) -> str | None:
    """Return the name inside the module the file at the path is, such as `Class.method`, or None for another file."""
    parts = old.split(".")
    for end in range(len(parts) - 1, 0, -1):
        if _is_module(path, ".".join(parts[:end])):
            return ".".join(parts[end:])
    return None


def _is_module(path: str, module: str) -> bool:
    """Return whether the file at the path is the module, so the definitions the module holds sit in it.

    The path is read as the dotted module it spells, which the module ends it with wherever the package root sits:
    `src/update_time/io/log.py` is the module `update_time.io.log`, `tools/rename.py` is `tools.rename`, and
    `tools/__init__.py` is `tools`.
    """
    dotted = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    return bool(module) and (dotted == module or dotted.endswith(f".{module}"))


def _report(message: str) -> None:
    """Write the message to standard error, where what stops a rename is reported."""
    sys.stderr.write(f"Error: {message}\n")


def _renamed_sources(sources: dict[str, str], rename: Callable[[str, str], str]) -> dict[str, str] | None:
    """Return each source renamed, or None where one of them could not be, which is reported.

    A rename is turned down for a source LibCST cannot parse, and for an old name holding a colon.
    """
    renamed = {}
    for path, source in sources.items():
        try:
            renamed[path] = rename(path, source)
        except (libcst.ParserSyntaxError, ValueError) as reason:
            # Rendering a parse error's context can itself fail, so the report gives the message alone. A parser
            # error's message names the position. A tokenizer error's message names none.
            described = reason.message if isinstance(reason, libcst.ParserSyntaxError) else str(reason)
            _report(f"{path} could not be renamed: {described}")
            return None
    return renamed


def _survivors_message(name: str, left: list[str], changed: dict[str, str]) -> str:
    """Return what a rename a file is left holding the name after reports: where it survives, and what it left."""
    return (
        f"{name} survives at {', '.join(left)}; name every file that uses it, and use the fully qualified name "
        f"for a name defined in another module\nNo file was written; a rename that lands writes {', '.join(changed)}"
    )


def main() -> int:
    """Rename the name over the files named on the command line, and report a rename that did not land."""
    old, new, *paths = sys.argv[1:]
    # A bare name always names its module, and a qualified one has to name a module among the files.
    if "." in old and all(_inside_module(path, old) is None for path in paths):
        _report(f"none of the files given is a module that {old} names; add the file that defines it")
        return _FAILED
    sources = {path: Path(path).read_text() for path in paths}
    member = any((name := _inside_module(path, old)) is not None and "." in name for path in paths)
    # A member is renamed by its bare name in every source, a module-level name as each file reaches it.
    rename = partial(_renamed_attributes if member else _renamed_module_level, old, new)
    if (renamed := _renamed_sources(sources, rename)) is None:
        return _FAILED
    changed = {path: source for path, source in renamed.items() if source != sources[path]}
    if not changed:
        _report(f"nothing was renamed; check the spelling of {old}")
        return _FAILED
    name = old.rsplit(".", 1)[-1]
    left = (
        []
        if member
        else [f"{path}:{line}" for path, source in renamed.items() for line in _surviving_references(name, source)]
    )
    if left:
        _report(_survivors_message(name, left, changed))
        return _FAILED
    for path, source in changed.items():
        Path(path).write_text(source)
    if stale := _stale_mentions(name, _prose_files()):
        sys.stdout.write(f"Note: prose still mentions {name} at {', '.join(stale)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
