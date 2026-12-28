"""Devices that answer like cameras, each on its own address of this computer."""

import http.server
import re
import socketserver
import threading
from collections.abc import Callable
from typing import Any

MATCH = (
    '<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
    "<s:Body><d:ProbeMatches><d:ProbeMatch><d:Scopes>{scopes}</d:Scopes>"
    "<d:XAddrs>{address}</d:XAddrs></d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>"
)
TIME = (
    '<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">'
    "<s:Body><tds:GetSystemDateAndTimeResponse "
    'xmlns:tds="http://www.onvif.org/ver10/device/wsdl"/></s:Body></s:Envelope>'
)


class _Tcp(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class FakeCamera:
    """A device whose doors can be opened one after the other."""

    def __init__(self, host: str) -> None:
        self.host = host
        self.servers: list[socketserver.BaseServer] = []
        # everything that somebody has sent
        self.heard: list[bytes] = []

    def stop(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def _start(self, server: socketserver.BaseServer) -> None:
        self.servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def answer(self, port: int, reply: Callable[[bytes], bytes]) -> None:
        heard = self.heard

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                self.request.settimeout(5)

                try:
                    while question := self.request.recv(4096):
                        heard.append(question)
                        self.request.sendall(reply(question))
                except OSError:
                    pass

        self._start(_Tcp((self.host, port), Handler))

    def offer_rtsp(self, port: int, realm: str, server: str = "") -> None:
        def reply(question: bytes) -> bytes:
            more = f"Server: {server}\r\n" if server else ""

            if question.startswith(b"OPTIONS"):
                return f"RTSP/1.0 200 OK\r\n{more}Public: OPTIONS, DESCRIBE\r\n\r\n".encode()

            return (
                f'RTSP/1.0 401 Unauthorized\r\n{more}WWW-Authenticate: Digest realm="'
                f'{realm}", nonce="1"\r\n\r\n'
            ).encode()

        self.answer(port, reply)

    def offer_go2rtc(self, port: int) -> None:
        self.answer(
            port,
            lambda question: (
                b"RTSP/1.0 200 OK\r\nPublic: OPTIONS, SETUP, TEARDOWN, DESCRIBE, "
                b"PLAY, PAUSE, ANNOUNCE, RECORD\r\n\r\n"
                if question.startswith(b"OPTIONS")
                else b"RTSP/1.0 404 Not Found\r\n\r\n"
            ),
        )

    def offer_reolink(self, port: int) -> None:
        self.answer(port, lambda question: question[:4] + bytes(20))

    def offer_tapo(self, port: int) -> None:
        self.answer(
            port,
            lambda question: (
                b'HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Digest realm="TP-Link '
                b'IP-Camera",qop="auth",nonce="1",encrypt_type="3"\r\n\r\n'
                if question.startswith(b"POST /stream ")
                else b"HTTP/1.1 404 Not Found\r\n\r\n"
            ),
        )

    def offer_onvif(self, port: int, scopes: str = "") -> None:
        heard = self.heard

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                heard.append(body)

                if b"GetSystemDateAndTime" in body:
                    text = TIME
                elif scopes:
                    text = TIME.replace(
                        "GetSystemDateAndTimeResponse", "GetScopesResponse"
                    ).replace("</s:Body>", f"<ScopeItem>{scopes}</ScopeItem></s:Body>")
                else:
                    self.send_error(401)
                    return

                self.send_response(200)
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, *args: Any) -> None:
                pass

        self._start(http.server.ThreadingHTTPServer((self.host, port), Handler))

    def offer_web_page(self, port: int) -> None:
        self.answer(
            port, lambda _: b"HTTP/1.1 404 Not Found\r\nContent-Length: 2\r\n\r\nno"
        )

    def offer_discovery(
        self, scopes: str, address: str, kind: str = "", port: int = 3702
    ) -> None:
        heard = self.heard

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                question, connection = self.request
                heard.append(question)

                if re.search(kind, question.decode()):
                    text = MATCH.format(scopes=scopes, address=address)
                    connection.sendto(text.encode(), self.client_address)

        class Server(socketserver.ThreadingUDPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._start(Server((self.host, port), Handler))
