"""Make a test kill the mutations it is meant to kill, so that an ordinary test run keeps the evidence.

A decorated test runs its body, then runs again against each mutation it registers, and fails unless the mutation
breaks it. A mutation is applied in memory, so an interrupted run does not leave a source file broken.
"""

import ast
import functools
import importlib
import importlib.machinery
import importlib.util
import inspect
import itertools
import os
import re
import sys
import traceback
import types
import unittest
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, fields
from enum import Enum, StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, TypedDict, TypeVar, Unpack, cast, override
from unittest.mock import patch

if TYPE_CHECKING:  # simplint: ignore[up-type-checking-lazy-import] # _typeshed exists for the type checker alone
    from _typeshed import OptExcInfo


class _TestOutcome(Protocol):
    """What `unittest` records of a running test: whether it has failed so far."""

    success: bool


class _RunningTestCase(Protocol):
    """The state `unittest` keeps on a running test case, which its type stubs leave out."""

    _outcome: _TestOutcome
    _cleanups: list[
        tuple[
            Callable[..., object],  # simplint: ignore[callable-ellipsis] # a cleanup takes any arguments
            tuple[object, ...],  # simplint: ignore[imprecise-annotation] # a cleanup takes any arguments
            dict[str, object],  # simplint: ignore[imprecise-annotation] # a cleanup takes any arguments
        ]
    ]

    def id(self) -> str:
        """Return the test's name."""


class Registration(Protocol):
    """A decorator making the test it decorates kill a mutation."""

    def __call__(self, method: _Method, /) -> _Method:
        """Return the test, registering the mutation on it."""


# Holds the id of the test being re-run against its own mutation. That test must run its body and stop there:
# checking its mutations again would check them against themselves, without end. Only the test it names stands
# aside, so a decorated test the re-run reaches on its way is checked as usual. An environment variable rather than
# a global, because checking a mutation of this module drops it from `sys.modules` and imports it again.
_CHECKED_TEST: Final[str] = "_MUTATION_TIME_CHECKED_TEST"

# Set for the whole of a probe run, which applies a mutation of its own: the registered mutations stand aside,
# so that run's kill list holds the tests that failed on the mutation it was given.
CHECKS_OFF: Final[str] = "_MUTATION_TIME_CHECKS_OFF"

# The attribute of a decorated test that holds the mutations it registers. A `kills` stacked above finds it there
# and adds its mutation. A decorator written between the two holds a copy of it, since `functools.wraps` copies the
# attributes of whatever it wraps.
_REGISTERED: Final[str] = "_registered_mutations"

_Method = TypeVar("_Method", bound="Callable[..., object]")
_Value = TypeVar("_Value")


# A mutation changes the code of a module, or of a definition the module holds.
type _Anchor = (
    types.ModuleType
    | _Function
    | types.MethodType
    | property
    | functools.cached_property[Any]  # simplint: ignore[imprecise-annotation] # a property may cache any value
)


class _Function(Protocol):
    """A function or a method, carrying the module and the qualified name it was defined under."""

    __module__: str
    __qualname__: str


class _Outside(Enum):
    """What a test checks outside its table, for a mutation to name in place of a case."""

    OUTSIDE = "the checks outside the table"


OUTSIDE: Final[_Outside] = _Outside.OUTSIDE

# A mutation names a case of the test's table, or what the test checks outside it.
type _CaseName = str | _Outside

# A mutation declares the error it causes by the error's type and message, as Python prints them, or by its type alone.
type _DeclaredError = str | type[BaseException]

# A module's names, each bound to its value.
type _Namespace = dict[str, object]  # simplint: ignore[imprecise-annotation] # a name may bind any value

# A subTest's parameters.
type _Parameters = Mapping[str, object]  # simplint: ignore[imprecise-annotation] # a parameter may be any value


class Outcome(StrEnum):
    """What checking a mutation showed.

    KILLED and SURVIVED judge the test: it failed against the mutation, or it did not. STALE and BROKEN call for
    rewriting the mutation. Stale means the mutation was never applied, as when the anchor holds the snippet other
    than once, or the mutation names a case the test does not have exactly once. Broken means the mutated source did
    not import, or the test errored with an error the mutation does not declare.
    """

    KILLED = "killed"
    SURVIVED = "survived"
    STALE = "stale"
    BROKEN = "broken"


@dataclass(frozen=True, slots=True, kw_only=True)
class _Case:
    """A case of a test's table, known by the message and the parameters its subTest was given."""

    message: str | None
    params: _Parameters
    description: str  # What unittest prints for a case that fails: its message and its parameters

    def is_named(self, name: str) -> bool:
        """Return whether the name is the case's message, its description, or the value of its only parameter."""
        return name in (self.message, self.description) or list(self.params.values()) == [name]


@dataclass(frozen=True, slots=True, kw_only=True)
class _MutationResult:
    """What checking a mutation showed, and what went wrong where the outcome does not say.

    Stale and broken each have several causes, so a result of either carries the one that applied. A killed result
    carries the cases the test's table ran.
    """

    outcome: Outcome
    reason: str = ""
    cases: tuple[_Case, ...] = ()


# What a mutation pickles to: the names of its anchor's module and definition, and the values of its other fields. A
# declared type is given by its two names as well.
type _State = tuple[str, str, dict[str, tuple[str, str] | _CaseName | bool | None]]


