"""Finds out whether a camera lets others use its speaker over RTSP.

ONVIF has a way to do that: whoever asks for it gets one more sound track, on which it's
the camera that listens.
"""

import asyncio
import re
from urllib.parse import unquote, urlsplit

from frigate.util.rtsp import describe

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
    except (OSError, EOFError, ValueError):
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
    answer = await describe(
        parts.hostname or "",
        parts.port or (322 if is_safe else 554),
        parts._replace(scheme="", netloc="").geturl(),
        unquote(parts.username or ""),
        unquote(parts.password or ""),
        is_safe=is_safe,
        more=f"Require: {_FEATURE}\r\n",
    )
    return answer.text
