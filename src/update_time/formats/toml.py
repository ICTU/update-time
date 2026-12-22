"""Read, parse, and edit TOML files."""

import tomllib
from dataclasses import dataclass
from functools import reduce
from operator import getitem
from typing import Final, TypeIs, cast
lazy from collections.abc import Mapping, Sequence
lazy from datetime import date, time

import tomlkit
import tomlkit.container
import tomlkit.exceptions
import tomlkit.items

from update_time.primitives.text import line_number

# What this format is called in a message about a file that does not parse.
FORMAT: Final[str] = "TOML"

# Any value of a TOML document: a table, an array, a string, a number, a boolean, a date, or a time.
type TOML = Mapping[str, TOML] | Sequence[TOML] | str | int | float | bool | date | time
# A table of a TOML document, which maps each of its keys to a value.
type TOMLTable = Mapping[str, TOML]


def parse(text: str) -> TOMLTable | None:
    """Return the TOML parsed into a table, or None when the text isn't valid TOML."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def load(text: str) -> TOMLTable:
    """Return the TOML parsed into a table, raising a `ValueError` that says why the text is not valid TOML."""
    return tomllib.loads(text)


def parse_document(text: str) -> tomlkit.TOMLDocument | None:
    """Return the TOML parsed into a document that preserves the layout, or None when the text isn't valid TOML."""
    try:
        return tomlkit.parse(text)
    except tomlkit.exceptions.TOMLKitError:
        return None


def load_document(text: str) -> tomlkit.TOMLDocument:
    """Return the TOML parsed into a document that preserves the layout, raising where the text is not valid TOML."""
    return tomlkit.parse(text)


def dumps(document: tomlkit.TOMLDocument) -> str:
    """Return the document as the TOML text it stands for."""
    return tomlkit.dumps(document)


def line_of(text: str, table: str, key: str) -> int:
    """Return the number of the line holding the key of the table, which the TOML text has to declare."""
    document = tomlkit.parse(text)
    # The text that stands in for a value, so the line holding the value can be found.
    placeholder = "update-time: placeholder"
    cast("dict[str, object]", document[table])[key] = placeholder
    placed = tomlkit.dumps(document)
    return line_number(placed, placed.index(placeholder))


def is_table(value: TOML) -> TypeIs[TOMLTable]:
    """Return whether the value is a TOML table rather than another kind of value."""
    return isinstance(value, dict)


def is_array_of_strings(value: TOML) -> TypeIs[Sequence[str]]:
    """Return whether the value is a TOML array holding strings alone."""
    return is_array(value) and all(isinstance(item, str) for item in value)


def is_array(value: TOML) -> TypeIs[Sequence[TOML]]:
    """Return whether the value is a TOML array rather than another kind of value."""
    return isinstance(value, list)


def is_string(value: object) -> TypeIs[tomlkit.items.String]:
    """Return whether the value is a TOML string rather than another kind of item."""
    return isinstance(value, tomlkit.items.String)


def nested_array(document: tomlkit.TOMLDocument, *keys: str) -> tomlkit.items.Array:
    """Return the array the nested keys lead to, which the document has to declare."""
    return cast("tomlkit.items.Array", reduce(getitem, keys, document))


def nested_table(document: tomlkit.TOMLDocument, *keys: str) -> tomlkit.items.Table:
    """Return the table the nested keys lead to, which the document has to declare."""
    return cast("tomlkit.items.Table", reduce(getitem, keys, document))


def replace_value(table: tomlkit.items.Table, key: str, text: str) -> None:
    """Put the text in the place of the value of the table's key, on the line that declares the key.

    The lines of the document stay as they are. So a value that is a table of its own, or an array of tables, stays, and
    the text goes into the comment on its first header line, after the comment that line holds. A value that spans
    several lines makes way for a string spanning as many.
    """
    value = table[key]
    if isinstance(value, tomlkit.items.AoT):
        value = value.body[0]
    if isinstance(value, tomlkit.items.Table):
        value.trivia.comment = f"{value.trivia.comment} {text}"
        return
    extra_lines = value.as_string().count("\n")
    table[key] = tomlkit.string(text + "\n" * extra_lines, multiline=True) if extra_lines else text


def nested_value(document: tomlkit.TOMLDocument, *keys: str) -> CommentedValue | None:
    """Return the value the nested keys hold and the comment trailing it, or None when they hold nothing."""
    item: tomlkit.TOMLDocument | tomlkit.items.Item | None = document
    for key in keys:
        item = item.get(key) if isinstance(item, dict) else None
    if not isinstance(item, tomlkit.items.Item):
        return None
    return CommentedValue(str(item), item.trivia.comment)


@dataclass(frozen=True)
class CommentedValue:
    """A value of a TOML document and the comment trailing it, with its leading `#`, or empty where there is none."""

    value: str
    comment: str


