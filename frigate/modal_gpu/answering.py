"""Answers requests, which is what all programs at Modal have in common.

Modal checks who asks before a request gets to them. They must not print anything about
what was sent, since that would end up in Modal's logs.
"""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from urllib.parse import parse_qs, urlsplit

PORT = 8000
MAX_BODY = 32 * 1024 * 1024

# the status, and what there is to say
Answer = tuple[int, dict[str, Any]]


class Handler(BaseHTTPRequestHandler):
    """Takes in what was sent, and answers with JSON."""

    # keeps the connection open
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    # how many bytes may be sent to some paths, if that's not MAX_BODY
    limits: dict[str, int] = {}

    def respond(self, path: str, query: dict[str, list[str]], body: bytes) -> Answer:
        """Do what somebody wants who has sent something."""
        raise NotImplementedError

    def do_POST(self) -> None:
        """Take in what was sent, and do something with it."""
        address = urlsplit(self.path)
        size = int(self.headers.get("content-length") or 0)

        if not 0 < size <= self.limits.get(address.path, MAX_BODY):
            self.close_connection = True
            self.answer(413, {})
            return

        body = self.rfile.read(size)
        start = time.monotonic()

        try:
            status, content = self.respond(address.path, parse_qs(address.query), body)
        except Exception as e:
            # only the kind of the problem, the rest could tell about what was sent
            print("A request has failed:", type(e).__name__, flush=True)
            status, content = 422, {"problem": type(e).__name__}

        # in milliseconds
        took = round((time.monotonic() - start) * 1000, 1)
        self.answer(status, content | {"took": took})

    def answer(self, status: int, content: dict[str, Any]) -> None:
        """Answer with JSON."""
        body = json.dumps(content, separators=(",", ":")).encode()
        self.send(status, "application/json", body)

    def send(self, status: int, kind: str, body: bytes) -> None:
        """Answer with anything."""
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Keep quiet about who has asked for what."""


class Server(ThreadingHTTPServer):
    """Answers several requests at once."""

    daemon_threads = True


def serve(handler: type[Handler], port: int = PORT) -> Server:
    """Answer requests in the background.

    Args:
        handler: What answers them
        port: Where to listen
    """
    server = Server(("0.0.0.0", port), handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server