@dataclass(frozen=True, slots=True, kw_only=True)
class Mutation:
    """A change to a source file, standing in for a regression, and the description a report gives of the change.

    A regression that crashes makes the test raise rather than fail, and so does a mutation that broke the test's
    scaffolding. Naming the error or its type in `raises` tells the two apart: the test kills the mutation by raising
    such an error, while any other error is reported as broken.

    A mutation that names a case of the test's table is judged on that case alone, whatever the other cases report.
    One that names `OUTSIDE` is judged on what the test checks outside its table.

    The anchor names the code to change: a module, or a class, function, method, classmethod, property or cached
    property the module holds. The qualified name reaches a member through its class, and only the source of the
    definition is changed. A module anchor is for a snippet that spans several definitions or lies outside them. A
    module anchor is stale when one function or method holds the snippet.
    """

    anchor: _Anchor
    old: str
    new: str
    change: str
    raises: _DeclaredError = ""
    case: _CaseName | None = None
    by_replace: bool = False  # Whether `kills.replace` registered the mutation

    def __getstate__(self) -> _State:
        """Return the anchor's names and the other fields' values, since a module or a property does not pickle.

        A declared type does not pickle once its module is reloaded, so its names stand in for it.
        """
        values = {
            attribute.name: getattr(self, attribute.name) for attribute in fields(self) if attribute.name != "anchor"
        }
        if not isinstance(self.raises, str):
            values["raises"] = (self.raises.__module__, self.raises.__qualname__)
        return self._module.__name__, self._qualified_name, values

    @property
    def _module(self) -> types.ModuleType:
        """Return the module whose source the mutation changes.

        A function anchor is resolved through `sys.modules`, so read this before a purge rather than after one.
        """
        anchor = self._unwrapped
        if isinstance(anchor, types.ModuleType):
            return anchor
        return sys.modules[anchor.__module__]

    @property
    def _unwrapped(self) -> types.ModuleType | _Function | types.MethodType:
        """Return the anchor in the form that carries its names: a property's getter, a cached property's function."""
        if isinstance(self.anchor, functools.cached_property):
            return cast("_Function", self.anchor.func)
        return cast("_Function", self.anchor.fget) if isinstance(self.anchor, property) else self.anchor

    @property
    def _qualified_name(self) -> str:
        """Return the qualified name of the definition the anchor names, or the empty string for a module anchor."""
        anchor = self._unwrapped
        return "" if isinstance(anchor, types.ModuleType) else anchor.__qualname__

    def __setstate__(self, state: _State) -> None:
        """Set the anchor and the declared type that their names lead to, and the other fields' values."""
        module, qualified_name, values = state
        object.__setattr__(self, "anchor", _object_named(module, qualified_name))
        for name, value in values.items():
            object.__setattr__(self, name, _object_named(*value) if isinstance(value, tuple) else value)

    @property
    def anchor_name(self) -> str:
        """Return the name a report calls the anchor by: the module's name, with the qualified name after it."""
        return ".".join(filter(None, (self._module.__name__, self._qualified_name)))

    @property
    def lines(self) -> range:
        """Return the numbers of the lines the snippet covers in its file, counted from one."""
        source = self._source()
        first = source.count("\n", 0, _occurrences(source, self._qualified_name, self.old)[0]) + 1
        return range(first, first + self.old.count("\n") + 1)

    def _source(self) -> str:
        """Return the source of the file the mutation changes."""
        try:
            return _READ_TEXT(Path(self.path))
        except OSError as error:
            raise StaleError(_reason(error)) from error

    @property
    def path(self) -> str:
        """Return the file the module was loaded from."""
        return self._module.__file__ or ""

    def check(self, test_name: str) -> _MutationResult:
        """Return what checking the mutation showed: whether the test or its case fails, or the file has moved on.

        Whatever the mutation is at fault for comes back as an outcome to report: a source it cannot be applied to,
        one that will not import. Anything else raises, since a defect in the checking is not the mutation's to
        answer for.
        """
        try:
            source = self._source()
            mutated = self._mutated(source)
        except StaleError as error:
            return _MutationResult(outcome=Outcome.STALE, reason=str(error))
        try:
            run = self._run_test(test_name, source, mutated)
        except _SourceError as error:
            return _MutationResult(outcome=Outcome.BROKEN, reason=str(error))
        try:
            failures, errors = self._reports(run)
        except StaleError as error:
            return _MutationResult(outcome=Outcome.STALE, reason=str(error))
        if errors and not self._declares(raised := errors[0][1]):
            return _MutationResult(outcome=Outcome.BROKEN, reason=raised)
        if not failures and not errors:
            return _MutationResult(outcome=Outcome.SURVIVED)
        return _MutationResult(outcome=Outcome.KILLED, cases=tuple(run.cases))

    def _mutated(self, source: str) -> str:
        """Return the source with the snippet replaced inside the anchor's span."""
        mutated = mutated_source(source, self._qualified_name, self.old, self.new)
        if not self._qualified_name and (function := _function_holding(source, self.old)):
            message = f"the snippet lies inside {function}, so anchor the mutation on {function}"
            raise StaleError(message)
        return mutated

    def _run_test(self, test_name: str, source: str, mutated: str) -> _RecordedRun:
        """Run the test against the mutated source, with the anchored function's definition swapped in place.

        A module anchor on module-level statements binding names, such as assignments, has those names swapped instead.
        Where the test does not fail against them, it runs again against the module executed afresh, since a name
        another module computes from a swapped one keeps its original value. Where nothing can be swapped, as for a
        class anchor or a mutated definition that does not parse, the test runs against the module executed afresh
        alone.
        """
        function = self._function()
        if function is None and (names := self._mutated_bindings(source, mutated)) is not None:
            result = self._run_test_with_names_bound(test_name, names)
            if self._failed_in(result):
                return result
            return self._run_test_afresh(test_name, mutated)
        mutated_function = None if function is None else self._mutated_function(source, mutated)
        if function is None or mutated_function is None:
            return self._run_test_afresh(test_name, mutated)
        original = _definition(function)
        try:
            _define(function, _definition(mutated_function))
        except ValueError:  # The code needs other free variables than the function has, such as a method's class.
            return self._run_test_afresh(test_name, mutated)
        try:
            return self._run_test_in_place(test_name)
        finally:
            _define(function, original)

    def _function(self) -> types.FunctionType | None:
        """Return the function whose code the mutation changes, or None for a module or a class anchor.

        A mutation of this module gets None as well: swapping its code in place would change the check that runs it.
        """
        anchor = self._unwrapped
        unbound = anchor.__func__ if isinstance(anchor, types.MethodType) else anchor
        function = inspect.unwrap(unbound) if callable(unbound) else unbound
        if not isinstance(function, types.FunctionType) or function.__module__ == __name__:
            return None
        return function

    def _mutated_bindings(self, source: str, mutated: str) -> _Namespace | None:
        """Return the names the module-level statements around the snippet bind, as the mutated source binds them.

        The later module-level statements that read one of those names, or a name such a statement binds, run again as
        well, so a name computed from a mutated one changes along with it.

        That is None for an anchor other than a module, for this module, and where one of the statements binds names
        that cannot be swapped, such as a class definition. It is None as well where the mutated statements do not
        parse or raise when executed.

        The statements run in the module's own namespace, so a function they define reads the module's globals, as
        the original does. The module gets its values back right after.
        """
        if self._qualified_name or self._module.__name__ == __name__:
            return None
        start = _occurrences(source, "", self.old)[0]
        try:
            statements = _statements_overlapping(mutated, start, start + len(self.new))
        except SyntaxError:
            return None
        swapped = {*(_names_bound(statement) or ()) for statement in statements}
        end = max((statement.end_lineno or statement.lineno for statement in statements), default=0)
        for later in _parsed(mutated).body:
            if later.lineno > end and swapped & _names_read(later):
                statements.append(later)
                swapped |= set(_names_bound(later) or ())
        names = [_names_bound(statement) for statement in statements]
        if not names or None in names:
            return None
        bound = [*assigned for assigned in names if assigned]
        namespace = self._module.__dict__
        originals = {name: namespace[name] for name in bound if name in namespace}
        try:
            exec(compile(ast.Module(body=statements, type_ignores=[]), self.path, "exec"), namespace)  # noqa: S102 # nosec
            return {name: namespace[name] for name in bound}
        except Exception:  # noqa: BLE001  # Executing the module afresh reports what the statements raise.
            return None
        finally:
            for name in bound:
                if name in originals:
                    namespace[name] = originals[name]
                else:
                    namespace.pop(name, None)

    def _run_test_with_names_bound(self, test_name: str, names: _Namespace) -> _RecordedRun:
        """Run the test with the names bound to the mutated values, binding the original values again after.

        The names are bound in the module, and in each other module that imports one of them from it.
        """
        module = self._module
        bindings = [(module, name) for name in names] + [
            (holder, name)
            for holder in list(sys.modules.values())
            if isinstance(holder, types.ModuleType) and holder is not module
            for name in names
            if hasattr(module, name) and hasattr(holder, name) and getattr(holder, name) is getattr(module, name)
            if (module.__name__, name) in _names_imported(holder)
        ]
        originals = {(holder, name): getattr(holder, name) for holder, name in bindings if hasattr(holder, name)}
        for holder, name in bindings:
            setattr(holder, name, names[name])
        try:
            return self._run_test_in_place(test_name)
        finally:
            for (holder, name), value in originals.items():
                setattr(holder, name, value)
            for holder, name in bindings:
                if (holder, name) not in originals:
                    delattr(holder, name)

    def _failed_in(self, run: _RecordedRun) -> bool:
        """Return whether what the mutation is judged on failed in the run, without raising."""
        try:
            failures, errors = self._reports(run)
        except StaleError:
            return False
        return bool(failures) and not errors

    def _run_test_afresh(self, test_name: str, mutated: str) -> _RecordedRun:
        """Run the test with the mutated source installed under the module's name, and bound on its parent package.

        The module is read before the purge drops it, and `sys.modules` is put back however the run ends, so a mutated
        module never outlives it.
        """
        module = self._module
        imported = dict(sys.modules)
        try:
            self._purge(test_name)
            _bind_on_parent(_executed_module(mutated, module))
            return _recorded_run(test_name)
        finally:
            sys.modules.clear()
            sys.modules.update(imported)

    def _purge(self, test_name: str) -> None:
        """Drop the packages of the mutated module and of the test from `sys.modules`, so the test is imported again.

        Dropping the test's own module is not enough. A module that imported the mutated one holds the original, and
        hands that to the test whenever the test reaches the mutated code through it.
        """
        roots = {_root(self._module.__name__), _root(test_name)}
        for name in [name for name in sys.modules if _root(name) in roots]:
            del sys.modules[name]

    def _mutated_function(self, source: str, mutated: str) -> types.FunctionType | None:
        """Return the anchored function as the mutated source defines it, or None where that won't run or define it."""
        start, end = _span(source, self._qualified_name)
        # The snippet lies inside the span, so the mutated definition ends where the replacement moved the end to.
        end += len(self.new) - len(self.old)
        line_start = mutated.rfind("\n", 0, start) + 1
        lines_above = mutated.count("\n", 0, line_start)
        # An indented definition is nested in an `if` on the line above it, so its strings keep their indentation.
        header = f"{'\n' * (lines_above - 1)}if True:\n" if start > line_start else "\n" * lines_above
        definition = header + mutated[line_start:end]
        defined: _Namespace = {}
        try:
            exec(compile(definition, self.path, "exec"), dict(vars(self._module)), defined)  # noqa: S102 # nosec
        except Exception:  # noqa: BLE001  # Executing the module afresh reports what the definition raises.
            return None
        return cast("types.FunctionType | None", defined.get(self._qualified_name.rsplit(".", maxsplit=1)[-1]))

    def _run_test_in_place(self, test_name: str) -> _RecordedRun:
        """Run the test with its modules loaded as they are, a cached anchor forgetting its answers before and after."""
        self._clear_cache()
        try:
            return _recorded_run(test_name)
        finally:
            self._clear_cache()

    def _clear_cache(self) -> None:
        """Forget the answers a cached anchor remembers, so the test is not served one the other code gave."""
        if cache_clear := getattr(self._unwrapped, "cache_clear", None):
            cache_clear()

    def _reports(self, run: _RecordedRun) -> tuple[_Reports, _Reports]:
        """Return the failures and the errors to judge the mutation on: those of the case it names, or of the test.

        A test that stopped before its table is judged on what it reported outside the table. Where the test has no
        case of the name, or more than one, the name is stale.
        """
        if not isinstance(self.case, str):
            return run.reports(self.case)
        count = run.cases_named(self.case)
        if count > 1:
            message = f"the test has {count} cases named {self.case!r}"
            raise StaleError(message)
        if count:
            return run.reports(self.case)
        outside_failures, outside_errors = run.reports(OUTSIDE)
        if not run.cases and (outside_failures or outside_errors):
            return outside_failures, outside_errors
        message = f"the test has no case named {self.case!r}"
        raise StaleError(message)

    def _declares(self, error: str) -> bool:
        """Return whether the mutation declares the error, given by its type and message."""
        if isinstance(self.raises, str):
            return error == self.raises.strip()
        module, name = self.raises.__module__, self.raises.__qualname__
        # Python prints the module in front of the type's name, except for these two modules.
        return error.partition(":")[0] == (name if module in ("builtins", "__main__") else f"{module}.{name}")


