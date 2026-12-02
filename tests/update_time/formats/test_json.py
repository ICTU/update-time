"""Unit tests for telling the objects of a JSON document from other values, checking its shape, and finding entries."""

import unittest
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict

from mutation_time.mutation import kills
from update_time.formats.json import (
    JSON,
    _is_of,
    _location,
    _object_problem,
    _union_problem,
    entry_offset,
    member_objects,
    shape_problem,
)

if TYPE_CHECKING:
    from update_time.formats.json import _Shape  # simplint: ignore[private-import-path] # annotates with it


class MemberObjectsTest(unittest.TestCase):
    """Unit tests for the members of an object whose members are all objects."""

    @kills.force_false(
        member_objects,
        "not is_object(value)",
        "a value other than an object is read as an object of objects",
        case="a value that is not an object",
        raises="AttributeError: 'list' object has no attribute 'items'",
    )
    @kills.replace(
        member_objects,
        "if len(members) == len(value) else None",
        "if True else None",
        "an object with a member other than an object is read as one without that member",
        case="a member that is not an object",
    )
    def test_the_members_of_an_object_of_objects(self):
        """Test that an object of objects gives its members, and that any other value gives none."""
        self.assertEqual(member_objects({"a": {"version": "1.0"}}), {"a": {"version": "1.0"}})
        for case, value in {"a value that is not an object": [], "a member that is not an object": {"a": None}}.items():
            with self.subTest(case):
                self.assertIsNone(member_objects(value))


class EntryOffsetTest(unittest.TestCase):
    """Unit tests for the offset at which a section's own entry for a name starts."""

    def test_the_entry_the_section_declares(self):
        """Test that the entry is found where the section declares it."""
        contents = '{\n  "engines": {\n    "node": "18"\n  }\n}\n'
        self.assertEqual(self.offset(contents), contents.index('"node"'))

    @staticmethod
    def offset(contents: str) -> int | None:
        """Return where the document's `engines` section declares `node`."""
        return entry_offset(contents, "engines", "node")

    def test_a_section_nested_in_another_one(self):
        """Test that a section of the same name nested in another one is not taken for the section."""
        contents = (
            "{\n"
            '  "overrides": {\n    "engines": {\n      "node": "16"\n    }\n  },\n'
            '  "engines": {\n    "node": "18"\n  }\n'
            "}\n"
        )
        self.assertEqual(self.offset(contents), contents.rindex('"node"'))

    def test_a_name_spelled_with_an_escape(self):
        """Test that the entry is found although it spells its name with a JSON escape."""
        contents = '{"engines": {"\\u006eode": "18"}}'
        self.assertEqual(self.offset(contents), contents.index('"\\u006eode"'))

    def test_a_document_declaring_no_such_entry(self):
        """Test that a document declaring no such entry has no offset to report."""
        for case, contents in (
            ("no such section", '{"dependencies": {"react": "^18.0.0"}}'),
            ("a section declaring no such name", '{"engines": {"npm": ">=10"}}'),
            ("a section that is not an object", '{"engines": "18"}'),
        ):
            with self.subTest(case=case):
                self.assertIsNone(self.offset(contents))


