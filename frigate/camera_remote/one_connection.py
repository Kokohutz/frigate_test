"""Lets go2rtc fetch a camera's video once for everybody, instead of recording and
watching each having a connection of their own. Cheap cameras only allow a few."""

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, unquote

from frigate.camera_remote import NO_TALK, as_list, dig
from frigate.util.live_streams import RESTREAM

# what go2rtc reads like ffmpeg does
_SCHEMES = ("rtsp://", "rtsps://", "rtmp://")
# go2rtc always asks for video over TCP
_OWN_WAY = "preset-rtsp-udp"
_LOGIN = re.compile(r"^(?P<scheme>\w+://)(?P<user>[^:@/]*):(?P<password>.*)@(?=[^@]*$)")
_PRESET = "preset-rtsp-restream"
_ADDRESS = "rtsp://127.0.0.1:8554/"


def share(
    saved: Mapping[str, Any], camera: str
) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    """Get what has to change for a camera to have only one connection for each video.

    Args:
        saved: The settings as they are in the file
        camera: The camera's name

    Returns:
        The new settings of its inputs by their number, and the streams in go2rtc that
        these need. Both are empty if there's nothing to share
    """
    settings = dig(saved, "cameras", camera, "ffmpeg")
    streams = {name: as_list(v) for name, v in dig(saved, "go2rtc", "streams").items()}
    found = settings.get("inputs")
    inputs = (
        [i for i in found if isinstance(i, Mapping)] if isinstance(found, list) else []
    )
    changes: dict[str, dict[str, Any]] = {}
    needed: dict[str, list[str]] = {}

    for number, one in enumerate(inputs):
        path = str(one.get("path") or "")
        way = one.get("input_args") or settings.get("input_args")

        if not path.startswith(_SCHEMES) or RESTREAM.match(path) or way == _OWN_WAY:
            continue

        source = _escape(path)
        name = next((n for n, s in streams.items() if _is_same(s, source)), None)

        if name is None:
            name = _free_name(camera, one.get("roles") or [], len(inputs), streams)
            # watching alone doesn't keep others from using the speaker
            is_rtsp = source.startswith("rtsp")
            streams[name] = [f"{source}#{NO_TALK}" if is_rtsp else source]

        needed[name] = streams[name]
        changes[str(number)] = {"path": f"{_ADDRESS}{name}", "input_args": _PRESET}

    return changes, needed


def _is_same(sources: list[str], source: str) -> bool:
    """Whether a stream in go2rtc is this video, just as the camera sends it."""
    first, _, options = sources[0].partition("#") if sources else ("", "", "")
    return options in ("", NO_TALK) and _escape(first) == source


def _free_name(
    camera: str, roles: list[str], count: int, streams: Mapping[str, Any]
) -> str:
    is_main = count == 1 or "record" in roles
    wish = camera if is_main else f"{camera}_sub"
    name, number = wish, 2

    while name in streams:
        name, number = f"{wish}_{number}", number + 1

    return name


def _escape(address: str) -> str:
    """Write a login the way go2rtc needs it, where ffmpeg takes any characters."""

    def fix(login: re.Match[str]) -> str:
        # variables of the settings stay as they are
        user, password = (
            quote(unquote(login[part]), safe="{}") for part in ("user", "password")
        )
        return f"{login['scheme']}{user}:{password}@"

    return _LOGIN.sub(fix, address)
