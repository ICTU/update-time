"""Local fixit rules, enabled via `[tool.fixit]` in pyproject.toml."""

import inspect
import re
import unittest
from typing import Final

import libcst
from fixit import Invalid, LintRule, Valid
from libcst import matchers


def _compares_actual_to_expected(assert_method_name: str) -> bool:
    """Return whether the `unittest.TestCase` assertion method compares an actual value against an expected one.

    These assertions are recognisable by their symmetric parameter names: either `first` and `second` (such as
    `assertEqual`) or a numbered pair (such as `list1` and `list2` of `assertListEqual`).
    """
    parameters = list(inspect.signature(getattr(unittest.TestCase, assert_method_name)).parameters)[1:3]
    return parameters == ["first", "second"] or tuple(parameter[-1] for parameter in parameters) == ("1", "2")


_EQUALITY_ASSERT_METHODS: Final[frozenset[str]] = frozenset(
    name for name in dir(unittest.TestCase) if name.startswith("assert") and _compares_actual_to_expected(name)
)

_LITERAL_NAMES: Final[frozenset[str]] = frozenset({"True", "False", "None"})
_LITERAL_TYPES: Final[tuple[type[libcst.BaseExpression], ...]] = (
    libcst.SimpleString,
    libcst.ConcatenatedString,
    libcst.FormattedString,
    libcst.Integer,
    libcst.Float,
    libcst.Imaginary,
)
_DISPLAY_TYPES: Final[tuple[type[libcst.BaseExpression], ...]] = (
    libcst.List,
    libcst.Tuple,
    libcst.Set,
    libcst.Dict,
)  # Collections written out, not built by a comprehension


def _test_method(*body: str) -> str:
    """Return a test method with the given lines as its body, for a test case that needs more than one statement."""
    return f"def test_changes(self):\n{''.join(f'    {line}\n' for line in body)}"


