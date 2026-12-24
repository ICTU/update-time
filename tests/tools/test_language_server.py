"""Unit tests for asking the language server about the names in Python files."""

import io
import json
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Final
from unittest.mock import MagicMock, Mock, patch
lazy from collections.abc import Generator

from mutation_time.mutation import kills
from tools.language_server import LanguageServerError, Position, _LanguageServer, language_server

from tests.file_mocks import patch_pathlib_path

# Where `src/pkg/mod.py` defines `target`.
_DEFINITION: Final[Position] = Position(path=Path("src/pkg/mod.py"), line=0, column=4)

# What the server answers the request that starts a session with.
_INITIALIZED: Final[dict] = {"id": 1, "result": {"capabilities": {}}}


@patch_pathlib_path(read_text="def target():\n    pass\n")
class LanguageServerTest(unittest.TestCase):
    """Unit tests for the requests a session makes, and the answers it reads."""

    def test_the_usages_the_server_answers_with(self):
        """Test that the server is asked about the definition's position, and answered when it asks something."""
        user, start = Path("src/pkg/user.py"), {"line": 2, "character": 4}
        with self.serving(
            {"method": "window/logMessage", "params": {"message": "Starting"}},
            {"id": 2, "method": "workspace/configuration", "params": {"items": []}},
            {"id": 2, "result": [{"uri": (Path.cwd() / user).as_uri(), "range": {"start": start, "end": start}}]},
            {"id": 3, "result": None},
        ) as server:
            found = server.usages(_DEFINITION)
        self.assertEqual(found, [Position(path=user, line=2, column=4)])
        sent = self.sent()
        asked = next(message for message in sent if message.get("method") == "textDocument/references")
        self.assertEqual(asked["params"]["position"], {"line": 0, "character": 4})
        self.assertIn({"jsonrpc": "2.0", "id": 2, "result": None}, sent)
        self.assertEqual(
            sent[-2:], [{"jsonrpc": "2.0", "id": 3, "method": "shutdown"}, {"jsonrpc": "2.0", "method": "exit"}]
        )

    @contextmanager
    def serving(self, *answers: dict, failure: OSError | None = None) -> Generator[_LanguageServer]:
        """Run a session with a server that writes the answers once it started, or that fails to start."""
        self._written: list[bytes] = []
        server = MagicMock(stdout=io.BytesIO(_framed(_INITIALIZED, *answers)))
        server.stdin.write.side_effect = self._written.append
        process = MagicMock(__enter__=Mock(return_value=server))
        with (
            patch("subprocess.Popen", Mock(return_value=process, side_effect=failure)),
            language_server() as session,
        ):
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

    @kills.delete_statement(_LanguageServer._ask, "self._opened.add(position.path)")
    def test_a_file_is_opened_once(self):
        """Test that two requests about one file open the file once, since the protocol forbids opening it again."""
        with self.serving({"id": 2, "result": []}, {"id": 3, "result": []}, {"id": 4, "result": None}) as server:
            server.usages(_DEFINITION)
            server.usages(Position(path=_DEFINITION.path, line=1, column=4))
        methods = [message["method"] for message in self.sent()]
        self.assertEqual(methods.count("textDocument/references"), 2)
        self.assertEqual(methods.count("textDocument/didOpen"), 1)

    def test_the_overrides_of_a_method(self):
        """Test that the server is asked for the implementations of a method, which are the method and its overrides."""
        override = Position(path=Path("src/pkg/user.py"), line=2, column=8)
        locations = [
            {
                "uri": (Path.cwd() / place.path).as_uri(),
                "range": {"start": {"line": place.line, "character": place.column}},
            }
            for place in (_DEFINITION, override)
        ]
        with self.serving({"id": 2, "result": locations}, {"id": 3, "result": None}) as server:
            self.assertEqual(server.overrides(_DEFINITION), [_DEFINITION, override])
        self.assertIn("textDocument/implementation", [message["method"] for message in self.sent()])

    @kills.replace(language_server, "utf-32", "utf-16")
    def test_the_places_a_rename_edits(self):
        """Test that a rename gives the place of each edit, its column in characters as Python counts them."""
        user = Path("src/pkg/user.py")
        edits = {
            (Path.cwd() / path).as_uri(): [{"range": {"start": {"line": line, "character": column}}, "newText": "new"}]
            for path, line, column in ((_DEFINITION.path, 0, 4), (user, 2, 8))
        }
        with self.serving({"id": 2, "result": {"changes": edits}}, {"id": 3, "result": None}) as server:
            places = server.rename(_DEFINITION, "new")
        self.assertEqual(places, [_DEFINITION, Position(path=user, line=2, column=8)])
        initialize, _, _, asked, *_ = self.sent()
        self.assertEqual(initialize["params"]["capabilities"], {"general": {"positionEncodings": ["utf-32"]}})
        self.assertEqual((asked["method"], asked["params"]["newName"]), ("textDocument/rename", "new"))

    def test_a_server_that_fails(self):
        """Test that a server that does not start, answers with an error, or stops answering raises, saying why."""
        cases = {
            "not started": (FileNotFoundError(2, "No such file or directory", "uv"), [], "No such file or directory"),
            "an error answer": (None, [{"id": 2, "error": {"message": "boom"}}], "boom"),
            "a closed output": (None, [], "stopped answering"),
        }
        for case, (failure, answers, reason) in cases.items():
            with (
                self.subTest(case),
                self.assertRaisesRegex(LanguageServerError, reason),
                self.serving(*answers, failure=failure) as server,
            ):
                server.usages(_DEFINITION)


def _framed(*messages: dict) -> bytes:
    """Return the messages as the language server writes them, each behind the headers that frame it."""
    frames = []
    for message in messages:
        body = json.dumps({"jsonrpc": "2.0", **message}).encode()
        frames.append(
            f"Content-Length: {len(body)}\r\nContent-Type: application/vscode-jsonrpc\r\n\r\n".encode() + body
        )
    return b"".join(frames)
