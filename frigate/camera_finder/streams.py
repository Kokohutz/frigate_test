"""Finds the streams of a camera in every way there is, and which of them suit best.

First the camera itself is asked, over ONVIF. Then come the addresses that its make uses,
and if that isn't enough those of all others. Asking for a stream over RTSP takes a moment
and no video, so only the ones that exist are opened to measure them.
"""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from enum import StrEnum
from math import log2
from typing import Any, NamedTuple
from urllib.parse import quote_plus

from frigate.camera_finder import ONVIF_PORTS, RTSP_PORTS, get_to_know
from frigate.camera_finder.addresses import OF_MAKE, REOLINK_HTTP, guess
from frigate.camera_finder.makes import recognize
from frigate.config.camera.ffmpeg import FfmpegConfig
from frigate.util.network_scan import knock
from frigate.util.rtsp import UNAUTHORIZED, describe, is_rtsp
from frigate.util.services import ffprobe_stream

# seconds until a door counts as closed, and an answer as missing
KNOCK_TIME = 2.0
PATIENCE = 5.0

# some have their video there, but they're no sign of a camera on their own
MORE_PORTS = (322, 5554, 7447, 10554)
SAFE_PORTS = (322,)
HTTP_PORT = 80

# Hikvision locks its door for half an hour after some wrong passwords
MOST_REFUSED = 2

# opening them takes a second or two each
MOST_MEASURED = 8

# with that many there's one to record and one to look for things
ENOUGH = 2


class Trouble(StrEnum):
    # nobody is there
    UNREACHABLE = "unreachable"
    # the camera wants a login
    LOGIN_NEEDED = "login_needed"
    # the camera wants another login
    REFUSED = "refused"
    # it's there, but without video that others may have
    NO_VIDEO = "no_video"


@dataclass
class Wish:
    """What somebody knows about a camera."""

    host: str
    # if it's written in the address
    port: int | None = None
    user: str = ""
    password: str = ""
    # the make, one of OF_MAKE
    make: str | None = None
    # the whole address of a stream, then nothing else is tried
    url: str | None = None


@dataclass
class Stream:
    url: str
    width: int
    height: int
    fps: float | None
    video: str | None
    audio: str | None

    @property
    def size(self) -> int:
        return self.width * self.height


# Asks a camera about itself at a port
AskOnvif = Callable[[int], Awaitable[dict[str, Any]]]


async def find_streams(
    ffmpeg: FfmpegConfig, wish: Wish, ask_onvif: AskOnvif
) -> AsyncIterator[dict[str, Any]]:
    """Look for the streams of a camera, and tell what's going on.

    Args:
        ffmpeg: What opens the streams
        wish: What's known
        ask_onvif: Gets what the camera tells about itself, as the wizard shows it

    Yields:
        ``{"step": …}`` for what is tried now, ``{"camera": …}`` for what it tells about
        itself, ``{"stream": …}`` for each one that works, and ``{"done": …}`` last, with
        the addresses to record from and to detect with, or the trouble
    """
    search = _Search(ffmpeg, wish)

    if wish.url:
        yield {"step": "measure"}

        if stream := await search.measure(wish.url):
            yield {"stream": asdict(stream)}

        yield {"done": search.result()}
        return

    yield {"step": "knock"}
    onvif_port = await search.knock()
    told: list[str] = []

    if search.is_there:
        yield {"step": "onvif"}
        camera = await ask_onvif(onvif_port or wish.port or ONVIF_PORTS[0])

        if camera.get("success"):
            told = [
                candidate["uri"]
                for candidate in camera.get("rtsp_candidates") or []
                if candidate["source"] == "GetStreamUri"
            ]
            # its own word counts more than a guess
            name = f"{camera.get('manufacturer')} {camera.get('model')}"
            search.make = recognize([name], []) or search.make
            yield {"camera": camera}

    yield {"make": search.make}

    for step, addresses in (
        ("measure", search.told_addresses(told)),
        ("make", search.addresses_of(OF_MAKE.get(search.make or "", ()))),
        ("guess", search.addresses_of(guess(search.make))),
    ):
        # those of its make are quick to ask for, and it may not have told all
        if step == "guess" and len(search.streams) >= ENOUGH:
            break

        if step == "make" and search.make is None:
            continue

        yield {"step": step}

        async for url in search.try_out(addresses):
            if stream := await search.measure(url):
                yield {"stream": asdict(stream)}

    yield {"done": search.result()}