class AssertEqualActualFirst(LintRule):
    """Require the arguments of equality assertions in (actual, expected) order.

    This mirrors SonarCloud rule S3415 and the Python documentation's convention
    (`self.assertEqual('foo'.upper(), 'FOO')`): when an assertion compares a computed value against one written out
    in the test, the computed (actual) value comes first. Like SonarCloud, the rule only fires when it can tell the
    two apart: a computed second argument, and a first argument that is either written out in the assertion or held
    by a variable the test bound to a written-out value.
    """

    MESSAGE = "Pass the actual value first and the expected value second: assertEqual(actual, expected)"

    VALID = [
        Valid('self.assertEqual(function(), "expected")'),
        Valid("self.assertEqual(expected, function())"),  # A variable the test doesn't bind can't be recognised.
        # A variable holding a computed value is not the expected one, however it is named.
        Valid(_test_method("expected = changes()", "self.assertEqual(expected, other_changes())")),
        Valid('self.assertEqual("either", "or")'),  # Two hard-coded values can't be told apart.
        Valid("self.assertEqual(function(), other_function())"),
        Valid("self.assertEqual([item for item in items], expected)"),  # A comprehension is computed, not written out.
    ]
    INVALID = [
        Invalid(
            'self.assertEqual("expected", function())', expected_replacement='self.assertEqual(function(), "expected")'
        ),
        Invalid(
            "self.assertEqual([1, 2], function(), 'message')",
            expected_replacement="self.assertEqual(function(), [1, 2], 'message')",
        ),
        Invalid(
            'self.assertEqual([Path("/file.txt")], list(glob("*.txt")))',
            expected_replacement='self.assertEqual(list(glob("*.txt")), [Path("/file.txt")])',
        ),
        # The actual value is an attribute rather than a call.
        Invalid(
            "self.assertEqual([call(first)], persist.call_args_list)",
            expected_replacement="self.assertEqual(persist.call_args_list, [call(first)])",
        ),
        # The expected value is written out into a variable first, as a long one usually is.
        Invalid(
            _test_method('expected = "Version 1.0"', "self.assertEqual(expected, changes())"),
            expected_replacement=_test_method('expected = "Version 1.0"', "self.assertEqual(changes(), expected)"),
        ),
        # An annotated assignment binds the expected value just as a plain one does.
        Invalid(
            _test_method('expected: str = "Version 1.0"', "self.assertEqual(expected, changes())"),
            expected_replacement=_test_method('expected: str = "Version 1.0"', "self.assertEqual(changes(), expected)"),
        ),
        # An annotation carrying no value binds nothing, so it leaves the earlier binding in place.
        Invalid(
            _test_method('expected = "Version 1.0"', "expected: str", "self.assertEqual(expected, changes())"),
            expected_replacement=_test_method(
                'expected = "Version 1.0"', "expected: str", "self.assertEqual(changes(), expected)"
            ),
        ),
    ]

    def __init__(self) -> None:
        """Start with one frame of tracked names, for the assertions that sit outside any function."""
        super().__init__()
        self._written_out_names: list[set[str]] = [set()]

    def visit_FunctionDef(self, node: libcst.FunctionDef) -> None:
        """Track the names this function binds separately, so those of an enclosing function don't leak into it."""
        self._written_out_names.append(set())

    def leave_FunctionDef(self, original_node: libcst.FunctionDef) -> None:
        """Forget the names bound by the function that ends here."""
        self._written_out_names.pop()

    def visit_Assign(self, node: libcst.Assign) -> None:
        """Track every name the statement binds, since `first = second = value` binds more than one."""
        bound_names = {target.target.value for target in node.targets if isinstance(target.target, libcst.Name)}
        self._track(bound_names, node.value)

    def _track(self, bound_names: set[str], value: libcst.BaseExpression) -> None:
        """Remember the names bound to a written-out value, and forget those bound to a computed value instead."""
        names = self._written_out_names[-1]
        if _is_expected_like(value):
            names |= bound_names
        else:
            names -= bound_names

    def visit_AnnAssign(self, node: libcst.AnnAssign) -> None:
        """Track an annotated assignment the same way as a plain one, when it carries a value to bind."""
        if node.value is not None and isinstance(node.target, libcst.Name):
            self._track({node.target.value}, node.value)

    def visit_Call(self, node: libcst.Call) -> None:
        """Report an assertion whose expected value precedes its computed actual value, with the fix."""
        if not (isinstance(node.func, libcst.Attribute) and node.func.attr.value in _EQUALITY_ASSERT_METHODS):
            return
        positional = [argument for argument in node.args if argument.keyword is None and not argument.star]
        compared_arguments = 2  # An equality assertion compares two positional arguments, so it needs both
        if len(positional) < compared_arguments:
            return
        expected, actual = positional[0], positional[1]
        if not self._reads_as_expected(expected.value) or self._reads_as_expected(actual.value):
            return
        arguments = list(node.args)
        arguments[arguments.index(expected)] = expected.with_changes(value=actual.value)
        arguments[arguments.index(actual)] = actual.with_changes(value=expected.value)
        self.report(node, replacement=node.with_changes(args=arguments))

    def _reads_as_expected(self, node: libcst.BaseExpression) -> bool:
        """Return whether the expression reads as the expected value: written out here, or bound to one earlier."""
        return _is_expected_like(node) or (isinstance(node, libcst.Name) and node.value in self._written_out_names[-1])


def _is_expected_like(node: libcst.BaseExpression) -> bool:
    """Return whether the expression is written out in the assertion, so it reads as its expected value.

    A collection written out as a list, tuple, set, or dict counts however its elements are produced: the assertion
    lays out the value it expects, instead of getting that value from the code under test.
    """
    if isinstance(node, (*_LITERAL_TYPES, *_DISPLAY_TYPES)):
        return True
    if isinstance(node, libcst.Name):
        return node.value in _LITERAL_NAMES
    if isinstance(node, libcst.UnaryOperation):
        return _is_expected_like(node.expression)
    if isinstance(node, libcst.BinaryOperation):
        return _is_expected_like(node.left) and _is_expected_like(node.right)
    return False


