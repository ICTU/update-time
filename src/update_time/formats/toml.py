"""Read, parse, and edit TOML files."""

import tomllib
from dataclasses import dataclass
from functools import reduce
from operator import getitem
from typing import Final, TypeIs, cast
lazy from collections.abc import Iterator, Mapping, MutableMapping, Sequence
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
# A parsed TOML text that preserves the layout.
type Document = tomlkit.TOMLDocument


def parse(text: str) -> TOMLTable | None:
    """Return the TOML parsed into a table, or None when the text isn't valid TOML."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def load(text: str) -> TOMLTable:
    """Return the TOML parsed into a table, raising a `ValueError` that says why the text is not valid TOML."""
    return tomllib.loads(text)


def parse_document(text: str) -> Document | None:
    """Return the TOML parsed into a document that preserves the layout, or None when the text isn't valid TOML."""
    try:
        return tomlkit.parse(text)
    except tomlkit.exceptions.TOMLKitError:
        return None


def load_document(text: str) -> Document:
    """Return the TOML parsed into a document that preserves the layout, raising where the text is not valid TOML."""
    return tomlkit.parse(text)


def plain_table(document: Document) -> TOMLTable:
    """Return a copy of the document as a table without the layout."""
    return document.unwrap()


def dumps(document: Document) -> str:
    """Return the document as the TOML text it stands for."""
    return tomlkit.dumps(document)


def without_nested_value(text: str, *keys: str) -> str:
    """Return the TOML text without the line holding the value, and without the header of a table that this empties."""
    lines = text.split("\n")
    del lines[line_of(text, *keys) - 1]
    *table_keys, _key = keys
    rest = "\n".join(lines)
    if nested_value(tomlkit.parse(rest), *table_keys) != CommentedValue("{}", ""):
        return rest
    header = line_of(rest, *table_keys) - 1
    # The blank line that separates the table from the one above it goes with the table.
    del lines[header - 1 if header and not lines[header - 1].strip() else header : header + 1]
    return "\n".join(lines)


def line_of(text: str, *keys: str) -> int:
    """Return the number of the line holding what the nested keys lead to, which the TOML text has to declare.

    A table of its own is at its first header line.
    """
    document = tomlkit.parse(text)
    # The text that stands in for a value, so the line holding the value can be found.
    placeholder = "update-time: placeholder"
    replace_nested_value(document, *keys, text=placeholder)
    placed = tomlkit.dumps(document)
    return line_number(placed, placed.index(placeholder))


def replace_nested_value(document: Document, *keys: str, text: str) -> None:
    """Put the text in the place of the value the nested keys lead to, on the line that declares the value.

    The lines of the document stay as they are. So a value that is a table of its own, or an array of tables, stays, and
    the text goes into the comment on its first header line, after the comment that line holds. A table that dotted keys
    declare does not have a header, so the text replaces the value of its first key. A value that spans several lines
    makes way for a string spanning as many.
    """
    *table_keys, key = keys
    table = cast("tomlkit.items.Table", reduce(getitem, table_keys, document))
    value = table[key]
    if _is_table_without_header(value):
        replace_nested_value(document, *keys, next(iter(value)), text=text)
        return
    if isinstance(value, tomlkit.items.AoT):
        value = value.body[0]
    if isinstance(value, tomlkit.items.Table):
        value.trivia.comment = f"{value.trivia.comment} {text}"
        return
    # A boolean is not an item of its own in the document, so it is made one.
    extra_lines = tomlkit.item(value).as_string().count("\n")
    table[key] = tomlkit.string(text + "\n" * extra_lines, multiline=True) if extra_lines else text


def _is_table_without_header(value: tomlkit.items.Item | tomlkit.container.OutOfOrderTableProxy) -> bool:
    """Return whether the value is a table that dotted keys declare, which is a proxy where several keys do."""
    return isinstance(value, tomlkit.container.OutOfOrderTableProxy) or (
        isinstance(value, tomlkit.items.Table) and value.is_super_table()
    )


def nested_value(document: Document, *keys: str) -> CommentedValue | None:
    """Return the value the nested keys hold and the comment trailing it, or None when they hold nothing."""
    item = _nested_item(document, *keys)
    return CommentedValue(str(item), item.trivia.comment) if isinstance(item, tomlkit.items.Item) else None


def _nested_item(document: Document, *keys: str) -> Document | tomlkit.items.Item | None:
    """Return the item the nested keys lead to, or None when they lead to nothing."""
    item: Document | tomlkit.items.Item | None = document
    for key in keys:
        item = item.get(key) if isinstance(item, dict) else None
    return item


@dataclass(frozen=True)
class CommentedValue:
    """A value of a TOML document and the comment trailing it, with its leading `#`, or empty where there is none."""

    value: str
    comment: str


def is_table(value: TOML) -> TypeIs[TOMLTable]:
    """Return whether the value is a TOML table rather than another kind of value."""
    return isinstance(value, dict)


def is_array_of_strings(value: TOML) -> TypeIs[Sequence[str]]:
    """Return whether the value is a TOML array holding strings alone."""
    return is_array(value) and all(isinstance(item, str) for item in value)