def _object_named(module: str, qualified_name: str) -> _Anchor | type[BaseException]:
    """Return the definition the module holds under the qualified name, or the module where that name is empty."""
    names = [*filter(None, qualified_name.split("."))]
    attributes = [*names[:1], *itertools.starmap(_attribute, itertools.pairwise(names))]
    return functools.reduce(getattr, attributes, importlib.import_module(module))


def _attribute(owner: str, name: str) -> str:
    """Return the name the class named owner holds the named definition under, mangled where the name is private."""
    if name.startswith("__") and not name.endswith("__"):
        return f"_{owner.lstrip('_')}{name}"
    return name


@dataclass(frozen=True, slots=True, kw_only=True)
class _Definition:
    """What a function's definition sets apart from its name: its code, and the defaults its signature evaluates."""

    code: types.CodeType
    defaults: tuple[object, ...] | None  # simplint: ignore[imprecise-annotation] # a default may be any value
    keyword_defaults: dict[str, object] | None  # simplint: ignore[imprecise-annotation] # a default may be any value


def _definition(function: types.FunctionType) -> _Definition:
    """Return the code and the defaults the function was defined with."""
    return _Definition(code=function.__code__, defaults=function.__defaults__, keyword_defaults=function.__kwdefaults__)


def _define(function: types.FunctionType, definition: _Definition) -> None:
    """Give the function the code and the defaults of the definition, the code first, which Python may refuse."""
    function.__code__ = definition.code
    function.__defaults__ = definition.defaults
    function.__kwdefaults__ = definition.keyword_defaults


