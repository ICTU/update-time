"""Unit tests for asking the language server about the names in Python files."""

import io
import json
import subprocess  # nosec
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock, Mock, patch
lazy from collections.abc import Generator

from mutation_time.mutation import kills

from refactor_time.language_server import LanguageServer, LanguageServerError, Position, language_server

from shared.tests.file_mocks import FakeFiles

# Where `src/pkg/mod.py` defines `target`.
_DEFINITION: Final[Position] = Position(path=Path("src/pkg/mod.py"), line=1, column=4)

# What the server answers the request that starts a session with.
_INITIALIZED: Final[dict] = {"id": 1, "result": {"capabilities": {}}}


# The text of that file.
_SOURCE: Final[str] = "\ndef target():\n    pass\n"


class LanguageServerTest(unittest.TestCase):
    """Unit tests for the requests a session makes, and the answers it reads."""

    @kills.delete(LanguageServer.usages, " if reference != definition")
    @kills.force_false(LanguageServer.usages, "True")
    def test_the_usages_the_server_answers_with(self):
        """Test that the usages include an import but not the definition, and the server is answered when it asks."""
        user = Path("src/my pkg/user.py")
        imported, called = Position(path=user, line=0, column=20), Position(path=user, line=2, column=4)
        with self.serving(
            {"method": "window/logMessage", "params": {"message": "Starting"}},
            {"id": 2, "method": "workspace/configuration", "params": {"items": []}},
            {"id": 2, "result": [_location(place) for place in (_DEFINITION, imported, called)]},
            {"id": 3, "result": None},
        ) as server:
            found = server.usages(_DEFINITION)
        self.assertEqual(found, [imported, called])
        sent = self.sent()
        document = {"uri": (Path.cwd() / _DEFINITION.path).as_uri()}
        params = {message["method"]: message.get("params", {}) for message in sent if "method" in message}
        self.assertEqual(params["initialize"]["rootUri"], Path.cwd().as_uri())
        self.assertEqual(
            params["textDocument/didOpen"],
            {"textDocument": {**document, "languageId": "python", "version": 1, "text": _SOURCE}},
        )
        self.assertEqual(
            params["textDocument/references"],
            {
                "textDocument": document,
                "position": {"line": 1, "character": 4},
                "context": {"includeDeclaration": True},
            },
        )
        self.assertIn({"jsonrpc": "2.0", "id": 2, "result": None}, sent)
        self.assertEqual(
            sent[-2:], [{"jsonrpc": "2.0", "id": 3, "method": "shutdown"}, {"jsonrpc": "2.0", "method": "exit"}]
        )

    @contextmanager
    def serving(self, *answers: dict, failure: OSError | None = None) -> Generator[LanguageServer]:
        """Run a session with a server that writes the answers once it started, or that fails to start."""
        self._written: list[bytes] = []
        server = MagicMock(stdout=io.BytesIO(_framed(_INITIALIZED, *answers)))
        server.stdin.write.side_effect = self._written.append
        self.popen = Mock(return_value=MagicMock(__enter__=Mock(return_value=server)), side_effect=failure)
        files = FakeFiles({_DEFINITION.path: _SOURCE})
        with patch("subprocess.Popen", self.popen), files.patched(), language_server() as session:
            yield session

    def sent(self) -> list[dict]:
        """Return the messages the session sent, without the headers that frame them."""
        messages, stream = [], b"".join(self._written)
        while stream:
            header, _, rest = stream.partition(b"\r\n\r\n")
            length = int(header.split(b":")[1])
            messages.append(json.loads(rest[:length]))
            stream = rest[length:]
        return messages

    @kills.delete(language_server, ', "server"')
    def test_ty_is_the_server(self):
        """Test that a session starts ty itself, whatever manages the project's environment."""
        with self.serving({"id": 2, "result": None}):
            self.popen.assert_called_once_with(
                ("ty", "server"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            )

    @kills.delete_statement(LanguageServer._ask, "self._opened.add(position.path)")
    def test_a_file_is_opened_once(self):
        """Test that two requests about one file open the file once, since the protocol forbids opening it again."""
        with self.serving({"id": 2, "result": []}, {"id": 3, "result": []}, {"id": 4, "result": None}) as server:
            server.usages(_DEFINITION)
            server.usages(Position(path=_DEFINITION.path, line=2, column=4))
        methods = [message["method"] for message in self.sent()]
        self.assertEqual(methods.count("textDocument/references"), 2)
        self.assertEqual(methods.count("textDocument/didOpen"), 1)

    def test_the_overrides_of_a_method(self):
        """Test that the server is asked for the implementations of a method, which are the method and its overrides."""
        override = Position(path=Path("src/pkg/user.py"), line=2, column=8)
        locations = [_location(place) for place in (_DEFINITION, override)]
        with self.serving({"id": 2, "result": locations}, {"id": 3, "result": None}) as server:
            self.assertEqual(server.overrides(_DEFINITION), [_DEFINITION, override])
        self.assertIn("textDocument/implementation", [message["method"] for message in self.sent()])

    @kills.force_true(LanguageServer._positions, 'location["uri"].startswith(root)', raises=ValueError)
    def test_the_definitions_of_a_name(self):
        """Test that the server is asked where a name is defined, and a place outside the repository is left out."""
        typeshed = {"uri": "file:///typeshed/functools.pyi", "range": {"start": {"line": 1, "character": 4}}}
        with self.serving({"id": 2, "result": [_location(_DEFINITION), typeshed]}, {"id": 3, "result": None}) as server:
            self.assertEqual(server.definitions(_DEFINITION), [_DEFINITION])
        self.assertIn("textDocument/definition", [message["method"] for message in self.sent()])

    @kills.replace(language_server, "utf-32", "utf-16")
    def test_the_places_a_rename_edits(self):
        """Test that a rename gives the place of each edit, its column in characters as Python counts them."""
        user = Path("src/pkg/user.py")
        edits = {
            (Path.cwd() / path).as_uri(): [{"range": {"start": {"line": line, "character": column}}, "newText": "new"}]
            for path, line, column in ((_DEFINITION.path, 1, 4), (user, 2, 8))
        }
        with self.serving({"id": 2, "result": {"changes": edits}}, {"id": 3, "result": None}) as server:
            places = server.rename(_DEFINITION, "new")
        self.assertEqual(places, [_DEFINITION, Position(path=user, line=2, column=8)])
        initialize, _, _, asked, *_ = self.sent()
        self.assertEqual(initialize["params"]["capabilities"], {"general": {"positionEncodings": ["utf-32"]}})
        self.assertEqual((asked["method"], asked["params"]["newName"]), ("textDocument/rename", "new"))

    def test_an_answer_without_a_result(self):
        """Test that an answer of null gives an empty list, as ty answers about a place outside any name."""
        with self.serving(*({"id": number, "result": None} for number in (2, 3, 4))) as server:
            self.assertEqual((server.usages(_DEFINITION), server.rename(_DEFINITION, "new")), ([], []))

    def test_a_server_that_fails(self):
        """Test that a server that does not start, answers with an error, or stops answering raises, saying why."""
        for case, (failure, answers, reason) in {
            "not started": (FileNotFoundError(2, "No such file or directory", "ty"), [], "No such file or directory"),
            "an error answer": (None, [{"id": 2, "error": {"message": "boom"}}], "boom"),
            "a closed output": (None, [], "stopped answering"),
        }.items():
            with (
                self.subTest(case),
                self.assertRaisesRegex(LanguageServerError, reason),
                self.serving(*answers, failure=failure) as server,
            ):
                server.usages(_DEFINITION)


def _location(place: Position) -> dict:
    """Return the position as the language server writes it."""
    start = {"line": place.line, "character": place.column}
    return {"uri": (Path.cwd() / place.path).as_uri(), "range": {"start": start}}


def _framed(*messages: dict) -> bytes:
    """Return the messages as the language server writes them, each behind the headers that frame it."""
    frames = []
    for message in messages:
        body = json.dumps({"jsonrpc": "2.0", **message}).encode()
        headers = f"Content-Length: {len(body)}\r\nContent-Type: application/vscode-jsonrpc\r\n\r\n".encode()
        frames.append(headers + body)
    return b"".join(frames)