def is_array(value: TOML) -> TypeIs[Sequence[TOML]]:
    """Return whether the value is a TOML array rather than another kind of value."""
    return isinstance(value, list)


def array_strings(document: Document, *keys: str) -> Iterator[DocumentString]:
    """Yield each string in the array with the given keys, which the document has to declare."""
    array = cast("tomlkit.items.Array", reduce(getitem, keys, document))
    for index, item in enumerate(array):
        if isinstance(item, tomlkit.items.String):
            yield DocumentString(array, index, item)


@dataclass(frozen=True)
class DocumentString:
    """A string in an array or a table of a TOML document, with its index or key there."""

    container: tomlkit.items.Array | tomlkit.items.Table
    key: int | str
    text: tomlkit.items.String

    def replace(self, text: str) -> None:
        """Put the text in the place of the string, quoted the way the string is quoted."""
        container = cast("MutableMapping[int | str, tomlkit.items.String]", self.container)
        container[self.key] = tomlkit.string(text, literal=self.text.as_string().startswith("'"))


def nested_string(document: Document, *keys: str) -> DocumentString:
    """Return the string the nested keys lead to, which the document has to declare."""
    *table_keys, key = keys
    table = cast("tomlkit.items.Table", reduce(getitem, table_keys, document))
    return DocumentString(table, key, cast("tomlkit.items.String", table[key]))


def nested_values(document: Document, *keys: str) -> dict[str, CommentedValue | None]:
    """Return the values of the table the nested keys lead to by their key, with None for a boolean."""
    table = _nested_item(document, *keys)
    return {key: nested_value(document, *keys, key) for key in table} if isinstance(table, dict) else {}


def set_sub_table_value(document: Document, *keys: str, value: str, comment: str) -> None:
    """Set `[<super table>.<table>.<sub-table>] <key>` to the value, with a comment trailing it, adding the sub-table.

    The document has to declare the table. The blank lines and comments ending the sub-table stay at its end.
    Where dotted keys declare the table, the key becomes a dotted key as well, unless the sub-table has a header.
    """
    super_table, table, sub_table, key = keys
    # A document can declare the super table in several parts, of which one can hold the sub-table.
    parts = {
        sub_table in part[table]: part
        for name, part in document.body
        if name is not None and name.key == super_table and isinstance(part, tomlkit.items.Table) and table in part
    }
    part = parts.get(True) or parts[False]
    existing = part[table].get(sub_table)
    dotted_tables = [
        item
        for name, item in part.value.body
        if name is not None and name.key == table and name.is_dotted() and isinstance(item, tomlkit.items.Table)
    ]
    if dotted_tables and (existing is None or isinstance(existing, tomlkit.items.InlineTable)):
        dotted_table = next((item for item in dotted_tables if sub_table in item), dotted_tables[-1])
        # The keys of a sub-table written inline become dotted keys, since an inline table cannot hold a comment.
        for name, item in {**dotted_table.pop(sub_table, {}), key: _commented_item(value, comment)}.items():
            dotted_table.append(tomlkit.key([sub_table, name]), item)
        return
    decorations = _pop_trailing_decorations(existing) if isinstance(existing, tomlkit.items.Table) else []
    set_nested_value(part.value, table, sub_table, key, value=value, comment=comment)
    for decoration in decorations:
        existing.add(decoration)


def _commented_item(value: str, comment: str) -> tomlkit.items.Item:
    """Return the value as an item of a document, with the comment trailing it unless the comment is empty."""
    item = tomlkit.item(value)
    if comment:
        item.comment(comment)
    return item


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


def set_nested_value(document: tomlkit.container.Container, *keys: str, value: str, comment: str = "") -> bool:
    """Set `[<super table>.<table>] <key>` to the value, with an optional comment trailing it, adding the tables.

    An inline table cannot hold a comment, so either table written inline becomes a table. Return False, changing
    nothing, where another kind of value stands in for one of the tables.
    """
    super_table, table, key = keys
    _expand_inline_tables(document, super_table, table)
    parent = document.setdefault(super_table, tomlkit.table(is_super_table=True))
    if not _holds_commented_keys(parent) or (table in parent and not _holds_commented_keys(parent[table])):
        return False
    item = _commented_item(value, comment)
    if table in parent:
        parent[table][key] = item
        return True
    new_table = tomlkit.table()
    new_table[key] = item
    _add_table(document, super_table, table, new_table)
    return True


def _expand_inline_tables(document: tomlkit.container.Container, super_table: str, table: str) -> None:
    """Turn the super table, and the table in it, into tables wherever the document writes them inline."""
    parent = document.get(super_table)
    if isinstance(parent, tomlkit.items.InlineTable):
        _remove_root_key(document, super_table)
        document.append(super_table, _table_from(parent, expanding=table))
    elif isinstance(parent, tomlkit.items.Table) and isinstance(child := parent.get(table), tomlkit.items.InlineTable):
        del parent[table]
        _add_table(document, super_table, table, _table_from(child))


def _remove_root_key(document: tomlkit.container.Container, key: str) -> None:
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


def _add_table(document: tomlkit.container.Container, super_table: str, name: str, table: tomlkit.items.Table) -> None:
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