class SubTestPerCase(LintRule):
    """Require a loop that asserts to name each of its cases with a `subTest`.

    A loop over a table of cases runs one assertion per case, so without a `subTest` the first case to fail hides
    every case after it and the failure names none of them. A `subTest` per case makes each one run and report
    under its own label.
    """

    MESSAGE = "Wrap each case in `with self.subTest(...)`, so a failing case names itself and the rest still run"

    VALID = [
        # A loop that asserts nothing has no cases to name.
        Valid(_test_method("for line in lines:", "    self.rewrite(line)")),
        # A nested case table, its cases named on the inner loop.
        Valid(
            _test_method(
                "for status in statuses:",
                "    for key in keys:",
                "        with self.subTest(status=status, key=key):",
                "            self.assertEqual(changes(status, key), expected)",
            )
        ),
    ]
    INVALID = [Invalid(_test_method("for name in names:", "    self.assertTrue(matches(name))"))]

    def visit_For(self, node: libcst.For) -> None:
        """Report a loop that asserts somewhere inside it without calling `subTest` anywhere inside it.

        Looking anywhere inside the loop means a nested case table is reported at most once: a `subTest` on the
        inner loop keeps the outer loop from being reported as well.
        """
        called = _self_call_names(node)
        if any(name.startswith("assert") for name in called) and "subTest" not in called:
            self.report(node)


def _self_call_names(node: libcst.CSTNode) -> set[str]:
    """Return the names of the `self.<name>(...)` methods called anywhere inside the node."""
    calls = matchers.findall(node, matchers.Call(func=matchers.Attribute(value=matchers.Name("self"))))
    functions = (libcst.ensure_type(call, libcst.Call).func for call in calls)
    return {libcst.ensure_type(function, libcst.Attribute).attr.value for function in functions}


# An identifier, as the code spells a name, and an identifier a docstring quotes between backticks. A backticked
# run holding anything else — a `path:line`, an `# update-time: ignore` marker — is skipped here, and the twin
# check would skip it in any case, since no name the code binds has that shape.
_IDENTIFIER: Final[re.Pattern[str]] = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BACKTICKED_NAME: Final[re.Pattern[str]] = re.compile(f"`({_IDENTIFIER.pattern})`")


_QUERY_ENDPOINT: Final[str] = '''\
def _query(reference):
    return {"version": reference}


def reported_vulnerabilities(reference):
    """Return what the `query` endpoint reports for the reference."""
    return fetch("https://api.osv.dev/v1/query", json=_query(reference))
'''

_USED_NAME: Final[str] = '''\
def _pin(reference):
    return reference


def pin(references):
    """Return each reference pinned by `_pin`."""
    return [_pin(reference) for reference in references]
'''

_NAME_FROM_ANOTHER_MODULE: Final[str] = '''\
def changes(dependency):
    """Return what `get_changes` reports for the dependency."""
    return dependency
'''

_RENAMED_PIN: Final[str] = '''\
def _latest_pin(reference):
    return reference


class PinUpdater:
    def update_line(self, match):
        """Return the line, unchanged in each case `latest_pin` declines."""
        return _latest_pin(match)
'''

_MADE_PUBLIC: Final[str] = '''\
def helper(value):
    return value


def caller(value):
    """Return the value `_helper` produced."""
    return helper(value)
'''


