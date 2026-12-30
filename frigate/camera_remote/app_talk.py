"""Talking through cameras that only let the app of their maker do it.

go2rtc knows how these apps do that. Here, it's found out whether it would be let in, as
all it could tell later is that there's no speaker.
"""

import asyncio
import re
import secrets
from enum import StrEnum
from hashlib import md5, sha256

import requests
from requests.auth import HTTPDigestAuth

from frigate.camera_finder import TAPO_PORT

_LONGEST = 64 * 1024
# how VIGI scrambles a password, as in go2rtc
_VIGI_SHORT = "RDpbLfCPsJZ7fiv"
_VIGI_LONG = (
    "yLwVl0zKqws7LgKPRQ84Mdt708T1qQ3Ha7xv3H7NyU84p21BriUWBU43odz3iP4rBL3cD02KZciXTysVXi"
    "V8ngg6vL48rPJyAUw0HurW20xqxv9aYb4M9wK1Ae0wlro510qXeU07kV57fQMc8L6aLgMLwygtc0F10a0D"
    "g70TOoouyFhdysuRMO51yY5ZlOZZLEal1h0t9YQW0Ko7oBwmCAHoic4HYbUyVeU3sfQ1xtXcPcf1aT303w"
    "AQhv66qzW"
)


class Door(StrEnum):
    """What a camera says to somebody who wants in like its app."""

    OPEN = "open"
    WRONG_PASSWORD = "wrong_password"
    # nobody answers, or it isn't such a camera
    CLOSED = "closed"


async def try_tp_link(
    host: str,
    password: str,
    timeout: float,
    is_vigi: bool = False,
) -> Door:
    """Try to get in the way the apps of TP-Link do.

    Args:
        host: Where the camera is
        password: Of the account in the app of Tapo, or of the camera itself for VIGI
        timeout: How many seconds that may take
        is_vigi: Whether it's one of those cameras
    """
    port = TAPO_PORT

    try:
        async with asyncio.timeout(timeout):
            reader, writer = await asyncio.open_connection(host, port)

            try:
                status, head = await _post(reader, writer, host, port, "")
                asked = re.search(
                    r"^WWW-Authenticate:\s*(Digest .*)$", head, re.I | re.M
                )

                if status != 401 or not asked:
                    return Door.CLOSED

                secret = (
                    _scramble_vigi(password)
                    if is_vigi
                    else _scramble_tapo(password, 'encrypt_type="3"' in asked[1])
                )
                status, _ = await _post(
                    reader, writer, host, port, _log_in(asked[1], secret)
                )
                return Door.OPEN if status == 200 else Door.WRONG_PASSWORD
            finally:
                writer.close()
    except (OSError, TimeoutError, ValueError, EOFError, asyncio.LimitOverrunError):
        return Door.CLOSED


def has_hikvision_speaker(host: str, user: str, password: str, timeout: float) -> bool:
    """Ask a camera of Hikvision, or of those that it builds for others, for a speaker."""
    try:
        answer = requests.get(
            f"http://{host}/ISAPI/System/TwoWayAudio/channels",
            auth=HTTPDigestAuth(user, password),
            timeout=timeout,
            allow_redirects=False,
        )
    except (requests.RequestException, ValueError):
        return False

    # the only kinds of sound that go2rtc can send there
    return answer.status_code == 200 and bool(
        re.search(r"<audioCompressionType>G\.711[ua]law<", answer.text)
    )


async def _post(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    host: str,
    port: int,
    login: str,
) -> tuple[int, str]:
    writer.write(
        (
            "POST /stream HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Content-Type: multipart/mixed; boundary=--client-stream-boundary--\r\n"
            f"Content-Length: 0\r\n{login}\r\n"
        ).encode()
    )
    await writer.drain()
    head = (await reader.readuntil(b"\r\n\r\n")).decode(errors="replace")
    status = re.match(r"HTTP/1\.\d (\d{3})", head)
    length = re.search(r"^Content-Length:\s*(\d+)", head, re.I | re.M)

    if length and status and status[1] != "200":
        await reader.readexactly(min(int(length[1]), _LONGEST))

    return int(status[1]) if status else 0, head


def _log_in(asked: str, secret: str) -> str:
    said = dict(re.findall(r'(\w+)="([^"]*)"', asked))
    realm, nonce = said.get("realm", ""), said.get("nonce", "")
    qop = said.get("qop", "auth")
    count, own = "00000001", secrets.token_hex(16)

    def scramble(text: str) -> str:
        return md5(text.encode()).hexdigest()

    answer = scramble(
        f"{scramble(f'admin:{realm}:{secret}')}:{nonce}:{count}:{own}:{qop}:"
        f"{scramble('POST:/stream')}"
    )
    opaque = f', opaque="{said["opaque"]}", algorithm=MD5' if "opaque" in said else ""
    return (
        f'Authorization: Digest username="admin", realm="{realm}", nonce="{nonce}", '
        f'uri="/stream", qop={qop}, nc={count}, cnonce="{own}", '
        f'response="{answer}"{opaque}\r\n'
    )


def _scramble_tapo(password: str, is_new: bool) -> str:
    return (sha256 if is_new else md5)(password.encode()).hexdigest().upper()


def _scramble_vigi(password: str) -> str:
    code = []

    for i in range(max(len(password), len(_VIGI_SHORT))):
        ours = ord(password[i]) if i < len(password) else 187
        theirs = ord(_VIGI_SHORT[i]) if i < len(_VIGI_SHORT) else 187
        code.append(_VIGI_LONG[(ours ^ theirs) % len(_VIGI_LONG)])

    return "".join(code)
