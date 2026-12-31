"""Unit tests for the XML file format."""

import unittest
from typing import cast

from update_time.formats.xml import XmlElement, parse


class ParseTest(unittest.TestCase):
    """Unit tests for parsing an XML document."""

    def test_a_document_in_the_encoding_it_declares(self):
        """Test that a document is decoded as its own declaration says, rather than as UTF-8."""
        declared = '<?xml version="1.0" encoding="ISO-8859-1"?>\n<project>\n  <name>café</name>\n</project>\n'
        project = self.root(declared.encode("latin-1"))
        self.assertEqual([name.text for name in project.descendants("name")], ["café"])

    def root(self, content: bytes) -> XmlElement:
        """Return the root element of the XML document, failing the test where the document does not parse."""
        root = parse(content)
        self.assertIsInstance(root, XmlElement)
        return cast("XmlElement", root)

    def test_an_element_whose_text_sits_on_a_line_of_its_own(self):
        """Test that an element's text leaves out the whitespace the document wraps it in."""
        project = self.root(b"<project>\n  <name>\n    probe\n  </name>\n</project>\n")
        self.assertEqual([name.text for name in project.descendants("name")], ["probe"])

    def test_a_document_written_with_a_namespace_prefix(self):
        """Test that an element written with a namespace prefix is found under its plain name."""
        prefixed = (
            '<pom:project xmlns:pom="http://maven.apache.org/POM/4.0.0">\n'
            "  <pom:name>probe</pom:name>\n</pom:project>\n"
        )
        project = self.root(prefixed.encode())
        self.assertEqual([name.text for name in project.descendants("name")], ["probe"])

    def test_an_entity_the_document_does_not_declare_is_skipped(self):
        """Test that an entity the document does not declare drops out of its element's text."""
        undeclared = "<project>\n  <description>&copy; Acme</description>\n  <name>probe</name>\n</project>\n"
        project = self.root(undeclared.encode())
        self.assertEqual([child.text for child in project.children], ["Acme", "probe"])

    def test_a_document_declaring_an_encoding_python_does_not_know(self):
        """Test that a document declaring an unknown encoding is read as unparsable, rather than ending the run."""
        self.assertIsNone(parse(b'<?xml version="1.0" encoding="bogus"?><project/>'))

    def test_a_comment_belongs_to_the_element_it_follows(self):
        """Test that a comment is the comment of the element it follows, stripped, rather than of one before that."""
        commented = "<project>\n  <name>probe</name>\n  <url>https://example.org</url>  <!-- a remark -->\n</project>\n"
        project = self.root(commented.encode())
        self.assertEqual([child.comment for child in project.children], ["", "a remark"])

    def test_a_comment_without_an_element_before_it_is_left_unattached(self):
        """Test that a comment before the root, or opening an element before its first child, is left unattached."""
        commented = "<!-- a header -->\n<project>  <!-- an opening -->\n  <name>probe</name>\n</project>\n"
        project = self.root(commented.encode())
        self.assertEqual([project.comment, *(child.comment for child in project.children)], ["", ""])