class ShapeProblemTest(unittest.TestCase):
    """Unit tests for what keeps a JSON value from having the shape its type declares."""

    @kills.replace(
        _object_problem,
        'return f"lacks a value at {_location((*path, missing[0]))}"',
        'return ""',
        "the source gets a body without the key it reads, and ends the run",
    )
    def test_a_value_without_a_required_key(self):
        """Test that an object lacking a key its TypedDict requires names that key."""
        self.assertEqual(shape_problem({"other": "value"}, _Body), 'lacks a value at ["key"]')

    @kills.force_false(
        shape_problem,
        "isinstance(shape, TypeAliasType)",
        "the source gets a value of another shape than a type alias names, and ends the run",
        case="a number in a map a type alias names",
        raises="TypeError: the shape check does not know the type form _Map",
    )
    @kills.delete(
        _location,
        ", ensure_ascii=False",
        "a warning names a key outside ASCII by its escape codes, so the reader cannot find it in the answer",
        case="a number in a map at a key outside ASCII",
    )
    @kills.replace(
        _union_problem,
        "return next((problem for problem in problems if problem != wrong_type), wrong_type)",
        "return wrong_type",
        "the warning names the union instead of the key where the value goes wrong",
        case="a number in a nested object",
    )
    def test_a_value_of_the_wrong_type(self):
        """Test that a value of another type than its type declares names where the value sits."""
        # Each case names the value, its type, and where the value of the wrong type sits.
        cases: dict[str, tuple[JSON, _Shape, str]] = {
            "a number in a map a type alias names": ([{"1.0.0": 5}], list[_Map], '[0]["1.0.0"]'),
            "a number in a map at a key outside ASCII": ({"café": 5}, dict[str, str], '["café"]'),
            "a number in a nested object": (
                {"key": "value", "nested": {"url": 5}},
                _Body,
                '["nested"]["url"]',
            ),
        }
        for case, (value, shape, location) in cases.items():
            with self.subTest(case):
                self.assertEqual(shape_problem(value, shape), f"holds a value of the wrong type at {location}")

    @kills.replace(
        shape_problem,
        "if is_object(value) else _wrong_type(path)",
        'if is_object(value) else ""',
        "the source gets another kind of value where it reads an object, and ends the run",
        case="a list for an object",
    )
    @kills.replace(
        shape_problem,
        "if is_object(value)\n            else _wrong_type(path)",
        'if is_object(value)\n            else ""',
        "the source gets another kind of value where it reads a map, and ends the run",
        case="a string for a map",
    )
    @kills.replace(
        shape_problem,
        "if is_array(value)\n            else _wrong_type(path)",
        'if is_array(value)\n            else ""',
        "the source gets another kind of value where it reads a list, and ends the run",
        case="an object for a list",
    )
    def test_a_value_of_another_kind_than_an_object_map_or_list(self):
        """Test that a value where its type declares an object, a map, or a list names where it sits, if anywhere."""
        # Each case names the value, its type, and the problem.
        cases: dict[str, tuple[JSON, _Shape, str]] = {
            "a list for an object": (["value"], _Body, "is of the wrong type"),
            "a string for a map": (["text"], list[dict[str, str]], "holds a value of the wrong type at [0]"),
            "an object for a list": ({"key": "value"}, list[_Body], "is of the wrong type"),
        }
        for case, (value, shape, problem) in cases.items():
            with self.subTest(case):
                self.assertEqual(shape_problem(value, shape), problem)

    @kills.replace(
        shape_problem,
        "origin in {dict, Mapping}",
        "origin is dict",
        "an answer whose type declares a part as any JSON value ends the run with a traceback",
        raises="TypeError: the shape check does not know the type form "
        "collections.abc.Mapping[str, update_time.formats.json.JSON]",
    )
    @kills.replace(
        shape_problem,
        "origin in {list, Sequence}",
        "origin is list",
        "an answer whose type declares a part as any JSON value ends the run with a traceback",
        raises="TypeError: the shape check does not know the type form "
        "collections.abc.Sequence[update_time.formats.json.JSON]",
    )
    def test_any_json_value_has_the_shape_of_json(self):
        """Test that any JSON value, objects and arrays nested in each other included, has the shape of `JSON`."""
        self.assertEqual(shape_problem({"key": [1, 1.5, "text", True, None, {}]}, JSON), "")

    @kills.delete(
        _is_of,
        " or (shape is float and type(value) is int)",
        "an answer giving a whole number where its type declares a float is warned about and dropped",
    )
    def test_an_integer_where_a_float_is_declared(self):
        """Test that a whole number, which JSON writes without a fraction, has the shape of a float."""
        self.assertEqual(shape_problem(7, float), "")

    @kills.replace(
        shape_problem,
        "raise TypeError(unknown_form)",
        'return ""',
        "a body type written with a type form the check does not know leaves the value unchecked",
    )
    def test_a_type_form_the_check_does_not_know_raises(self):
        """Test that a type form the check cannot check a value against, such as a literal, raises."""
        with self.assertRaises(TypeError):
            shape_problem({"literal": "a"}, _Unknown)


class _Body(TypedDict):
    """A type with a key it requires, and one it does not that holds a union of types."""

    key: str
    nested: NotRequired[_Nested | str]


class _Unknown(TypedDict):
    """A type whose key holds a type form the check does not know."""

    literal: NotRequired[Literal["a"]]


class _Nested(TypedDict):
    """A type nested in another, with a key it requires."""

    url: str


# A map that a type alias names, as OSV's records name their events.
type _Map = dict[str, str]