class RenamedNameInDocstring(LintRule):
    """Require a name a docstring quotes between backticks to be spelled the way the code spells it.

    Renaming a name leaves the docstrings quoting it untouched, `just rename` by design, so the old spelling
    survives there and nothing else reports it. A quoted name the code has only under the opposite visibility is
    one of those leftovers.
    """

    VALID = [
        Valid(_QUERY_ENDPOINT),  # A word a string spells out is data, whatever the code binds beside it.
        Valid(_USED_NAME),  # The code mentions the quoted name itself, so no rename moved it.
        Valid(_NAME_FROM_ANOTHER_MODULE),  # Neither spelling is here, so the name belongs to another module.
    ]
    INVALID = [
        Invalid(_RENAMED_PIN),  # The name was made private, and the docstring kept the public spelling.
        Invalid(_MADE_PUBLIC),  # The same the other way on: made public, and the docstring kept the private one.
    ]

    def __init__(self) -> None:
        """Start with no names, until the module they are read from is visited."""
        super().__init__()
        self._module = libcst.Module(body=[])
        self._code_names: set[str] = set()
        self._quoted_words: set[str] = set()
        self._documented: list[libcst.Module | libcst.FunctionDef | libcst.ClassDef] = []

    def visit_Module(self, node: libcst.Module) -> None:
        """Keep the module, which the strings are read from, and check its own docstring once the module is read."""
        self._module = node
        self._code_names = set()
        self._quoted_words = set()
        self._documented = [node]

    def visit_FunctionDef(self, node: libcst.FunctionDef) -> None:
        """Check the function's docstring once the module is read, so a report lands on the function."""
        self._documented.append(node)

    def visit_ClassDef(self, node: libcst.ClassDef) -> None:
        """Check the class's docstring once the module is read, so a report lands on the class."""
        self._documented.append(node)

    def visit_Name(self, node: libcst.Name) -> None:
        """Collect the name the code spells."""
        self._code_names.add(node.value)

    def visit_SimpleString(self, node: libcst.SimpleString) -> None:
        """Collect the words the string spells out."""
        self._quote(node)

    def _quote(self, node: libcst.SimpleString | libcst.FormattedString) -> None:
        """Collect the identifier-shaped words the string spells out, the backticked runs in it left out.

        A word spelled out in a string is data the module works with — a path in a URL, a key, a word of a message —
        so a docstring quoting that word quotes the data rather than a name the code binds.
        """
        self._quoted_words.update(_IDENTIFIER.findall(_BACKTICKED_NAME.sub(" ", self._module.code_for_node(node))))

    def visit_FormattedString(self, node: libcst.FormattedString) -> None:
        """Collect the words the f-string spells out."""
        self._quote(node)

    def leave_Module(self, original_node: libcst.Module) -> None:
        """Check each docstring against every name the module spells and every word its strings spell out."""
        for node in self._documented:
            self._report_renamed(node)

    def _report_renamed(self, node: libcst.Module | libcst.FunctionDef | libcst.ClassDef) -> None:
        """Report each name the docstring quotes that the code mentions only under the opposite visibility."""
        for name in _BACKTICKED_NAME.findall(node.get_docstring(clean=False) or ""):
            if name in self._quoted_words:
                continue
            if name not in self._code_names and _twin(name) in self._code_names:
                self.report(node, message=f"Rewrite `{name}` as `{_twin(name)}`: a rename left the docstring behind")


def _twin(name: str) -> str:
    """Return the name under the opposite visibility: the private spelling of a public name, and the other way on."""
    return name.removeprefix("_") if name.startswith("_") else f"_{name}"


class SubTestOutsideLoop(LintRule):
    """Require a `subTest` in an `assert*` helper to sit inside a loop over cases the helper itself owns.

    Wrapping a helper's whole body in a `subTest` makes an `assert*` method record a failure instead of raising
    one, so a caller asserting a single case carries on as though it had passed. Where a `subTest` does belong is
    a helper that loops over cases of its own.
    """

    MESSAGE = "Move the `subTest` onto the loop over the cases, so this helper still raises for a single case"

    VALID = [
        # A helper that owns the loop names each of its cases with it.
        Valid(
            "def assert_layers(self, *layers):\n"
            "    for layer in layers:\n"
            "        with self.subTest(layer=layer):\n"
            "            self.assertTrue(depends_on(layer))\n"
        )
    ]
    INVALID = [
        # A helper asserting one case must raise, rather than record the failure and let its caller continue.
        Invalid(
            "def assert_invalid_item(self, item):\n"
            "    with self.subTest(item=item):\n"
            "        self.assertTrue(reported(item))\n"
        )
    ]

    def visit_FunctionDef(self, node: libcst.FunctionDef) -> None:
        """Report an `assert*` helper that calls `subTest` without a loop of its own carrying one."""
        if not node.name.value.startswith("assert"):
            return
        loops = matchers.findall(node, matchers.For())
        if "subTest" in _self_call_names(node) and not any("subTest" in _self_call_names(loop) for loop in loops):
            self.report(node)