def set_nested_value(document: tomlkit.TOMLDocument, *keys: str, value: str, comment: str = "") -> bool:
    """Set `[<super table>.<table>] <key>` to the value, with an optional comment trailing it, adding the tables.

    An inline table cannot hold a comment, so either table written inline becomes a table. Return False, changing
    nothing, where another kind of value stands in for one of the tables.
    """
    super_table, table, key = keys
    _expand_inline_tables(document, super_table, table)
    parent = document.setdefault(super_table, tomlkit.table(is_super_table=True))
    if not _holds_commented_keys(parent) or (table in parent and not _holds_commented_keys(parent[table])):
        return False
    item = tomlkit.item(value)
    if comment:
        item.comment(comment)
    if table in parent:
        parent[table][key] = item
        return True
    new_table = tomlkit.table()
    new_table[key] = item
    _add_table(document, super_table, table, new_table)
    return True


def _expand_inline_tables(document: tomlkit.TOMLDocument, super_table: str, table: str) -> None:
    """Turn the super table, and the table in it, into tables wherever the document writes them inline."""
    parent = document.get(super_table)
    if isinstance(parent, tomlkit.items.InlineTable):
        _remove_root_key(document, super_table)
        document.append(super_table, _table_from(parent, expanding=table))
    elif isinstance(parent, tomlkit.items.Table) and isinstance(child := parent.get(table), tomlkit.items.InlineTable):
        del parent[table]
        _add_table(document, super_table, table, _table_from(child))


def _remove_root_key(document: tomlkit.TOMLDocument, key: str) -> None:
    """Remove the key from the document, and the blank lines after it when it is the document's first key."""
    body = document.body
    index = next(index for index, (name, _) in enumerate(body) if name is not None and name.key == key)
    del document[key]
    if any(name is not None for name, _ in body[:index]):
        return
    while index + 1 < len(body) and body[index + 1][0] is None and _is_blank_line(body[index + 1][1]):
        del body[index + 1]


def _is_blank_line(item: tomlkit.items.Item) -> bool:
    """Return whether the item is a blank line."""
    return isinstance(item, tomlkit.items.Whitespace) and "\n" in item.s


def _table_from(inline: tomlkit.items.InlineTable, expanding: str = "") -> tomlkit.items.Table:
    """Return a table holding the inline table's items, with the item named `expanding` turned into a table too."""
    items = [
        (key.key, _table_from(item) if key.key == expanding and isinstance(item, tomlkit.items.InlineTable) else item)
        for key, item in inline.value.body
        if key is not None
    ]
    table = tomlkit.table(is_super_table=all(isinstance(item, tomlkit.items.Table) for _, item in items))
    for key, item in items:
        if not isinstance(item, tomlkit.items.Table):
            item.trivia.trail = "\n"
        table.append(key, item)
    return table


def _holds_commented_keys(item: object) -> TypeIs[tomlkit.items.Table | tomlkit.container.OutOfOrderTableProxy]:
    """Return whether the item is a table that can hold a commented key, rather than an inline table or a value."""
    return isinstance(item, tomlkit.items.Table | tomlkit.container.OutOfOrderTableProxy)


def _add_table(document: tomlkit.TOMLDocument, super_table: str, name: str, table: tomlkit.items.Table) -> None:
    """Add the table after the last table of the first part of the super table, and a blank line after it if needed.

    The blank lines and comments ending the table before it lead into what follows, so they move after the new table.
    """
    index = next(index for index, (key, _) in enumerate(document.body) if key is not None and key.key == super_table)
    part = cast("tomlkit.items.Table", document.body[index][1])
    decorations = _pop_trailing_decorations(_last_table(part))
    following: list[tomlkit.items.Item] = [*decorations, *(item for _, item in document.body[index + 1 : index + 2])]
    if following and not _is_blank_line(following[0]):
        table.add(tomlkit.nl())
    for decoration in decorations:
        table.add(decoration)
    part.append(name, table)


def _pop_trailing_decorations(table: tomlkit.items.Table) -> list[tomlkit.items.Whitespace | tomlkit.items.Comment]:
    """Remove the blank lines and comments ending the table's body, and return them in order."""
    body = table.value.body
    decorations: list[tomlkit.items.Whitespace | tomlkit.items.Comment] = []
    while (
        body
        and body[-1][0] is None
        and isinstance(item := body[-1][1], tomlkit.items.Whitespace | tomlkit.items.Comment)
    ):
        body.pop()
        decorations.insert(0, item)
    return decorations


def _last_table(table: tomlkit.items.Table) -> tomlkit.items.Table:
    """Return the table rendered last within the table: the table itself, or its last sub-table, nested or not."""
    while keyed := [item for key, item in table.value.body if key is not None]:
        last = keyed[-1]
        if isinstance(last, tomlkit.items.AoT):  # AoT = Array of Tables
            last = last.body[-1]
        if not isinstance(last, tomlkit.items.Table):
            break
        table = last
    return table


def string(text: str, *, quoted_as: tomlkit.items.String) -> tomlkit.items.String:
    """Return the text as a TOML string, quoted the way the given string is quoted."""
    return tomlkit.string(text, literal=quoted_as.as_string().startswith("'"))