def _root(name: str) -> str:
    """Return the top-level package of the dotted module or test name."""
    return name.split(".", maxsplit=1)[0]


def mutated_source(source: str, qualified_name: str, old: str, new: str) -> str:
    """Return the source with the snippet replaced inside the definition the qualified name points at.

    An empty qualified name stands for the whole source. The anchor must hold the snippet exactly once, so that a
    mutation cannot break a line it was not aimed at. Whatever stops it from being applied raises `StaleError`.
    """
    if new == old:
        message = "the snippet and its replacement are the same, so nothing changes"
        raise StaleError(message)
    if old[:1] in (" ", "\t") and new[:1] == old[:1]:
        message = "the snippet and its replacement open on the same indentation, so drop that indentation from both"
        raise StaleError(message)
    if len(offsets := _occurrences(source, qualified_name, old)) != 1:
        message = f"the snippet occurs {len(offsets)} times rather than once"
        raise StaleError(message)
    return source[: offsets[0]] + new + source[offsets[0] + len(old) :]


def _occurrences(source: str, qualified_name: str, snippet: str) -> list[int]:
    """Return the offset of each occurrence of the snippet in the code of the definition the name points at.

    An occurrence inside a docstring is left out, since a docstring may quote the code it describes.
    """
    start, end = _span(source, qualified_name)
    docstrings = _docstrings(source)
    return [
        match.start()
        for match in re.compile(re.escape(snippet)).finditer(source, start, end)
        if not any(first <= match.start() and match.end() <= last for first, last in docstrings)
    ]


@functools.cache
def _docstrings(source: str) -> tuple[tuple[int, int], ...]:
    """Return where each docstring of the source's module, classes, and functions starts and ends, found once."""
    try:
        tree = _parsed(source)
    except SyntaxError:
        return ()  # The file is not Python, or does not parse, so every occurrence counts.
    definitions = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return tuple(
        _node_span(source, node.body[0])
        for node in ast.walk(tree)
        if isinstance(node, definitions) and ast.get_docstring(node, clean=False) is not None
    )