class _Address(NamedTuple):
    # what to open, with the login as ffmpeg takes it
    url: str
    # where to ask for it over RTSP, None if that's no use
    door: tuple[str, int, str, bool] | None


class _Search:
    def __init__(self, ffmpeg: FfmpegConfig, wish: Wish) -> None:
        self.ffmpeg = ffmpeg
        self.wish = wish
        self.make = wish.make if wish.make in OF_MAKE else None
        self.streams: list[Stream] = []
        self.is_there = False
        self.has_web = False
        self.doors: list[int] = []
        # whether RTSP is spoken behind them
        self.is_open: dict[tuple[str, int], bool] = {}
        self.refused = 0
        self.wants_login = False
        self.has_let_in = False
        self.asked: set[str] = set()
        self.measured = 0
        self.descriptions: set[str] = set()

    @property
    def is_locked(self) -> bool:
        """Whether more tries would only annoy the camera."""
        if self.has_let_in:
            return False

        return self.wants_login or self.refused >= MOST_REFUSED

    async def knock(self) -> int | None:
        """Find out which doors are open and what make it is, and get its ONVIF port."""
        host, port = self.wish.host, self.wish.port
        ports = dict.fromkeys([*([port] if port else []), *RTSP_PORTS, *MORE_PORTS])
        opened, camera = await asyncio.gather(
            knock([(host, port) for port in (*ports, HTTP_PORT)], KNOCK_TIME),
            get_to_know(host, KNOCK_TIME),
        )
        numbers = {port for _, port in opened}
        self.doors = [port for port in ports if port in numbers]
        self.has_web = HTTP_PORT in numbers
        self.is_there = bool(numbers) or camera is not None

        if camera is None:
            return None

        self.make = self.make or camera.make
        return camera.onvif_port

    def told_addresses(self, told: Iterable[str]) -> Iterator[_Address]:
        """Get the addresses that the camera has told."""
        for url in told:
            parts = re.match(r"(rtsps?)://(?:.*@)?([^/@:]+)(?::(\d+))?(/.*)?$", url)

            if parts is None:
                yield _Address(url, None)
                continue

            scheme, host, port, path = parts.groups()
            is_safe = scheme == "rtsps"
            yield self._address(
                host, int(port or (322 if is_safe else 554)), path or "/", is_safe
            )

            # it may know itself by another address, as if it's behind a router
            if host != self.wish.host:
                yield self._address(
                    self.wish.host, int(port or 554), path or "/", is_safe
                )

    def addresses_of(self, paths: Iterable[str]) -> Iterator[_Address]:
        """Get the addresses that the camera might have."""
        user, password = self.wish.user, self.wish.password

        if self.make == "reolink" and self.has_web and password:
            login = f"&user={quote_plus(user)}&password={quote_plus(password)}"

            for path in REOLINK_HTTP:
                yield _Address(f"http://{self.wish.host}{path}{login}", None)

        paths = list(paths)

        for port in self.doors:
            for path in paths:
                yield self._address(self.wish.host, port, path, port in SAFE_PORTS)

    def _address(self, host: str, port: int, path: str, is_safe: bool) -> _Address:
        user, password = self.wish.user, self.wish.password
        login = f"{user}:{password}@" if user else ""
        scheme = "rtsps" if is_safe else "rtsp"
        return _Address(
            f"{scheme}://{login}{host}:{port}{path}", (host, port, path, is_safe)
        )

    async def try_out(self, addresses: Iterable[_Address]) -> AsyncIterator[str]:
        """Get the ones that exist, out of some that might."""
        for url, door in addresses:
            if self.is_locked:
                return

            if url in self.asked:
                continue

            self.asked.add(url)

            if door is None:
                yield url
                continue

            host, port, path, is_safe = door

            if not await self.is_door(host, port, is_safe):
                continue

            try:
                async with asyncio.timeout(PATIENCE):
                    answer = await describe(
                        host, port, path, self.wish.user, self.wish.password, is_safe
                    )
            except (EOFError, ValueError):
                # some hang up instead of saying that they don't have it
                continue
            except OSError:
                self.is_open[host, port] = False
                continue

            if answer.code == UNAUTHORIZED:
                self.wants_login = not self.wish.user
                self.refused += 1
                continue

            self.has_let_in = True

            if answer.code != 200 or "m=video" not in answer.text:
                continue

            essence = _essence(answer.text)

            # many give the same video whatever they're asked for
            if essence and essence in self.descriptions:
                continue

            self.descriptions.add(essence)
            yield url

    async def is_door(self, host: str, port: int, is_safe: bool) -> bool:
        """Whether there's any use in asking there."""
        if (host, port) not in self.is_open:
            try:
                async with asyncio.timeout(PATIENCE):
                    self.is_open[host, port] = await is_rtsp(host, port, is_safe)
            except OSError:
                self.is_open[host, port] = False

        return self.is_open[host, port]

    async def measure(self, url: str) -> Stream | None:
        """Open a stream, and get it if it's one that isn't known yet."""
        if self.measured >= MOST_MEASURED:
            return None

        self.measured += 1

        try:
            answer = await asyncio.to_thread(ffprobe_stream, self.ffmpeg, url, True)
            tracks = json.loads(answer.stdout or b"{}").get("streams", [])
        except ValueError:
            return None

        if answer.returncode != 0:
            words = answer.stderr or b""

            if b"401" in words:
                self.is_there = True
                self.refused += 1

            return None

        video = next((t for t in tracks if t.get("codec_type") == "video"), None)

        if video is None or not video.get("width"):
            return None

        self.is_there = self.has_let_in = True
        audio = next((t for t in tracks if t.get("codec_type") == "audio"), None)
        stream = Stream(
            url,
            int(video["width"]),
            int(video["height"]),
            _read_fps(video.get("avg_frame_rate")),
            video.get("codec_name"),
            audio.get("codec_name") if audio else None,
        )

        if any(_is_same(stream, other) for other in self.streams):
            return None

        self.streams.append(stream)
        return stream

    def result(self) -> dict[str, Any]:
        """Get what suits best, or why there's nothing."""
        if not self.streams:
            return {"trouble": self._trouble()}

        record, detect = choose(self.streams)
        return {"record": record.url, "detect": detect.url, "trouble": None}

    def _trouble(self) -> Trouble:
        if self.wants_login:
            return Trouble.LOGIN_NEEDED

        if self.refused and not self.has_let_in:
            return Trouble.REFUSED

        return Trouble.NO_VIDEO if self.is_there else Trouble.UNREACHABLE


