"""Fixit rules for the tests that register mutations, for a project to enable under `[tool.fixit]`."""

from typing import Final

import libcst
from fixit import Invalid, LintRule, Valid
from libcst import matchers

from .mutation import fixed_replacements

_KILLS_REPLACE: Final[matchers.Attribute] = matchers.Attribute(
    value=matchers.Name("kills"), attr=matchers.Name("replace")
)


class KillsReplaceInsteadOfHelper(LintRule):
    """Require a `kills.replace` whose replacement a dedicated `kills` helper writes to use that helper."""

    VALID = [
        Valid('@kills.replace(module, "^v?", "^")\ndef test(self): ...\n'),
        Valid('@kills.delete(module, "v?")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "v?", PREFIX)\ndef test(self): ...\n'),
        Valid("@kills.replace(*MUTATION)\ndef test(self): ...\n"),  # The rule passes over a replacement it cannot read.
        Valid('@kills.replace(module, SNIPPET, "x > 1 or y")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "x > 1", "x > 1")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "def f(a", "def f(")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "return a", "return b")\ndef test(self): ...\n'),
        Valid('@kills.replace(module, "return True", "return False")\ndef test(self): ...\n'),
        # A helper would replace the condition alone, which may not occur once in the code the mutation anchors on.
        Valid('@kills.replace(module, "if x > 1:", "if True:")\ndef test(self): ...\n'),
    ]
    INVALID = [
        Invalid('@kills.replace(module, "v?", "")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "v?", new=r"")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "True")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "False")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "cache[x]", "None")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "log(x)", "pass")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "log(x)", "pa" "ss")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "x > 1 or y")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "x > 1", "not x > 1")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "@cache\\ndef f(", "def f(")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "return cache[x]", "return None")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "return x", "return x or y")\ndef test(self): ...\n'),
        Invalid('@kills.replace(module, "name", \'""\')\ndef test(self): ...\n'),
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
    helper_writing = {replacement: helper for helper, replacement in fixed_replacements().items()}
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
