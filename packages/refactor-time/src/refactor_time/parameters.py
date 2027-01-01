"""Find the parameters of the functions in Python files."""

import ast
import re
import symtable
from dataclasses import dataclass
from typing import cast
lazy from collections.abc import Collection, Iterable

from .definitions import SourceFile, matching_names, qualified_name, source_file, statements
from .language_server import Position


def find_parameter(name: str, defined: Collection[str], known: dict[str, Parameter]) -> Parameter | None:
    """Return the known parameter that the name stands for, or nothing where the name stands for a definition.

    A parameter needs at least the name of its function in front.
    """
    if matching_names(name, defined):
        return None
    candidates = known if "." in name else {}
    return candidates[qualified_name(name, candidates)]


def parameters(files: Iterable[SourceFile]) -> dict[str, Parameter]:
    """Return the parameters of the functions in the files, each by the function's qualified name and its own."""
    found: dict[str, Parameter] = {}
    for file in files:
        for prefix, node in statements(file.tree.body):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                function = f"{file.module}.{prefix}{node.name}"
                for argument in _arguments(node.args):
                    earlier = found.get(f"{function}.{argument.arg}")
                    found[f"{function}.{argument.arg}"] = Parameter(
                        function=function,
                        name=argument.arg,
                        position=file.position(argument.lineno, argument.col_offset),
                        definition=node,
                        file=file,
                        overloads=[*earlier.overloads, earlier.position] if earlier else [],
                    )
    return found


def _arguments(signature: ast.arguments) -> list[ast.arg]:
    """Return the parameters in the signature, of every kind. The defaults are children of the signature as well."""
    return [child for child in ast.iter_child_nodes(signature) if isinstance(child, ast.arg)]


@dataclass(frozen=True, slots=True, kw_only=True)
class Parameter:
    """A parameter of a function or a method."""

    function: str  # The qualified name
    name: str
    position: Position
    definition: ast.FunctionDef | ast.AsyncFunctionDef
    file: SourceFile
    overloads: list[Position]  # Where the earlier signatures of the function write the parameter

    @property
    def function_positions(self) -> set[Position]:
        """Return where the function is defined, in its file and in the stub beside it."""
        return {self.function_position} | ({self._in_stub.function_position} if self._in_stub else set())

    @property
    def function_position(self) -> Position:
        """Return where the function is defined, also where an assignment gives its name another value."""
        return self.file.definition_position(self.definition)

    @property
    def _in_stub(self) -> Parameter | None:
        """Return the parameter as the stub beside the file has it, if there is one."""
        stub = self.file.path.with_suffix(".pyi")
        in_stub = parameters([source_file(stub, self.file.module)]) if stub.is_file() else {}
        return in_stub.get(f"{self.function}.{self.name}")

    @property
    def is_of_protocol(self) -> bool:
        """Return whether the function is a method of a protocol, which a class can fit without inheriting from it."""
        return any(
            f"{self.file.module}.{prefix}{node.name}" == self.function.rpartition(".")[0]
            and any(ast.unparse(base).partition("[")[0].rpartition(".")[2] == "Protocol" for base in node.bases)
            for prefix, node in statements(self.file.tree.body)
            if isinstance(node, ast.ClassDef)
        )

    @property
    def is_of_constructor(self) -> bool:
        """Return whether the function makes an object of its class, so a call names the class."""
        return self.called != self.function

    @property
    def called(self) -> str:
        """Return the qualified name that a call of the function uses, which for a constructor is the class."""
        return self.function.removesuffix(".__init__").removesuffix(".__new__")

    @property
    def is_variable_keyword(self) -> bool:
        """Return whether the parameter takes the other keywords, as `**options` does."""
        return self.definition.args.kwarg is not None and self.definition.args.kwarg.arg == self.name

    @property
    def names_used(self) -> set[str]:
        """Return the names that the function uses, in its nested functions and classes as well."""
        scope = symtable.symtable(ast.unparse(self.definition), "", "exec")
        # The scope around the function holds those of its type parameters, its decorators, and its defaults as well:
        while scope.get_type() is not symtable.SymbolTableType.FUNCTION:
            scope = next(child for child in scope.get_children() if child.get_name() == self.definition.name)
        return _names_in(scope)

    @property
    def allows_other_keywords(self) -> bool:
        """Return whether a call can pass the parameter by its name, and a keyword of any other name as well."""
        return self.is_keyword and self.definition.args.kwarg is not None

    @property
    def is_keyword(self) -> bool:
        """Return whether a call can pass the parameter by its name."""
        arguments = self.definition.args
        return self.name in {argument.arg for argument in (*arguments.args, *arguments.kwonlyargs)}

    @property
    def mentions(self) -> list[Position]:
        """Return where the overloads, the docstring, the decorators, and the stub of the function hold the name."""
        return [*self.overloads, *self._docstring_mentions, *self._decorator_mentions, *self._stub_signatures]

    @property
    def _docstring_mentions(self) -> list[Position]:
        """Return where the docstring of the function holds the name of the parameter."""
        match self.definition.body[0]:
            case ast.Expr(value=ast.Constant(value=str()) as docstring):
                return [
                    Position(path=self.file.path, line=number, column=mention.start())
                    for number in range(docstring.lineno - 1, cast("int", docstring.end_lineno))
                    for mention in self._word.finditer(self.file.lines[number])
                ]
        return []

    @property
    def _word(self) -> re.Pattern[str]:
        """Return the pattern of the name of the parameter as a whole word."""
        return re.compile(rf"\b{self.name}\b")

    @property
    def _decorator_mentions(self) -> list[Position]:
        """Return the position of each string in the decorators that holds the name, such as one pytest matches."""
        nodes = [node for decorator in self.definition.decorator_list for node in ast.walk(decorator)]
        return [
            self.file.position(node.lineno, node.col_offset)
            for node in nodes
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and self._word.search(node.value)
        ]

    @property
    def _stub_signatures(self) -> list[Position]:
        """Return where the stub beside the file writes the parameter, in each signature of the function."""
        return [*self._in_stub.overloads, self._in_stub.position] if self._in_stub else []


def _names_in(scope: symtable.SymbolTable) -> set[str]:
    """Return the names that the functions and the classes in the scope use, and its own where it is one of those."""
    is_body = scope.get_type() in (symtable.SymbolTableType.FUNCTION, symtable.SymbolTableType.CLASS)
    return set(scope.get_identifiers() if is_body else ()).union(*map(_names_in, scope.get_children()))
