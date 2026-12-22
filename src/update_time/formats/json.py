"""Read JSON whole or by line, tell objects from arrays, follow keys to an object, check shapes, and find entries.

Note: `import json` below resolves to the standard library's module, not this one — imports are absolute.
"""

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from functools import cache
from types import GenericAlias, UnionType
from typing import Final, TypeAliasType, TypeIs, get_args, get_origin, get_type_hints, is_typeddict

# What reads one JSON value and reports where it ends, and the characters JSON ignores between two values.
_DECODER: Final[json.JSONDecoder] = json.JSONDecoder()
# The name of the format, as a message about a document that does not parse names it.
FORMAT: Final[str] = "JSON"

# Any value of a JSON document: an object, an array, a string, a number, a boolean, or null.
type JSON = Mapping[str, JSON] | Sequence[JSON] | str | int | float | bool | None
# A JSON object: the names of its members, and their values.
type JSONObject = Mapping[str, JSON]
# The keys and the indices that lead from a document to one of its values, one per level.
type JSONPath = tuple[str | int, ...]
# What a type declares a JSON value to be: a class such as a TypedDict, a generic such as `dict[str, str]`, a union, or
# a type alias naming one of those.
type _Shape = type | GenericAlias | UnionType | TypeAliasType


def json_object(text: str) -> JSONObject:
    """Return the object the JSON text holds, raising a `ValueError` where the text holds another value."""
    # Why valid JSON other than an object, such as `[]`, cannot be read as one.
    not_an_object: str = "the JSON is not an object"
    if not is_object(contents := json_value(text)):
        raise ValueError(not_an_object)
    return contents


def is_object(value: JSON) -> TypeIs[JSONObject]:
    """Return whether the value is a JSON object rather than another kind of value."""
    return isinstance(value, dict)


def json_value(text: str) -> JSON:
    """Return the value the JSON text holds, raising a `ValueError` where the text is not JSON."""
    return json.loads(text)


def json_lines(text: str) -> list[JSON]:
    """Return the values the JSON Lines text holds, a line each, raising a `ValueError` where the text is not JSON."""
    values: list[JSON] = []
    index = _skip_whitespace(text, 0)
    while index < len(text):
        value, index = _DECODER.raw_decode(text, index)
        values.append(value)
        index = _skip_whitespace(text, index)
    return values


def _skip_whitespace(contents: str, index: int) -> int:
    """Return the index of the first character at or after `index` that JSON does not ignore."""
    whitespace: str = " \t\n\r"
    while index < len(contents) and contents[index] in whitespace:
        index += 1
    return index


def member_objects(value: JSON) -> dict[str, JSONObject] | None:
    """Return the members of the object, or None where the value is not an object whose members are all objects."""
    if not is_object(value):
        return None
    members = {name: member for name, member in value.items() if is_object(member)}
    return members if len(members) == len(value) else None


def object_at(value: JSON, *keys: str) -> JSONObject | None:
    """Return the object the keys lead to from the value, or None where a level on their path is not an object.

    Where a level leaves a key out, the key reads as an empty object.
    """
    level: JSON = value
    for key in keys:
        level = level.get(key, {}) if is_object(level) else None
    return level if is_object(level) else None


def shape_problem(value: JSON, shape: _Shape, path: JSONPath = ()) -> str:
    """Return what keeps the value at the path from having the shape the type declares, or "" where it has it."""
    shape = shape.__value__ if isinstance(shape, TypeAliasType) else shape
    origin = get_origin(shape)
    if is_typeddict(shape):
        return _object_problem(value, shape, path) if is_object(value) else _wrong_type(path)
    if origin in {dict, Mapping}:
        member_shape = get_args(shape)[1]
        return (
            _members_problem(((*item, member_shape) for item in value.items()), path)
            if is_object(value)
            else _wrong_type(path)
        )
    if origin in {list, Sequence}:
        item_shape = get_args(shape)[0]
        return (
            _members_problem(((*item, item_shape) for item in enumerate(value)), path)
            if is_array(value)
            else _wrong_type(path)
        )
    if origin is UnionType:
        return _union_problem(value, get_args(shape), path)
    if isinstance(shape, type):
        return "" if _is_of(value, shape) else _wrong_type(path)
    unknown_form = f"the shape check does not know the type form {shape!r}"
    raise TypeError(unknown_form)