def _span(source: str, qualified_name: str) -> tuple[int, int]:
    """Return the offsets of the part of the source a mutation may change, which is all of it for an empty name."""
    if not qualified_name:
        return 0, len(source)
    definition = _definitions(source).get(qualified_name)
    if definition is None:
        message = f"the source does not define {qualified_name}"
        raise StaleError(message)
    return _node_span(source, definition)


def _function_holding(source: str, snippet: str) -> str:
    """Return the qualified name of the function or method whose span holds the snippet, or the empty string."""
    start = _occurrences(source, "", snippet)[0]
    end = start + len(snippet)
    functions = {name: node for name, node in _definitions(source).items() if not isinstance(node, ast.ClassDef)}
    spans = {name: _node_span(source, node) for name, node in functions.items()}
    return next((name for name, (first, last) in spans.items() if first <= start and end <= last), "")


def _definitions(source: str) -> dict[str, ast.stmt]:
    """Return each class, function and method the source defines, under the qualified name an anchor reaches it by.

    A name defined twice, as a property's getter and setter are, names its first definition, which is the getter.
    """
    try:
        body = _parsed(source).body
    except SyntaxError as error:
        raise StaleError(_reason(error)) from error
    definitions: dict[str, ast.stmt] = {}
    for name, node in _named(body):
        definitions.setdefault(name, node)
    return definitions


@functools.cache
def _parsed(source: str) -> ast.Module:
    """Return the syntax tree of the source, parsed once however many mutations change it."""
    return ast.parse(source)


def _named(body: list[ast.stmt], prefix: str = "") -> Iterator[tuple[str, ast.stmt]]:
    """Yield each class, function and method the body defines, recursing into classes but not into functions."""
    for node in body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            yield f"{prefix}{node.name}", node
        if isinstance(node, ast.ClassDef):
            yield from _named(node.body, f"{prefix}{node.name}.")


def _node_span(source: str, node: ast.stmt) -> tuple[int, int]:
    """Return the offsets in the source where the node starts and ends, the newline ending its last line included."""
    start = _offset(source, node.lineno, node.col_offset)
    end = _offset(source, node.end_lineno or 0, node.end_col_offset or 0)
    if source.startswith("\n", end):
        end += 1
    return start, end


def _statements_overlapping(source: str, start: int, end: int) -> list[ast.stmt]:
    """Return the top-level statements of the source that the part of it from the start to the end reaches into."""
    statements = []
    for node in ast.parse(source).body:
        first, last = _node_span(source, node)
        if first < end and start < last:
            statements.append(node)
    return statements


def _names_read(node: ast.AST) -> set[str]:
    """Return the names the node reads when it runs, which a function body it defines leaves out until it is called."""
    skipped = node.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else []
    names = {node.id} if isinstance(node, ast.Name) else set()
    for child in ast.iter_child_nodes(node):
        if not any(child is part for part in skipped):
            names |= _names_read(child)
    return names


def _names_bound(statement: ast.stmt) -> list[str] | None:
    """Return the names the statement binds: those an assignment or an import binds, or the function it defines.

    Assigning to an item or an attribute changes a shared object rather than binding a name, so it gets None. A class
    definition gets None too, since the objects made from the class before the run would not be instances of the new
    one. So does an import of every name with `*`, which does not say what it binds.
    """
    if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
        return [statement.name]
    if isinstance(statement, ast.ImportFrom):
        imported = [alias.asname or alias.name for alias in statement.names]
        return None if "*" in imported else imported
    if isinstance(statement, ast.AnnAssign) and statement.value is not None:
        return [statement.target.id] if isinstance(statement.target, ast.Name) else None
    if not isinstance(statement, ast.Assign):
        return None
    names = [target.id for target in statement.targets if isinstance(target, ast.Name)]
    return names if len(names) == len(statement.targets) else None


@functools.cache
def _names_imported(module: types.ModuleType) -> frozenset[tuple[str, str]]:
    """Return the module and the name of each name the module imports with `from … import` under that same name.

    A module not loaded from a Python file, such as a built-in one, imports none.
    """
    path = getattr(module, "__file__", None) or ""
    if not path.endswith(".py"):
        return frozenset()
    return frozenset(
        (importlib.util.resolve_name("." * statement.level + (statement.module or ""), module.__package__ or ""), name)
        for statement in ast.walk(_parsed(_READ_TEXT(Path(path))))
        if isinstance(statement, ast.ImportFrom)
        for name in (alias.name for alias in statement.names if alias.asname in (None, alias.name))
    )


def _offset(source: str, line: int, column: int) -> int:
    """Return the offset that the one-based line and the column point at in the source."""
    return _line_starts(source)[line - 1] + column


@functools.cache
def _line_starts(source: str) -> tuple[int, ...]:
    """Return the offset each line of the source starts at, counted once however many offsets are asked for."""
    return (0, *itertools.accumulate(len(text) for text in source.splitlines(keepends=True)))


class StaleError(Exception):
    """Raised where the mutation cannot be applied to the source at all, carrying the reason to report."""


class _SourceError(Exception):
    """Raised where the mutated source will not import, on its own or when the test module imports it."""


def _executed_module(source: str, module: types.ModuleType) -> types.ModuleType:
    """Return the module the source holds, installed under the name it replaces before the source runs.

    An import installs a module before running it as well, so a module the source imports that imports this one back
    gets the mutated module. The module carries the spec of the one it replaces, so a test it holds loads by name.
    """
    # An imported module has a spec.
    executed = importlib.util.module_from_spec(cast("importlib.machinery.ModuleSpec", module.__spec__))
    sys.modules[module.__name__] = executed
    try:
        exec(compile(source, executed.__file__ or "", "exec"), executed.__dict__)  # noqa: S102 # nosec
    except Exception as error:
        raise _SourceError(_reason(error)) from error
    return executed