def choose(streams: list[Stream]) -> tuple[Stream, Stream]:
    """Get the streams to record from and to detect with, which can be the same.

    The sharpest one is for recordings. Looking for things only takes a small picture, and
    each pixel more costs time, on the server as well as on the devices of viewers.
    """
    record = max(streams, key=lambda stream: stream.size)

    def suits(stream: Stream) -> bool:
        # below that, people are too small to be seen
        return max(stream.width, stream.height) >= 640

    def distance(stream: Stream) -> tuple[float, bool]:
        # how far it's from 720p, and all else being equal the one that costs less
        return abs(log2(stream.size / (1280 * 720))), stream.video != "h264"

    smaller = [stream for stream in streams if stream != record and suits(stream)]
    return record, min(smaller, key=distance, default=record)


def _is_same(one: Stream, other: Stream) -> bool:
    return (one.width, one.height, one.video, one.fps) == (
        other.width,
        other.height,
        other.video,
        other.fps,
    )


def _essence(description: str) -> str:
    """Get what tells one stream from the others, empty if nothing does."""
    found = re.findall(r"sprop-[\w-]+=[^;\s]+", description)
    return " ".join(sorted(found))


def _read_fps(rate: str | None) -> float | None:
    try:
        over, _, under = (rate or "").partition("/")
        return round(float(over) / float(under or 1), 2)
    except (ValueError, ZeroDivisionError):
        return None
