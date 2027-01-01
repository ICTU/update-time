"""Ask the type checker's language server about the names in this repository's Python files."""

import json
import subprocess  # nosec
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, cast
from urllib.parse import unquote, urlparse
lazy from collections.abc import Generator

# What the server answers a request with: an object, a list of objects, or null.
type _Answer = dict | list[dict] | None


@contextmanager
def language_server() -> Generator[LanguageServer]:
    """Run the language server over the repository in the working directory, and stop it afterwards."""
    root = Path.cwd()
    command = ("ty", "server")
    try:
        with subprocess.Popen(  # noqa: S603 # nosec
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as server:
            # Both streams are pipes, which `Popen` opens whenever it is asked for them:
            client = _Client(cast("IO[bytes]", server.stdin), cast("IO[bytes]", server.stdout))
            # Python counts the columns of a line in characters, which the protocol calls UTF-32:
            capabilities = {"general": {"positionEncodings": ["utf-32"]}}
            client.request("initialize", {"processId": None, "rootUri": root.as_uri(), "capabilities": capabilities})
            client.notify("initialized", {})
            yield LanguageServer(client, root)
            client.request("shutdown")
            client.notify("exit")
    except OSError as error:
        complaint = f"the language server failed: {error}"
        raise LanguageServerError(complaint) from error


class _Client:
    """A client of the language server, speaking its protocol over the server's standard input and output."""

    def __init__(self, server_input: IO[bytes], server_output: IO[bytes]) -> None:
        """Talk to the server through its input and output."""
        self._input, self._output, self._last_id = server_input, server_output, 0

    def request(self, method: str, params: dict | None = None) -> _Answer:
        """Send the request and return the result the server answers it with."""
        self._last_id += 1
        self._send({"id": self._last_id, "method": method}, params)
        while (message := self._receive()).get("id") != self._last_id or "method" in message:
            if "method" in message and "id" in message:  # The server asks something of its own: answer it empty
                self._send({"id": message["id"], "result": None})
        if "error" in message:
            reason = message["error"].get("message", "no reason given")
            complaint = f"the language server answered {method} with an error: {reason}"
            raise LanguageServerError(complaint)
        return message.get("result")

    def _send(self, message: dict, params: dict | None = None) -> None:
        """Write the message with its params, if the method takes any, framed by the header giving its length."""
        body = json.dumps({"jsonrpc": "2.0", **message, **({} if params is None else {"params": params})}).encode()
        self._input.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        self._input.flush()

    def _receive(self) -> dict:
        """Read the next message the server writes."""
        length = 0
        while header := self._output.readline().strip():
            if header.lower().startswith(b"content-length:"):
                length = int(header.split(b":")[1])
        if not length:
            complaint = "the language server stopped answering"
            raise LanguageServerError(complaint)
        return json.loads(self._output.read(length))

    def notify(self, method: str, params: dict | None = None) -> None:
        """Send the notification, which the server answers with nothing."""
        self._send({"method": method}, params)


class LanguageServer:
    """A running language server, asked about the names at positions in the repository's files."""

    def __init__(self, client: _Client, root: Path) -> None:
        """Ask the server through the client, about the files under the root."""
        self._client, self._root = client, root
        self._opened: set[Path] = set()

    def usages(self, definition: Position) -> list[Position]:
        """Return the usages of the name defined at the position."""
        # To the server, an import is a declaration, as the definition is:
        references = self._positions("textDocument/references", definition, {"context": {"includeDeclaration": True}})
        return [reference for reference in references if reference != definition]

    def _positions(self, method: str, definition: Position, params: dict) -> list[Position]:
        """Return the positions in the repository that the server answers with about the name at the position."""
        found = cast("list[dict] | None", self._ask(method, definition, params))
        # A definition can lie outside the repository, such as in the standard library:
        root = f"{self._root.as_uri()}/"
        return [self._position(location) for location in found or [] if location["uri"].startswith(root)]

    def _ask(self, method: str, position: Position, params: dict) -> _Answer:
        """Return the server's answer about the name at the position."""
        document = {"uri": (self._root / position.path).as_uri()}
        if position.path not in self._opened:
            opened = {**document, "languageId": "python", "version": 1, "text": position.path.read_text()}
            self._client.notify("textDocument/didOpen", {"textDocument": opened})
            self._opened.add(position.path)
        place = {"line": position.line, "character": position.column}
        return self._client.request(method, {"textDocument": document, "position": place, **params})

    def _position(self, location: dict) -> Position:
        """Return the position of a location the server answers with, its file relative to the root."""
        start = location["range"]["start"]
        return Position(path=self._path(location["uri"]), line=start["line"], column=start["character"])

    def _path(self, uri: str) -> Path:
        """Return the path of the file the server names, relative to the root."""
        return Path(unquote(urlparse(uri).path)).relative_to(self._root)

    def overrides(self, method: Position) -> list[Position]:
        """Return the definition of the method at the position, and of each method overriding it.

        Of a class, the server gives the definitions of its subclasses instead.
        """
        return self._positions("textDocument/implementation", method, {})

    def definitions(self, name: Position) -> list[Position]:
        """Return where the repository defines the name at the position, which can mean one of several things."""
        return self._positions("textDocument/definition", name, {})

    def rename(self, definition: Position, new_name: str) -> list[Position]:
        """Return each place to write the new name at, the definition included."""
        answer = cast("dict | None", self._ask("textDocument/rename", definition, {"newName": new_name})) or {}
        return [
            self._position({"uri": uri, **edit}) for uri, edits in answer.get("changes", {}).items() for edit in edits
        ]


@dataclass(frozen=True, order=True, slots=True, kw_only=True)
class Position:
    """A place in a file, as the language server counts it: the line and the column, both from zero.

    Positions sort by file, and within a file from the first to the last.
    """

    path: Path
    line: int
    column: int


class LanguageServerError(Exception):
    """A language server that did not start, answered with an error, or stopped answering."""