_KILLS_REPLACE: Final[matchers.Attribute] = matchers.Attribute(
    value=matchers.Name("kills"), attr=matchers.Name("replace")
)


class KillsReplaceInsteadOfHelper(LintRule):
    """Require a `kills.replace` whose replacement a dedicated `kills` helper writes to use that helper."""

    VALID = [
        Valid('@kills.replace(module, "^v?", "^", "a prefixed version is left as it is")\ndef test(self): ...\n'),
        Valid('@kills.delete(module, "v?", "a prefixed version is left as it is")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "v?", PREFIX, "a prefixed version is left as it is")\ndef test(self): ...\n'),
        Valid("@kills.replace(*MUTATION)\ndef test(self): ...\n"),  # The rule passes over a replacement it cannot read.
        Valid('@kills.replace(module, SNIPPET, "x > 1 or y", "y is taken")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "x > 1", "x > 1", "nothing changes")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "def f(a", "def f(", "f takes no argument")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "return a", "return b", "b is returned")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "return True", "return False", "nothing is taken")\ndef test(self): ...\n'),
        # A helper would replace the condition alone, which may not occur once in the code the mutation anchors on.
        Valid('@kills.replace(module, "if x > 1:", "if True:", "every value is taken")\ndef test(self): ...\n'),
    ]
    INVALID = [
        Invalid('@kills.replace(module, "v?", "", "a prefixed version is left as it is")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "v?", new=r"", regression="a prefixed version")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "True", "every value is taken")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "False", "no value is taken")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "cache[x]", "None", "nothing is found")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "log(x)", "pass", "nothing is logged")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "log(x)", "pa" "ss", "nothing is logged")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "x > 1 or y", "y is taken")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "not x > 1", "the check is inverted")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "@cache\\ndef f(", "def f(", "f runs again")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "return cache[x]", "return None", "nothing is found")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "return x", "return x or y", "y is taken")\ndef test(self): ...\n'),
    ]

    def visit_Call(self, node: libcst.Call) -> None:
        """Report a `kills.replace` call whose replacement a dedicated `kills` helper writes, naming that helper."""
        if not matchers.matches(node.func, _KILLS_REPLACE):
            return
        old = _string_argument(node, "old", position=1)
        new = _string_argument(node, "new", position=2)
        if new is not None and (helper := _kills_helper(old or "", new)) is not None:
            self.report(node, message=f"Register this mutation with `kills.{helper}`, which writes its replacement")


def _string_argument(call: libcst.Call, keyword: str, *, position: int) -> str | None:
    """Return the string an argument of the call holds, passed by keyword or by position, or None if unreadable."""
    values = [arg.value for arg in call.args if arg.keyword is not None and arg.keyword.value == keyword]
    if not values:
        values = [arg.value for arg in call.args if arg.keyword is None][position : position + 1]
    strings = (libcst.SimpleString, libcst.ConcatenatedString)
    value = values[0].evaluated_value if values and isinstance(values[0], strings) else None
    return value if isinstance(value, str) else None


