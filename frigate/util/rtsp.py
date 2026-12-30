"""Asks a camera about one of its streams, without fetching any video."""

import asyncio
import re
import ssl
from base64 import b64encode
from hashlib import md5, sha256
from typing import NamedTuple

_LONGEST = 64 * 1024
UNAUTHORIZED = 401


class Description(NamedTuple):
    # what the camera answers, 200 is good
    code: int
    # the tracks, if it's good
    text: str


async def describe(
    host: str,
    port: int,
    path: str,
    user: str = "",
    password: str = "",
    is_safe: bool = False,
    more: str = "",
) -> Description:
    """Ask for the description of a stream.

    Args:
        host: Name or IP address of the camera
        port: Where it speaks RTSP
        path: The rest of the address, which starts with a slash
        user: The login, which is only sent if the camera asks for it
        password: The login
        is_safe: Whether it speaks TLS
        more: Lines to send along

    Raises:
        OSError, EOFError, ValueError: It doesn't answer, or not in a way that makes sense
    """
    reader, writer = await _connect(host, port, is_safe)
    address = _address(host, port, path, is_safe)
    login = ""

    try:
        for attempt in (1, 2):
            writer.write(
                f"DESCRIBE {address} RTSP/1.0\r\nCSeq: {attempt}\r\n"
                f"Accept: application/sdp\r\n{more}{login}\r\n".encode()
            )
            await writer.drain()

            try:
                head = (await reader.readuntil(b"\r\n\r\n")).decode(errors="replace")
            except asyncio.LimitOverrunError as error:
                raise ValueError("That's too long") from error

            status = re.match(r"RTSP/1\.\d (\d{3})", head)

            if status is None:
                raise ValueError("That's not RTSP")

            code = int(status[1])
            length = re.search(r"^Content-Length:\s*(\d+)", head, re.I | re.M)
            body = (
                await reader.readexactly(min(int(length[1]), _LONGEST))
                if length
                else b""
            )

            if code != UNAUTHORIZED or not user:
                break

            login = _log_in(head, address, user, password)
    finally:
        writer.close()

    return Description(code, body.decode(errors="replace") if code == 200 else "")


async def is_rtsp(host: str, port: int, is_safe: bool = False) -> bool:
    """Whether somebody speaks RTSP there.

    Raises:
        OSError: Nobody is there
    """
    reader, writer = await _connect(host, port, is_safe)

    try:
        address = _address(host, port, "/", is_safe)
        writer.write(f"OPTIONS {address} RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
        await writer.drain()
        return (await reader.readexactly(5)) == b"RTSP/"
    except EOFError:
        return False
    finally:
        writer.close()


async def _connect(
    host: str, port: int, is_safe: bool
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    context = None

    if is_safe:
        # cameras sign their certificates themselves, go2rtc doesn't check them either
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE

    return await asyncio.open_connection(host, port, ssl=context, limit=_LONGEST)


def _address(host: str, port: int, path: str, is_safe: bool) -> str:
    name = f"[{host}]" if ":" in host else host
    return f"rtsp{'s' if is_safe else ''}://{name}:{port}{path}"


def _log_in(head: str, address: str, user: str, password: str) -> str:
    """Get the line with the login, the way the camera wants it."""
    digest = re.search(r"^WWW-Authenticate:\s*Digest\s+(.*)$", head, re.I | re.M)

    if digest is None:
        code = b64encode(f"{user}:{password}".encode()).decode()
        return f"Authorization: Basic {code}\r\n"

    said = dict(re.findall(r'(\w+)="([^"]*)"', digest[1]))
    is_long = bool(re.search(r"algorithm=\"?SHA-256", digest[1], re.I))

    def scramble(text: str) -> str:
        return (sha256 if is_long else md5)(text.encode()).hexdigest()

    realm, nonce = said.get("realm", ""), said.get("nonce", "")
    answer = scramble(
        f"{scramble(f'{user}:{realm}:{password}')}:{nonce}:"
        f"{scramble(f'DESCRIBE:{address}')}"
    )
    algorithm = ", algorithm=SHA-256" if is_long else ""
    return (
        f'Authorization: Digest username="{user}", realm="{realm}", nonce="{nonce}", '
        f'uri="{address}", response="{answer}"{algorithm}\r\n'
    )