def _bind_on_parent(module: types.ModuleType) -> None:
    """Bind the module on its parent package, as an import binds a submodule it loads.

    The parent is imported where the module's source did not import it, so a test naming the module by its dotted name
    reaches it.
    """
    parent, _, child = module.__name__.rpartition(".")
    if not parent:
        return
    try:
        package = importlib.import_module(parent)
    except Exception as error:
        raise _SourceError(_reason(error)) from error
    setattr(package, child, module)


def _loaded_test(test_name: str) -> unittest.TestSuite:
    """Return the named test, importing its module where a purge dropped it, so that the module gets the mutated one.

    Importing executes the test module's body, so a mutation that breaks it raises here rather than while the test runs.
    """
    try:
        return unittest.TestLoader().loadTestsFromName(test_name)
    except Exception as error:
        raise _SourceError(_reason(error)) from error


# The failures, or the errors, of a test run: pairs of a failing test or case and the error it raised.
type _Reports = list[tuple[unittest.TestCase, str]]


def _reports_of(reports: _Reports, name: _CaseName) -> _Reports:
    """Return the failures or errors of the case with the name, or of the test outside its table."""
    if name is OUTSIDE:
        return [(test, error) for test, error in reports if _case_of(test) is None]
    return [(test, error) for test, error in reports if (case := _case_of(test)) and case.is_named(name)]


class _RecordedRun(unittest.TestResult):
    """What a test run recorded: its failures and errors, and every case of its table, whether it passed or not."""

    def __init__(self) -> None:
        super().__init__()
        self.cases: list[_Case] = []
        self._groups: list[_Parameters] = []  # The parameters of the cases that hold cases of their own

    @override
    def addSubTest(self, test: unittest.TestCase, subtest: unittest.TestCase, err: OptExcInfo | None) -> None:
        """Record the case, unless it is a group of a nested table, then what it reported.

        unittest reports a group after the cases it holds, whose parameters chain the group's own parameters.
        """
        params = cast("Any", subtest).params  # unittest hands each case in as the subtest
        if not any(params.maps[0] is group for group in self._groups):
            self.cases.append(cast("_Case", _case_of(subtest)))
            self._groups.extend(params.maps[1:])
        super().addSubTest(test, subtest, err)

    def _exc_info_to_string(self, err: OptExcInfo, _test: unittest.TestCase) -> str:
        """Return the error's type and message, which unittest records with the test in place of the traceback."""
        error = traceback.TracebackException.from_exception(cast("BaseException", err[1]))
        error.__notes__ = None  # Python prints the notes after the message
        # Python formats a syntax error as several strings: the lines of the source first, the type and message last.
        return [*error.format_exception_only()][-1].strip()

    def cases_named(self, name: str) -> int:
        """Return how many of the run's cases have the name, counting a case the test ran twice once."""
        return len({case.description for case in self.cases if case.is_named(name)})

    def reports(self, name: _CaseName | None) -> tuple[_Reports, _Reports]:
        """Return the failures and the errors of the case with the name, of the test outside its table, or of all."""
        if name is None:
            return self.failures, self.errors
        return _reports_of(self.failures, name), _reports_of(self.errors, name)


def _recorded_run(test_name: str) -> _RecordedRun:
    """Return what running the named test, loaded by name, recorded."""
    result = _RecordedRun()
    _loaded_test(test_name).run(result)
    return result


def _case_of(test: unittest.TestCase) -> _Case | None:
    """Return the case of a table that the test stands for, or None for a test that stands for itself."""
    # unittest runs a case as a test of its own, which carries the case's parameters, and its message where it has
    # one: a case without a message carries a placeholder of unittest's.
    params = getattr(test, "params", None)
    if not isinstance(params, Mapping):
        return None
    message = getattr(test, "_message", None)
    description = cast("Any", test)._subDescription()  # noqa: SLF001 — unittest does not export the case's type
    return _Case(message=message if isinstance(message, str) else None, params=dict(params), description=description)


def _reason(error: Exception) -> str:
    """Return the error's name and message, which is why the mutation could not be judged."""
    return f"{type(error).__name__}: {error}"


def _failure(mutation: Mutation, result: _MutationResult) -> str:
    """Return the message a mutation the test did not kill fails that test with, leading with the change it makes.

    A survivor is one the test, or the case the mutation names, ran against and passed. Its message ends with the file
    and the line of the snippet the mutation changes, in the form an editor opens. A stale or broken mutation
    is one the check could not judge, and its message carries why, which says whether the mutation needs rewriting
    or the code moved.
    """
    if result.outcome == Outcome.SURVIVED:
        return (
            f"{mutation.change} — {_killer(mutation)} did not kill this mutation of {mutation.anchor_name} "
            f"({os.path.relpath(mutation.path)}:{mutation.lines.start})"
        )
    return f"{mutation.change} — this mutation of {mutation.anchor_name} is {result.outcome}: {result.reason}"


def _killer(mutation: Mutation) -> str:
    """Return what was to kill the mutation: the test, the case the mutation names, or the checks outside the table."""
    if mutation.case is None:
        return "the test"
    if mutation.case is OUTSIDE:
        return OUTSIDE.value
    return f"the case {mutation.case!r}"


def _captured[Method](method: Method, name: str) -> Method:
    """Return the `Path` method, raising when a patch has already replaced it.

    A patch made with `autospec` reads as a function all the same, so the plain form is what this catches. Checking a
    mutation of this module runs its test again, which imports this module afresh. That run does not check the test's
    mutations, so its copy of this module is exempt.
    """
    if not isinstance(method, types.FunctionType) and not os.environ.get(_CHECKED_TEST):
        message = f"{__name__} was imported while Path.{name} was patched, so the source it reads would be the patch's"
        raise TypeError(message)
    return method


