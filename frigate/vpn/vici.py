"""Talks to strongSwan over VICI, its control protocol.

Secrets are only ever sent through this socket: they are never in a file that
strongSwan reads, on a command line, or in a log.  Names and values are sent with
their lengths, so nothing that somebody enters can become another setting.
"""

from __future__ import annotations

import socket
import struct
from pathlib import Path
from typing import Any

Message = dict[str, Any]

# kinds of packets
_REQUEST, _RESPONSE, _UNKNOWN = 0, 1, 2
_REGISTER, _UNREGISTER, _CONFIRM, _UNKNOWN_EVENT, _EVENT = 3, 4, 5, 6, 7

# parts of a message
_SECTION_START, _SECTION_END, _VALUE = 1, 2, 3
_LIST_START, _LIST_ITEM, _LIST_END = 4, 5, 6

_MAX_PACKET = 512 * 1024


class ViciError(RuntimeError):
    pass


def _name(name: str) -> bytes:
    raw = name.encode()
    return struct.pack("!B", len(raw)) + raw


def _value(value: Any) -> bytes:
    raw = value if isinstance(value, bytes) else str(value).encode()
    return struct.pack("!H", len(raw)) + raw


def encode(message: Message) -> bytes:
    out = b""

    for key, value in message.items():
        if isinstance(value, dict):
            out += bytes([_SECTION_START]) + _name(key)
            out += encode(value) + bytes([_SECTION_END])
        elif isinstance(value, (list, tuple)):
            out += bytes([_LIST_START]) + _name(key)
            for item in value:
                out += bytes([_LIST_ITEM]) + _value(item)
            out += bytes([_LIST_END])
        else:
            out += bytes([_VALUE]) + _name(key) + _value(value)

    return out


def decode(raw: bytes) -> Message:
    message: Message = {}
    stack = [message]
    items: list[str] = []
    at = 0

    def take(size: int) -> bytes:
        nonlocal at
        part = raw[at : at + size]
        at += size

        if len(part) != size:
            raise ViciError("Incomplete message")

        return part

    def name() -> str:
        return take(take(1)[0]).decode("utf-8", "replace")

    def value() -> str:
        return take(struct.unpack("!H", take(2))[0]).decode("utf-8", "replace")

    while at < len(raw):
        kind = take(1)[0]

        if kind == _SECTION_START:
            section: Message = {}
            stack[-1][name()] = section
            stack.append(section)
        elif kind == _SECTION_END and len(stack) > 1:
            stack.pop()
        elif kind == _VALUE:
            key = name()
            stack[-1][key] = value()
        elif kind == _LIST_START:
            items = []
            stack[-1][name()] = items
        elif kind == _LIST_ITEM:
            items.append(value())
        elif kind != _LIST_END:
            raise ViciError("Unknown part of a message")

    return message


class Vici:
    """A connection to one strongSwan process."""

    def __init__(self, path: Path, timeout: float = 5.0) -> None:
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._socket.settimeout(timeout)

        try:
            self._socket.connect(str(path))
        except OSError:
            self._socket.close()
            raise

    def __enter__(self) -> Vici:
        return self

    def __exit__(self, *_: object) -> None:
        self._socket.close()

    def _send(self, kind: int, name: str, message: Message | None = None) -> None:
        packet = bytes([kind]) + _name(name) + encode(message or {})
        self._socket.sendall(struct.pack("!I", len(packet)) + packet)

    def _read(self, size: int) -> bytes:
        data = b""

        while len(data) < size:
            part = self._socket.recv(size - len(data))

            if not part:
                raise ViciError("strongSwan closed the connection")

            data += part

        return data

    def _receive(self) -> tuple[int, bytes]:
        [size] = struct.unpack("!I", self._read(4))

        if not 0 < size <= _MAX_PACKET:
            raise ViciError("Impossible size of a packet")

        packet = self._read(size)
        return packet[0], packet[1:]

    def request(self, command: str, message: Message | None = None) -> Message:
        """Run a command, and raise what strongSwan says if it didn't work."""
        self._send(_REQUEST, command, message)
        kind, body = self._receive()

        if kind != _RESPONSE:
            raise ViciError(f"strongSwan doesn't know '{command}'")

        answer = decode(body)

        if answer.get("success", "yes") != "yes":
            raise ViciError(answer.get("errmsg") or f"'{command}' failed")

        return answer

    def stream(self, command: str, event: str) -> list[Message]:
        """Run a command that answers with one event for each result."""
        self._send(_REGISTER, event)

        if self._receive()[0] != _CONFIRM:
            raise ViciError(f"strongSwan doesn't know '{event}'")

        self._send(_REQUEST, command)
        results: list[Message] = []

        while True:
            kind, body = self._receive()

            if kind != _EVENT:
                return results

            results.append(decode(body[1 + body[0] :]))
