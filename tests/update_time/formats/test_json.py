"""Unit tests for telling the objects of a JSON document from other values, and finding where it declares an entry."""

import unittest

from mutation_time.mutation import kills
from update_time.formats.json import entry_offset, member_objects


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
