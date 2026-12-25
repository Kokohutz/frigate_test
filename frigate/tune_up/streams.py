"""Finds the smaller stream that a camera offers besides the one that it's set up with.

Nearly every camera sends its picture in two sizes at once: a large one to record, and
a small one for overviews on a phone. The small one is all that detection needs, and it
takes a fraction of the time to decode. Which address it has depends on the brand, but
it hardly differs from that of the large one.
"""

import json
import logging
import re
import subprocess as sp
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from frigate.config import CameraConfig, FfmpegConfig, FrigateConfig
from frigate.util.env import substitute_frigate_vars
from frigate.util.services import ffprobe_stream

logger = logging.getLogger(__name__)

# addresses to try at most, and seconds that all of them may take
MAX_ATTEMPTS = 4
MAX_TIME = 20.0

# a smaller stream has to have less than this share of the pixels to be worth it
MAX_SHARE = 0.6
# objects are too small to be recognized in less
MIN_WIDTH = 320
# this is enough for detection, more only takes longer
GOOD_WIDTH = 640

SCHEMES = ("rtsp", "rtsps", "rtmp", "http", "https")
CODECS = ("h264", "hevc")

# what the end of an address looks like with the large stream, and with smaller ones
PATTERNS: list[tuple[str, list[str]]] = [
    # Dahua, Amcrest, Lorex, EmpireTech
    (r"(\bsubtype=)0\b", [r"\g<1>1", r"\g<1>2"]),
    # Hikvision, Annke, HiLook: the camera's number, and the one of the stream
    (r"(/Streaming/Channels/\d+0)1\b", [r"\g<1>2", r"\g<1>3"]),
    (r"(/Streaming/Channels/)1$", [r"\g<1>2"]),
    # Reolink's RTMP and HTTP streams, whose number has to match the name
    (r"(channel\d+)_main(\.bcs.*[?&]stream=)0\b", [r"\1_sub\g<2>1"]),
    # Reolink, Foscam, and older ones by Hikvision
    (r"(_|/|\b)main(\b|_|$)", [r"\1sub\2"]),
    (r"(video|_|/)Main\b", [r"\1Sub"]),
    # TP-Link
    (r"(/stream)1$", [r"\g<1>2"]),
    # Uniview
    (r"(/unicast/c\d+/s)0(/live)", [r"\g<1>1\2", r"\g<1>2\2"]),
    (r"(/media/video)1$", [r"\g<1>2"]),
    # Vivotek
    (r"(/live\d*s)1(\.sdp)", [r"\g<1>2\2"]),
    (r"(/live)(\.sdp)", [r"\g<1>2\2"]),
    # recorders and cameras without a name
    (r"(\bstream=)0\b", [r"\g<1>1"]),
    (r"(/onvif)1$", [r"\g<1>2"]),
    (r"(/ch\d+[/_])0(\.h264)?$", [r"\g<1>1\2"]),
    (r"(/av\d+_)0$", [r"\g<1>1"]),
    (r"(/1)1$", [r"\g<1>2"]),
    (r"(/live/ch)0$", [r"\g<1>1"]),
    (r"(/video)1$", [r"\g<1>2"]),
]


@dataclass(frozen=True)
class Stream:
    """A stream that a camera offers."""

    path: str
    # which one of the addresses that there could be it has
    attempt: int
    width: int
    height: int
    fps: float
    codec: str


def smaller_streams(path: str) -> list[str]:
    """Get the addresses at which there may be a smaller version of a stream.

    Args:
        path: The address of the stream that is known

    Returns:
        Addresses to try, the most likely one first
    """
    parts = urlsplit(path)

    if parts.scheme not in SCHEMES or not parts.hostname:
        return []

    # the name and the password are none of the patterns' business
    address = urlunsplit(("", "", parts.path, parts.query, parts.fragment))

    if parts.path.endswith("/axis-media/media.amp"):
        return [_with_axis_size(path, size) for size in ("640x360", "640x480")]

    for pattern, replacements in PATTERNS:
        # "main" is a word that needs a closer look, it's part of others too
        flags = 0 if "ain" in pattern else re.IGNORECASE

        if re.search(pattern, address, flags):
            found = (
                re.sub(pattern, replacement, address, count=1, flags=flags)
                for replacement in replacements
            )
            return [
                f"{parts.scheme}://{parts.netloc}{other}"
                for other in found
                if other != address
            ]

    return []