# The method that reads the source a mutation changes. It is taken from `Path` here, at import, because checking runs
# inside the test that registers the mutation, and that test may have patched it.
_READ_TEXT = _captured(Path.read_text, "read_text")


def _fail_unless_killed(test_case: unittest.TestCase, mutations: tuple[Mutation, ...]) -> None:
    """Check each mutation against the test case, failing it once for every mutation that was not killed.

    Where another helper makes the mutation of a `kills.replace` with the same snippet, the test case fails unchecked.
    The sentinel names the test while it re-runs, so the re-run runs its body alone. Each check is a subTest of
    `unittest`'s own, since a test class may override `subTest`. Where every mutation was killed, the test case also
    fails for each case of its table that the mutations do not name. Where a mutation names neither a case nor
    `OUTSIDE`, it fails for that mutation instead.
    """
    test_name = test_case.id()
    results = []
    with patch.dict(os.environ, {_CHECKED_TEST: test_name}):
        for mutation in mutations:
            with unittest.TestCase.subTest(test_case, change=mutation.change):
                if mutation.by_replace and (helper := _kills_helper(mutation.old, mutation.new)) is not None:
                    test_case.fail(f"{mutation.change} — register this mutation with `kills.{helper}` instead")
                result = mutation.check(test_name)
                results.append(result)
                test_case.assertEqual(result.outcome, Outcome.KILLED, _failure(mutation, result))
    if not cast("_RunningTestCase", test_case)._outcome.success:  # noqa: SLF001 — a failing subTest clears it
        return  # The registration that failed the test case is the one to fix first.
    names = [mutation.case for mutation in mutations if mutation.case is not None]
    failures = (
        _unnamed_cases(names, results) if len(names) == len(mutations) else _unnamed_registrations(mutations, results)
    )
    for failure in failures:
        with unittest.TestCase.subTest(test_case, *failure.description, **failure.parameters):
            test_case.fail(failure.message)


@dataclass(frozen=True, slots=True, kw_only=True)
class _NamingFailure:
    """The failure for a case of the test's table, or a registration, that goes unnamed, and the subTest it fails in."""

    message: str
    description: tuple[str, ...] = ()
    parameters: dict[str, str] = field(default_factory=dict)


def _unnamed_cases(names: list[_CaseName], results: list[_MutationResult]) -> Iterator[_NamingFailure]:
    """Yield the failure for each case in the results that none of the names matches."""
    cases = {case.description: case for result in results for case in result.cases}
    case_names = [name for name in names if isinstance(name, str)]
    for case in cases.values():
        if not any(case.is_named(name) for name in case_names):
            yield _NamingFailure(message="no registration names this case", description=(case.description,))


def _unnamed_registrations(mutations: tuple[Mutation, ...], results: list[_MutationResult]) -> Iterator[_NamingFailure]:
    """Yield the failure for each mutation that names neither a case nor `OUTSIDE`, where the test has a table."""
    if not any(result.cases for result in results):
        return
    for mutation in mutations:
        if mutation.case is None:
            yield _NamingFailure(
                message="this registration does not name a case of the test's table",
                parameters={"change": mutation.change},
            )


def _registration(mutation: Mutation) -> Registration:
    """Return a decorator making the decorated test kill the mutation.

    The test runs its own body first, so a test already failing for a reason of its own never reports a mutation as
    killed. It checks its mutations once it has finished and its other cleanups have run, when the patches decorating
    it and the ones its set-up entered have stopped, since checking a mutation runs the test again. A decorator stacked
    above another one adds its mutation to the other's, whatever decorator sits between the two, so the test checks
    its mutations top to bottom.
    """

    def decorate(method: _Method) -> _Method:
        if hasattr(method, _REGISTERED):
            _register_above(method, mutation)
            return method

        @functools.wraps(method)
        def wrapper(
            self: _RunningTestCase, *args: object, **kwargs: object
        ) -> object:  # simplint: ignore[imprecise-annotation] # it returns what the test method returns
            result = method(self, *args, **kwargs)
            if not self._outcome.success:
                return result
            if os.environ.get(_CHECKED_TEST) == self.id() or os.environ.get(CHECKS_OFF) == "1":
                return result
            # `doCleanups` runs the cleanups from the end, so the check at the front of the list runs last:
            self._cleanups.insert(0, (_fail_unless_killed, (self, getattr(wrapper, _REGISTERED)), {}))
            return result

        setattr(wrapper, _REGISTERED, (mutation,))
        return cast("_Method", wrapper)

    return decorate


def _register_above[Method: Callable[..., object]](method: Method, mutation: Mutation) -> None:
    """Put the mutation in front of the ones registered beneath it, in each decorator down to the registration."""
    layer: Method | None = method
    while hasattr(layer, _REGISTERED):
        setattr(layer, _REGISTERED, (mutation, *getattr(layer, _REGISTERED)))
        layer = getattr(layer, "__wrapped__", None)


class _Kill(TypedDict, total=False):
    """How the test is to kill a mutation: by raising which error, and in which case of its table."""

    raises: _DeclaredError
    case: _CaseName | None


