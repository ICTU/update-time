"""Unit tests for reading JSON Lines, telling objects from other values, checking shapes, and finding entries."""

import json
import unittest
from typing import Literal, NotRequired, TypedDict

from mutation_time.mutation import kills

from update_time.formats.json import (
    JSON,
    _is_of,
    _location,
    _object_problem,
    _Shape,  # simplint: ignore[private-import-path] # annotates with it
    _union_problem,
    entry_offset,
    json_lines,
    member_objects,
    shape_problem,
)


class MemberObjectsTest(unittest.TestCase):
    """Unit tests for the members of an object whose members are all objects."""

    @kills.force_false(
        member_objects,
        "not is_object(value)",
        case="a value that is not an object",
        raises="AttributeError: 'list' object has no attribute 'items'",
    )
    @kills.force_true(member_objects, "len(members) == len(value)", case="a member that is not an object")
    def test_the_members_of_an_object_of_objects(self):
        """Test that an object of objects gives its members, and that any other value gives none."""
        self.assertEqual(member_objects({"a": {"version": "1.0"}}), {"a": {"version": "1.0"}})
        for case, value in {"a value that is not an object": [], "a member that is not an object": {"a": None}}.items():
            with self.subTest(case):
                self.assertIsNone(member_objects(value))


class JsonLinesTest(unittest.TestCase):
    """Unit tests for reading the values of JSON Lines text."""

    @kills.replace(
        json_lines,
        "index = _skip_whitespace(text, 0)",
        "index = 0",
        raises="json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
    )
    def test_the_values_the_lines_hold(self):
        """Test that each line gives its value, with the whitespace around the lines skipped."""
        self.assertEqual(json_lines(' {"a": 1}\n[2]\n'), [{"a": 1}, [2]])

    @kills.replace(
        json_lines,
        """index = _skip_whitespace(text, 0)
    while index < len(text):
        value, index = _DECODER.raw_decode(text, index)
        values.append(value)
        index = _skip_whitespace(text, index)""",
        "values = [json_value(line) for line in text.splitlines()]",
    )
    def test_a_line_that_is_not_json_raises_an_error_naming_the_line(self):
        """Test that a line that is not JSON raises an error naming that line of the text."""
        with self.assertRaises(json.JSONDecodeError) as raised:
            json_lines("{}\n{")
        self.assertEqual(raised.exception.lineno, 2)


class EntryOffsetTest(unittest.TestCase):
    """Unit tests for the offset at which a section's own entry for a name starts."""

    def test_the_entry_the_section_declares(self):
        """Test that the entry is found where the section declares it, also where it spells its name with an escape."""
        for case, (contents, name) in {
            "a plain name": ('{\n  "engines": {\n    "node": "18"\n  }\n}\n', '"node"'),
            "a name spelled with a JSON escape": ('{"engines": {"\\u006eode": "18"}}', '"\\u006eode"'),
        }.items():
            with self.subTest(case):
                self.assertEqual(self.offset(contents), contents.index(name))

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

    @kills.force_empty_string(_object_problem, 'f"lacks a value at {_location((*path, missing[0]))}"')
    def test_a_value_without_a_required_key(self):
        """Test that an object lacking a key its TypedDict requires names that key."""
        self.assertEqual(shape_problem({"other": "value"}, _Body), 'lacks a value at ["key"]')

    @kills.force_false(
        shape_problem,
        "isinstance(shape, TypeAliasType)",
        case="a number in a map a type alias names",
        raises="TypeError: the shape check does not know the type form _Map",
    )
    @kills.delete(_location, ", ensure_ascii=False", case="a number in a map at a key outside ASCII")
    @kills.replace(
        _union_problem,
        "return next((problem for problem in problems if problem != wrong_type), wrong_type)",
        "return wrong_type",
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
        case="a list for an object",
    )
    @kills.replace(
        shape_problem,
        "if is_object(value)\n            else _wrong_type(path)",
        'if is_object(value)\n            else ""',
        case="a string for a map",
    )
    @kills.replace(
        shape_problem,
        "if is_array(value)\n            else _wrong_type(path)",
        'if is_array(value)\n            else ""',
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
        raises="TypeError: the shape check does not know the type form "
        "collections.abc.Mapping[str, update_time.formats.json.JSON]",
    )
    @kills.replace(
        shape_problem,
        "origin in {list, Sequence}",
        "origin is list",
        raises="TypeError: the shape check does not know the type form "
        "collections.abc.Sequence[update_time.formats.json.JSON]",
    )
    def test_any_json_value_has_the_shape_of_json(self):
        """Test that any JSON value, objects and arrays nested in each other included, has the shape of `JSON`."""
        self.assertEqual(shape_problem({"key": [1, 1.5, "text", True, None, {}]}, JSON), "")

    @kills.delete(_is_of, " or (shape is float and type(value) is int)")
    def test_an_integer_where_a_float_is_declared(self):
        """Test that a whole number, which JSON writes without a fraction, has the shape of a float."""
        self.assertEqual(shape_problem(7, float), "")

    @kills.replace(shape_problem, "raise TypeError(unknown_form)", 'return ""')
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
