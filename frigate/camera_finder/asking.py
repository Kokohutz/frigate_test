"""Asks a device what it is. None of this needs a password, or tries one."""

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass

from frigate.camera_finder.discovery import About, read

_LONGEST = 64 * 1024

_SOAP = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body>'
    '<{action} xmlns="http://www.onvif.org/ver10/device/wsdl"/>'
    "</s:Body></s:Envelope>"
)

# The start of a login at a Reolink camera, which only asks how to log in
_REOLINK_MAGIC = bytes.fromhex("f0debc0a")
_REOLINK_HELLO = (
    _REOLINK_MAGIC + (1).to_bytes(4, "little") + bytes(8) + bytes.fromhex("12dc1465")
)

# go2rtc doesn't tell its name, but nobody else lists these in this order
_GO2RTC = "options, setup, teardown, describe, play, pause, announce, record"


@dataclass(frozen=True)
class RtspAnswer:
    # what it can do
    methods: str
    # the names of the program and of what the password is for
    words: str


async def ask_rtsp(host: str, port: int, timeout: float) -> RtspAnswer | None:
    """Find out who offers video there, None if nobody does."""

    def is_enough(answer: bytes) -> bool:
        return b"\r\n\r\n" in answer

    address = f"rtsp://{host}:{port}/"
    options = await _ask(
        host,
        port,
        f"OPTIONS {address} RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode(),
        is_enough,
        timeout,
    )

    if not options.startswith(b"RTSP/"):
        return None

    describe = await _ask(
        host,
        port,
        f"DESCRIBE {address} RTSP/1.0\r\nCSeq: 1\r\n"
        "Accept: application/sdp\r\n\r\n".encode(),
        is_enough,
        timeout,
    )
    text = (options + b"\n" + describe).decode(errors="replace")
    methods = re.search(r"^Public:\s*(.*?)\s*$", text, re.IGNORECASE | re.MULTILINE)
    words = [
        *re.findall(r"^Server:\s*(.*?)\s*$", text, re.IGNORECASE | re.MULTILINE),
        *re.findall(r'realm="([^"]*)"', text, re.IGNORECASE),
    ]
    return RtspAnswer(methods[1].lower() if methods else "", "\n".join(words))


def is_go2rtc(answer: RtspAnswer) -> bool:
    """Tell whether it's go2rtc, which only passes on the video of others."""
    return answer.methods == _GO2RTC


async def ask_onvif(host: str, port: int, timeout: float) -> tuple[bool, About | None]:
    """Find out whether a device speaks ONVIF there, and what it tells about itself."""
    # everybody may know the time, as it's needed to log in
    answer = await _ask_soap(host, port, "GetSystemDateAndTime", timeout)

    if "Envelope" not in answer or (
        "onvif.org/ver10" not in answer and "soap-envelope" not in answer
    ):
        return False, None

    # many only tell this to those who are logged in
    answer = await _ask_soap(host, port, "GetScopes", timeout)
    about = read(answer, host) if "ScopeItem" in answer else None
    return True, about


async def ask_reolink(host: str, port: int, timeout: float) -> bool:
    """Find out whether the app of Reolink could connect there."""
    answer = await _ask(
        host, port, _REOLINK_HELLO, lambda answer: len(answer) >= 4, timeout
    )
    return answer.startswith(_REOLINK_MAGIC)


async def ask_tapo(host: str, port: int, timeout: float) -> bool:
    """Find out whether the app of Tapo could get video there."""
    answer = await _ask(
        host,
        port,
        (
            "POST /stream HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Content-Type: multipart/mixed; boundary=--client-stream-boundary--\r\n"
            "Content-Length: 0\r\n\r\n"
        ).encode(),
        lambda answer: b"\r\n\r\n" in answer,
        timeout,
    )
    # it wants a password, which tells enough
    return bool(
        re.match(rb"HTTP/1\.\d 401 ", answer)
        and re.search(
            rb"^WWW-Authenticate: *Digest .*(tp-?link|encrypt_type=)",
            answer,
            re.IGNORECASE | re.MULTILINE,
        )
    )


async def _ask_soap(host: str, port: int, action: str, timeout: float) -> str:
    body = _SOAP.format(action=action).encode()
    head = (
        "POST /onvif/device_service HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Content-Type: application/soap+xml; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    )
    answer = await _ask(
        host,
        port,
        head.encode() + body,
        lambda answer: b"Envelope>" in answer.rstrip()[-20:],
        timeout,
    )
    return answer.decode(errors="replace")


async def _ask(
    host: str,
    port: int,
    question: bytes,
    is_enough: Callable[[bytes], bool],
    timeout: float,
) -> bytes:
    """Send something, and get what comes back until it's enough or the time is up."""
    answer = b""

    try:
        async with asyncio.timeout(timeout):
            reader, writer = await asyncio.open_connection(host, port)

            try:
                writer.write(question)
                await writer.drain()

                while len(answer) < _LONGEST and not is_enough(answer):
                    if not (more := await reader.read(4096)):
                        break

                    answer += more
            finally:
                writer.close()
    except (OSError, TimeoutError):
        pass

    return answer