def _object_problem(value: JSONObject, shape: _Shape, path: JSONPath) -> str:
    """Return what keeps the object at the path from having the keys and the values the TypedDict declares."""
    required: frozenset[str] = getattr(shape, "__required_keys__", frozenset())
    if missing := sorted(required - value.keys()):
        return f"lacks a value at {_location((*path, missing[0]))}"
    fields = _fields(shape)
    return _members_problem(((key, item, fields[key]) for key, item in value.items() if key in fields), path)


def _location(path: JSONPath) -> str:
    """Return the path of keys and indices to a value in brackets, as JavaScript and Python spell a lookup."""
    return "".join(f"[{json.dumps(step, ensure_ascii=False)}]" for step in path)


@cache
def _fields(shape: _Shape) -> dict[str, _Shape]:
    """Return the shape of the value under each key the TypedDict declares, worked out once per TypedDict."""
    return get_type_hints(shape)


def _wrong_type(path: JSONPath) -> str:
    """Return that the value at the path, the whole document where the path is empty, is of another type."""
    return f"holds a value of the wrong type at {_location(path)}" if path else "is of the wrong type"


def _members_problem(members: Iterable[tuple[str | int, JSON, _Shape]], path: JSONPath) -> str:
    """Return what keeps the first member below the path from having the shape given beside it, or "" for none."""
    return next((problem for key, item, shape in members if (problem := shape_problem(item, shape, (*path, key)))), "")


def is_array(value: JSON) -> TypeIs[Sequence[JSON]]:
    """Return whether the value is a JSON array rather than another kind of value."""
    return isinstance(value, list)


def _union_problem(value: JSON, members: tuple[_Shape, ...], path: JSONPath) -> str:
    """Return what keeps the value from having the shape of any member, or "" where it has the shape of one.

    A member of another kind than the value, such as a string for an object, reports the wrong type at the path. So
    the problem of a member of the value's own kind, found below the path, says where the value goes wrong.
    """
    problems = [shape_problem(value, member, path) for member in members]
    if "" in problems:
        return ""
    wrong_type = _wrong_type(path)
    return next((problem for problem in problems if problem != wrong_type), wrong_type)


def _is_of(value: JSON, shape: type) -> bool:
    """Return whether the value is of the class, where a float takes a whole number as well."""
    # JSON writes a whole number without a fraction, so Python reads a float that happens to be whole as an int.
    return type(value) is shape or (shape is float and type(value) is int)


def entry_offset(contents: str, *keys: str) -> int | None:
    """Return the offset of the entry that the keys name, one level per key, or None where the document lacks it.

    Each key names a member of the object the key before it leads to, the first one a member of the document
    itself. The document's structure decides which entry that is, so a key of the same name at another depth or in
    another object is passed over, and so is a value that spells the name.
    """
    offset = None
    value_offset = _skip_whitespace(contents, 0)
    for key in keys:
        members = _members(contents, value_offset)
        found = next(((name_offset, value) for member, name_offset, value in members if member == key), None)
        if found is None:
            return None
        offset, value_offset = found
    return offset


def _members(contents: str, start: int) -> Iterator[tuple[str, int, int]]:
    """Yield each member of the JSON object opening at `start`: its name, and where the name and its value sit.

    A `start` that opens no object yields nothing, so a section declared as anything but an object holds no entry.
    The decoder reads each name and each value, so a name spelled with an escape is the name it spells, and a
    nested object is stepped over whole rather than descended into.
    """
    if start >= len(contents) or contents[start] != "{":
        return
    index = _skip_whitespace(contents, start + 1)
    while index < len(contents) and contents[index] == '"':
        name_offset = index
        name, index = _DECODER.raw_decode(contents, index)
        value_offset = _skip_whitespace(contents, _skip_whitespace(contents, index) + 1)
        yield name, name_offset, value_offset
        _value, index = _DECODER.raw_decode(contents, value_offset)
        index = _skip_whitespace(contents, index)
        if index < len(contents) and contents[index] == ",":
            index = _skip_whitespace(contents, index + 1)