def _with_axis_size(path: str, size: str) -> str:
    """Ask a camera by Axis for a size, it sends whatever one asks for."""
    base, _, query = path.partition("?")
    options = [
        option for option in query.split("&") if option and "resolution=" not in option
    ]
    return f"{base}?{'&'.join([*options, f'resolution={size}'])}"


def stream_source(streams: dict[str, Any], path: str) -> str:
    """Get the camera's own address for one that go2rtc passes on.

    Args:
        streams: The sources of go2rtc's streams by name
        path: The address that Frigate has
    """
    parts = urlsplit(path)

    if parts.hostname not in ("127.0.0.1", "localhost") or parts.port != 8554:
        return path

    addresses = _addresses(streams.get(parts.path.strip("/")))
    return addresses[0] if addresses else path


def stream_name(streams: dict[str, Any], address: str) -> str | None:
    """Get what go2rtc calls the stream that it gets from an address, if there is one."""
    return next(
        (name for name, sources in streams.items() if address in _addresses(sources)),
        None,
    )


def _addresses(sources: str | list[str] | None) -> list[str]:
    """Get the cameras' addresses among the sources of one of go2rtc's streams."""
    sources = [sources] if isinstance(sources, str) else sources or []
    # it can have ffmpeg read a stream, with some options at the end
    addresses = [
        str(source).removeprefix("ffmpeg:").partition("#")[0] for source in sources
    ]
    return [address for address in addresses if urlsplit(address).scheme in SCHEMES]


def probe(ffmpeg: FfmpegConfig, path: str) -> Stream | None:
    """Look what there is at an address, None if it's nothing that can be used."""
    result: sp.CompletedProcess[bytes] = ffprobe_stream(ffmpeg, path, detailed=True)

    if result.returncode != 0:
        return None

    try:
        streams = json.loads(result.stdout)["streams"]
        video = next(s for s in streams if s.get("codec_type") == "video")
        frames, _, seconds = video["avg_frame_rate"].partition("/")
        return Stream(
            path=path,
            attempt=0,
            width=int(video["width"]),
            height=int(video["height"]),
            fps=round(float(frames) / float(seconds or 1), 1) if float(frames) else 0.0,
            codec=str(video["codec_name"]),
        )
    except (ValueError, KeyError, StopIteration, ZeroDivisionError):
        return None


def find_smaller_stream(
    config: FrigateConfig,
    camera: CameraConfig,
    look: Callable[[FfmpegConfig, str], Stream | None] = probe,
) -> tuple[Stream | None, Stream | None]:
    """Look for a stream of a camera that takes less time to decode.

    Args:
        config: Frigate's configuration
        camera: The camera
        look: Finds out what there is at an address

    Returns:
        The stream that detection uses now, and the smaller one. Each of them is None
        if it can't be found
    """
    path = next(i.path for i in camera.ffmpeg.inputs if "detect" in i.roles)
    current = look(camera.ffmpeg, path)

    if current is None:
        return None, None

    best: Stream | None = None

    for stream in _look_around(camera.ffmpeg, _candidates(config, path), look):
        if (
            stream.codec not in CODECS
            or stream.width < MIN_WIDTH
            # some send the same stream whatever one asks for
            or _pixels(stream) > MAX_SHARE * _pixels(current)
        ):
            continue

        if best is None or stream.width > best.width:
            best = stream

        if best.width >= GOOD_WIDTH:
            break

    return current, best


def _candidates(config: FrigateConfig, path: str) -> list[str]:
    """Get the addresses at which there may be a smaller version of a stream."""
    source = stream_source(config.go2rtc.model_dump().get("streams") or {}, path)
    addresses = smaller_streams(source)

    if source == path:
        return addresses

    # names of secrets in there are left for go2rtc to replace
    try:
        return [substitute_frigate_vars(address) for address in addresses]
    except ValueError:
        return []


def _look_around(
    ffmpeg: FfmpegConfig,
    addresses: list[str],
    look: Callable[[FfmpegConfig, str], Stream | None],
) -> Iterator[Stream]:
    """Try one address after the other, since cameras only serve so many at once."""
    started = time.monotonic()

    for attempt, candidate in enumerate(addresses[:MAX_ATTEMPTS]):
        if time.monotonic() - started > MAX_TIME:
            return

        stream = look(ffmpeg, candidate)

        if stream is not None:
            yield replace(stream, attempt=attempt)


def _pixels(stream: Stream) -> int:
    return stream.width * stream.height