class _Kills:
    """The decorators making a test kill a mutation: one per change a mutation makes, and `each` to repeat one.

    Each decorator describes the change its mutation makes, so a report says what the test did not catch.
    """

    def replace(self, anchor: _Anchor, old: str, new: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that replaces the snippet with the new code."""
        change = f"replaces `{old}` with `{new}`"
        return _registration(Mutation(anchor=anchor, old=old, new=new, change=change, by_replace=True, **kill))

    def delete(self, anchor: _Anchor, old: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that deletes the snippet."""
        return _registration(Mutation(anchor=anchor, old=old, new="", change=f"deletes `{old}`", **kill))

    def prepend(self, anchor: _Anchor, old: str, new: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that inserts the new code before the snippet."""
        change = f"prepends `{new}` to `{old}`"
        return _registration(Mutation(anchor=anchor, old=old, new=new + old, change=change, **kill))

    def append(self, anchor: _Anchor, old: str, new: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that inserts the new code after the snippet."""
        change = f"appends `{new}` to `{old}`"
        return _registration(Mutation(anchor=anchor, old=old, new=old + new, change=change, **kill))

    def swap(self, anchor: _Anchor, first: str, between: str, second: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that swaps the two parts of the snippet around their middle."""
        old, new = first + between + second, second + between + first
        change = f"swaps `{first}` and `{second}`"
        return _registration(Mutation(anchor=anchor, old=old, new=new, change=change, **kill))

    def force_true(self, anchor: _Anchor, condition: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that replaces the condition with `True`."""
        change = f"forces `{condition}` to `True`"
        return _registration(Mutation(anchor=anchor, old=condition, new="True", change=change, **kill))

    def force_false(self, anchor: _Anchor, condition: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that replaces the condition with `False`."""
        change = f"forces `{condition}` to `False`"
        return _registration(Mutation(anchor=anchor, old=condition, new="False", change=change, **kill))

    def force_none(self, anchor: _Anchor, expression: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that replaces the expression with `None`."""
        change = f"forces `{expression}` to `None`"
        return _registration(Mutation(anchor=anchor, old=expression, new="None", change=change, **kill))

    def force_empty_string(self, anchor: _Anchor, expression: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that replaces the expression with `""`."""
        change = f'forces `{expression}` to `""`'
        return _registration(Mutation(anchor=anchor, old=expression, new='""', change=change, **kill))

    def delete_statement(self, anchor: _Anchor, statement: str, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that deletes the statement.

        The mutation leaves `pass` where the statement was, so a block that held the statement alone still parses.
        """
        change = f"deletes `{statement}`"
        return _registration(Mutation(anchor=anchor, old=statement, new="pass", change=change, **kill))

    def uncache(self, function: _Function, **kill: Unpack[_Kill]) -> Registration:
        """Return a decorator registering the mutation that removes the function's cache decorator.

        The mutation is anchored on the function's module, since the decorator lies outside the function's span. Its
        snippet ends where the name does, at the bracket of a generic function's type parameters or else at the
        parenthesis.
        """
        # The cache wrapper copies the function's type parameters, but its type stubs leave the attribute out.
        type_parameters = getattr(function, "__type_params__", ())
        definition = f"def {function.__qualname__}{'[' if type_parameters else '('}"
        module = sys.modules[function.__module__]
        old, change = f"@cache\n{definition}", f"removes the cache of `{function.__qualname__}`"
        return _registration(Mutation(anchor=module, old=old, new=definition, change=change, **kill))

    def each(self, values: Iterable[_Value], registration: Callable[[_Value], Registration]) -> Registration:
        """Return a decorator registering the mutation the registration makes for each of the values, in their order.

        A registration applied to a registered test puts its mutation in front, so the values are applied in reverse.
        """
        registrations = [registration(value) for value in values]

        def decorate(method: _Method) -> _Method:
            for register in reversed(registrations):
                method = register(method)
            return method

        return decorate


kills: Final[_Kills] = _Kills()


def _kills_helper(old: str, new: str) -> str | None:
    """Return the `kills` helper that makes the same mutation with the same snippet, or None where none does."""
    for helper, replacement in _fixed_replacements().items():
        if new == replacement:
            return helper
    if not old or new == old:
        return None
    if new.startswith("def ") and old == f"@cache\n{new}":
        return "uncache"
    if new.startswith(old):
        return "append"
    return "prepend" if new.endswith(old) else None


@functools.cache
def _fixed_replacements() -> frozendict[str, str]:
    """Return the replacement each `kills` helper writes whatever its snippet is, by the helper's name.

    Those are the helpers that take an anchor and a snippet alone.
    """
    return frozendict(
        {
            name: getattr(helper(sys.modules[__name__], "snippet")(_placeholder), _REGISTERED)[0].new
            for name, helper in inspect.getmembers(kills, inspect.ismethod)
            if list(inspect.signature(helper).parameters)[2:] == ["kill"]
        }
    )


def _placeholder() -> None:
    """Stand in for a test, so a `kills` helper has something to register its mutation on."""


def registered_mutations(test: unittest.TestCase) -> tuple[Mutation, ...]:
    """Return the mutations the test's kills decorator registers, or none for a test without one."""
    return getattr(getattr(type(test), test.id().rsplit(".", 1)[-1], None), _REGISTERED, ())


def sentinels() -> dict[str, str]:
    """Return the sentinels the environment sets, with their values."""
    return {
        variable: value for variable in (CHECKS_OFF, _CHECKED_TEST) if (value := os.environ.get(variable)) is not None
    }


class KillsTestLoader(unittest.TestLoader):
    """A test loader that loads only the tests carrying a kills decorator."""

    @override
    def getTestCaseNames(self, testCaseClass: type[unittest.TestCase]) -> Sequence[str]:
        """Return the names of the class's test methods that carry a kills decorator."""
        names = super().getTestCaseNames(testCaseClass)
        return [name for name in names if hasattr(getattr(testCaseClass, name), _REGISTERED)]


# The names other projects may import.
__all__ = [
    "CHECKS_OFF",
    "OUTSIDE",
    "KillsTestLoader",
    "Registration",
    "kills",
    "sentinels",
]