def _kills_helper(old: str, new: str) -> str | None:
    """Return the `kills` helper that writes the replacement of the snippet, or None where none does."""
    # Each of these helpers writes the same replacement, whatever the snippet is.
    replacements = {
        "delete": "",
        "force_true": "True",
        "force_false": "False",
        "force_none": "None",
        "delete_statement": "pass",
    }
    helper_writing = {replacement: helper for helper, replacement in replacements.items()}
    if (helper := helper_writing.get(new)) is not None:
        return helper
    if not old or new == old:
        return None
    # Where the snippet returns a value, the replacement can return the one a helper writes, as `return None`. A value
    # that is such a literal already, as in `return True`, would leave the helper a bare literal to find.
    old_value, new_value = old.removeprefix("return "), new.removeprefix("return ")
    returns_another_value = old_value != old and new_value not in {new, ""} and old_value not in helper_writing
    if returns_another_value and (helper := helper_writing.get(new_value)) is not None:
        return helper
    if new.startswith("def ") and old == f"@cache\n{new}":
        return "uncache"
    if new.startswith(old):
        return "append"
    return "prepend" if new.endswith(old) else None


class ImportAliasWithoutConflict(LintRule):
    """Require an import to keep the imported name, unless another name of the module would clash with it.

    An alias makes the reader learn a second name for one thing. Where two imports bind the same name, aliasing both
    is allowed, though aliasing one of them would do.
    """

    METADATA_DEPENDENCIES = (libcst.metadata.ParentNodeProvider,)

    VALID = [
        Valid("from a import parse\n"),
        Valid("from a import parse as parse_a\nfrom b import parse as parse_b\n"),  # The two imports clash.
        Valid(
            "from a import item as a_item\n\ndef f(item):\n    return a_item(item)\n"
        ),  # The parameter would hide it.
        Valid("import a.b as b\n\na = 1\n"),  # A bare `import a.b` binds `a`, which the module binds as well.
    ]
    INVALID = [
        Invalid("from a import parse as parse_a\n\nparse_a()\n"),
        # Attributes and keywords bind no name.
        Invalid("from a import parse as parse_a\n\nobj.parse(x=1)\nf(parse=1)\n"),
        Invalid("import a.b as b\n\nb.c()\n"),  # A bare `import a.b` binds `a`, which nothing else spells.
        Invalid("lazy from a import parse as parse_a\n\nparse_a()\n"),
        Invalid("lazy import a.b as b\n\nb.c()\n"),
    ]

    def __init__(self) -> None:
        """Start with no names, until the module they are read from is visited."""
        super().__init__()
        self._aliased: list[tuple[libcst.ImportAlias, str]] = []
        self._spelled: list[str] = []

    def visit_Module(self, node: libcst.Module) -> None:
        """Forget the names of the module visited before."""
        self._aliased = []
        self._spelled = []

    def visit_ImportAlias(self, node: libcst.ImportAlias) -> None:
        """Keep an aliased import to check, and the name the import binds without its alias."""
        bare = libcst.helpers.get_full_name_for_node(node.name) or ""
        if not isinstance(self.get_metadata(libcst.metadata.ParentNodeProvider, node), libcst.ImportFrom):
            bare = bare.split(".")[0]
        if node.asname is not None:
            self._aliased.append((node, bare))
        self._spelled.append(bare)

    def visit_Name(self, node: libcst.Name) -> None:
        """Collect a name the code spells, other than in an import, after a dot, or as the keyword of an argument."""
        parent = self.get_metadata(libcst.metadata.ParentNodeProvider, node)
        if isinstance(parent, libcst.Attribute) and parent.attr is node:
            return
        if isinstance(parent, libcst.Arg) and parent.keyword is node:
            return
        if self._inside_import(node):
            return
        self._spelled.append(node.value)

    def _inside_import(self, node: libcst.CSTNode) -> bool:
        """Return whether the node is part of an import statement."""
        while not isinstance(node, (libcst.Module, libcst.BaseSmallStatement)):
            node = self.get_metadata(libcst.metadata.ParentNodeProvider, node)
        return isinstance(node, (libcst.Import, libcst.ImportFrom, libcst.LazyImport, libcst.LazyImportFrom))

    def leave_Module(self, original_node: libcst.Module) -> None:
        """Report each alias whose imported name nothing else in the module spells."""
        for node, bare in self._aliased:
            if self._spelled.count(bare) == 1:
                self.report(node, message=f"Import `{bare}` without `as`: no other name of the module clashes with it")
