"""Finds out whether a camera lets others use its speaker over RTSP.

ONVIF has a way to do that: whoever asks for it gets one more sound track, on which it's
the camera that listens.
"""

import asyncio
import re
import ssl
from base64 import b64encode
from hashlib import md5, sha256
from urllib.parse import unquote, urlsplit

_LONGEST = 64 * 1024
_FEATURE = "www.onvif.org/ver20/backchannel"


async def offers_talk(url: str, timeout: float) -> bool:
    """Ask whether a camera has a speaker that others may use.

    Args:
        url: The address of its video, with the login
        timeout: How many seconds that may take

    Returns:
        False also if it doesn't answer
    """
    try:
        async with asyncio.timeout(timeout):
            return has_talk_track(await _describe(url))
    except (OSError, TimeoutError, ValueError, asyncio.IncompleteReadError):
        return False


def has_talk_track(description: str) -> bool:
    """Whether one of the tracks is for sound that goes to the camera."""
    tracks = re.split(r"^m=", description, flags=re.MULTILINE)[1:]
    return any(
        track.startswith("audio") and re.search(r"^a=sendonly\s*$", track, re.MULTILINE)
        for track in tracks
    )


async def _describe(url: str) -> str:
    parts = urlsplit(url)
    is_safe = parts.scheme == "rtsps"
    port = parts.port or (322 if is_safe else 554)
    context = None

    if is_safe:
        # cameras sign their certificates themselves, go2rtc doesn't check them either
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE

    reader, writer = await asyncio.open_connection(
        parts.hostname, port, ssl=context, limit=_LONGEST
    )
    # without the login
    address = parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()
    login = ""

    try:
        for attempt in (1, 2):
            writer.write(
                f"DESCRIBE {address} RTSP/1.0\r\nCSeq: {attempt}\r\n"
                f"Accept: application/sdp\r\nRequire: {_FEATURE}\r\n{login}\r\n".encode()
            )
            await writer.drain()
            head = (await reader.readuntil(b"\r\n\r\n")).decode(errors="replace")
            length = re.search(r"^Content-Length:\s*(\d+)", head, re.I | re.M)
            body = (
                await reader.readexactly(min(int(length[1]), _LONGEST))
                if length
                else b""
            )

            if not re.match(r"RTSP/1\.\d 401", head):
                break

            login = _log_in(
                head,
                address,
                unquote(parts.username or ""),
                unquote(parts.password or ""),
            )
    finally:
        writer.close()

    return body.decode(errors="replace") if " 200 " in head.split("\r\n")[0] else ""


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
