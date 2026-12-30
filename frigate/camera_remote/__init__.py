"""Finds out what a camera can do besides sending video, and how to use that."""

import asyncio
import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, NamedTuple
from urllib.parse import parse_qs, quote, unquote, urlsplit

from frigate.camera_finder import ONVIF_PORTS, TAPO_PORT
from frigate.camera_finder.asking import ask_onvif, ask_tapo
from frigate.camera_finder.makes import recognize
from frigate.camera_remote.app_talk import (
    Door,
    has_hikvision_speaker,
    try_tp_link,
)
from frigate.camera_remote.onvif_abilities import (
    Abilities,
    WrongLogin,
    get_abilities,
)
from frigate.camera_remote.rtsp_talk import offers_talk
from frigate.util.env import UnknownVariableError, substitute_frigate_vars

logger = logging.getLogger(__name__)

# seconds, for somebody in the same network
KNOCK_TIME = 2.0
# the way to a camera behind a VPN can be long
APP_KNOCK_TIME = 5.0
ANSWER_TIME = 12.0

RESTREAM = re.compile(r"^rtsp://(127\.0\.0\.1|localhost):8554/(?P<name>[^?#]+)")
# go2rtc only talks to a camera through its own reader, not through ffmpeg
NO_TALK = "backchannel=0"
RTSP = ("rtsp", "rtsps")
# what go2rtc calls the ways of the makers' own apps
APPS = ("tapo", "vigi", "isapi")
# cameras of Dahua only tell about their speaker if the address has this
DAHUA_TALK = "&unicast=true&proto=Onvif"


class TalkWay(StrEnum):
    """How sound gets to the speaker of a camera."""

    RTSP = "rtsp"
    # these only let their own app talk, for which go2rtc needs the app's password
    TAPO = "tapo"
    # these let everybody talk who knows the camera's own login
    VIGI = "vigi"
    HIKVISION = "hikvision"


class TalkTrouble(StrEnum):
    """Why nobody can talk through a camera that has a speaker."""

    # it only lets its app do it, unless that's turned on there
    CLOSED = "closed"
    # it doesn't take the password that is in the settings
    REFUSED = "refused"


class State(StrEnum):
    FOUND = "found"
    # it wants another name or password
    LOGIN = "login"
    # it's there, but doesn't tell what it can do
    SILENT = "silent"
    # the settings of the camera don't tell where it is
    NO_ADDRESS = "no_address"


class Login(NamedTuple):
    user: str
    password: str


class Address(NamedTuple):
    """Where a camera is and how to log in, the way it's written in the settings."""

    host: str
    login: Login | None
    # only if it's known
    port: int | None = None

    def resolved(self) -> "Address":
        """Fill in what's kept outside of the settings."""
        return Address(
            _resolve(self.host),
            self.login and Login(*(_resolve(part) for part in self.login)),
            self.port,
        )


@dataclass(frozen=True)
class Found:
    """What a camera has told about itself."""

    state: State
    port: int | None = None
    abilities: Abilities | None = None
    talk: TalkWay | None = None
    # what its RTSP address needs at the end for that
    talk_ending: str = ""
    talk_trouble: TalkTrouble | None = None

    @property
    def make(self) -> str | None:
        about = self.abilities
        return recognize([about.make, about.model], []) if about else None


def get_sources(saved: Mapping[str, Any], camera: str) -> list[str]:
    """Get the addresses of a camera's video.

    Args:
        saved: The settings as they are in the file
        camera: The camera's name

    Returns:
        Those of the camera itself, even if the video comes through go2rtc
    """
    settings = dig(saved, "cameras", camera)
    inputs = dig(settings, "ffmpeg").get("inputs")
    paths = [
        str(one["path"])
        for one in (inputs if isinstance(inputs, list) else [])
        if isinstance(one, Mapping) and one.get("path")
    ]
    streams = dig(saved, "go2rtc", "streams")
    sources: list[str] = []

    for path in paths:
        restream = RESTREAM.match(path)
        sources += as_list(streams.get(restream["name"])) if restream else [path]

    for name in get_live_streams(saved, camera):
        sources += as_list(streams.get(name))

    return list(dict.fromkeys(sources))


def get_live_streams(saved: Mapping[str, Any], camera: str) -> list[str]:
    """Get the names of the streams in go2rtc that the live view shows."""
    names = dig(saved, "cameras", camera, "live", "streams").values()
    return [str(name) for name in names] or [camera]


def get_address(saved: Mapping[str, Any], camera: str) -> Address | None:
    """Get where a camera is, from its settings.

    Args:
        saved: The settings as they are in the file
        camera: The camera's name

    Returns:
        Its address, None if the settings don't tell
    """
    onvif = dig(saved, "cameras", camera, "onvif")
    logins = [
        address
        for source in get_sources(saved, camera)
        if (address := _read_source(source))
    ]

    if onvif.get("host"):
        user, password = onvif.get("user"), onvif.get("password")
        return Address(
            str(onvif["host"]),
            Login(str(user), str(password or "")) if user else None,
            int(onvif.get("port") or 8000),
        )

    # the password of an app isn't the one of the camera
    logins.sort(key=lambda address: address.login is None)
    return logins[0] if logins else None


async def find(address: Address, sources: Iterable[str]) -> Found:
    """Ask a camera what it can do.

    Args:
        address: Where it is, with everything filled in
        sources: The addresses of its video

    Returns:
        What it has answered
    """
    host = urlsplit(address.host).hostname if "://" in address.host else address.host
    assert host is not None
    sources = list(sources)
    port, talk = await asyncio.gather(
        _find_port(host, address.port), _find_talk_way(host, address.login, sources)
    )
    found = Found(State.SILENT, port, None, *talk)

    if port is None:
        return found

    try:
        async with asyncio.timeout(ANSWER_TIME):
            abilities = await get_abilities(
                address.host, port, *(address.login or Login("", ""))
            )
    except WrongLogin:
        return replace(found, state=State.LOGIN)
    except Exception as e:
        # whatever strange things it says, nothing else depends on it
        logger.debug("A camera doesn't tell what it can do: %s", type(e).__name__)
        return found

    found = replace(found, state=State.FOUND, abilities=abilities)

    if found.make != "tplink":
        return found

    if found.talk is None and not found.talk_trouble:
        # Nearly all of them have a speaker, but only tell their app
        return replace(found, talk_trouble=TalkTrouble.CLOSED)

    if (
        found.talk == TalkWay.TAPO
        and re.search("vigi", f"{abilities.make} {abilities.model}", re.I)
        and address.login
        and address.login.user == "admin"
        and await try_tp_link(host, address.login.password, APP_KNOCK_TIME, True)
        == Door.OPEN
    ):
        return replace(found, talk=TalkWay.VIGI, talk_trouble=None)

    return found


def can_talk(saved: Mapping[str, Any], camera: str, found: Found) -> bool:
    """Whether the live view can already talk to a camera.

    Args:
        saved: The settings as they are in the file
        camera: The camera's name
        found: What the camera has told
    """
    if found.talk_trouble or (found.talk is None and found.state == State.FOUND):
        return False

    # the video of a camera doesn't help if only its app may talk
    ways: dict[TalkWay | None, tuple[str, ...]] = {
        TalkWay.TAPO: ("tapo",),
        TalkWay.VIGI: ("vigi", "tapo"),
        TalkWay.HIKVISION: ("isapi",),
    }
    way = ways.get(found.talk, (*RTSP, *APPS))
    streams = dig(saved, "go2rtc", "streams")
    return any(
        _lets_talk(source) and _scheme(source) in way
        for name in get_live_streams(saved, camera)[:1]
        for source in as_list(streams.get(name))
    )


def add_talk(
    saved: Mapping[str, Any], camera: str, found: Found, app_password: str | None
) -> dict[str, list[str]] | None:
    """Get the stream with which it's possible to talk to a camera.

    Args:
        saved: The settings as they are in the file
        camera: The camera's name
        found: How sound gets to it
        app_password: The password of its app, if that's needed

    Returns:
        The name and the sources of the stream in go2rtc, None if it can't be done
    """
    name = get_live_streams(saved, camera)[0]
    current = as_list(dig(saved, "go2rtc", "streams").get(name))
    address = get_address(saved, camera)
    rtsp = _find_rtsp(get_sources(saved, camera), address.host if address else "")
    speaker: str | None = None

    if found.talk == TalkWay.RTSP:
        speaker = rtsp and f"{rtsp}{found.talk_ending}"
    elif found.talk == TalkWay.TAPO:
        if app_password and address:
            speaker = f"tapo://{quote(app_password, safe='')}@{address.host}"
    elif address and address.login:
        # variables of the settings stay as they are
        user, password = (quote(part, safe="{}") for part in address.login)
        host = f"{user}:{password}@{address.host}"
        speaker = (
            f"vigi://{host}" if found.talk == TalkWay.VIGI else f"isapi://{host}:80/"
        )

    if speaker is None:
        return None

    if _scheme(speaker) in APPS:
        # there may be one with an old password
        current = [s for s in current if _scheme(s) != _scheme(speaker)]

    if not current:
        if rtsp is None:
            return None

        # watching alone doesn't keep others from using the speaker
        current = [f"{rtsp}#{NO_TALK}"]

    return {name: [*(s for s in current if s != speaker), speaker]}


async def _find_port(host: str, port: int | None) -> int | None:
    ports = [port] if port else ONVIF_PORTS
    answers = await asyncio.gather(*(ask_onvif(host, p, KNOCK_TIME) for p in ports))
    return next((p for p, (is_it, _) in zip(ports, answers) if is_it), None)


async def _find_talk_way(
    host: str, login: Login | None, sources: list[str]
) -> tuple[TalkWay | None, str, TalkTrouble | None]:
    """Get how sound gets to a camera, what its address needs for that, and why it
    doesn't work yet."""
    rtsp = _find_rtsp(sources, host)

    if rtsp:
        for ending in ("", DAHUA_TALK) if _may_be_dahua(rtsp) else ("",):
            if await offers_talk(rtsp + ending, ANSWER_TIME / 2):
                return TalkWay.RTSP, ending, None

    if passwords := [p for s in sources if (p := _app_password(s, host))]:
        door = await try_tp_link(host, passwords[-1], APP_KNOCK_TIME)
        trouble = {
            Door.OPEN: None,
            Door.WRONG_PASSWORD: TalkTrouble.REFUSED,
            Door.CLOSED: TalkTrouble.CLOSED,
        }[door]
        way = None if trouble == TalkTrouble.CLOSED else TalkWay.TAPO
        return way, "", trouble

    if await ask_tapo(host, TAPO_PORT, APP_KNOCK_TIME):
        return TalkWay.TAPO, "", None

    if login:
        is_let_in = await asyncio.to_thread(
            has_hikvision_speaker, host, login.user, login.password, KNOCK_TIME
        )

        if is_let_in:
            return TalkWay.HIKVISION, "", None

    return None, "", None


def _may_be_dahua(rtsp: str) -> bool:
    return "/cam/realmonitor" in rtsp and "proto=" not in rtsp


def _app_password(source: str, host: str) -> str | None:
    """Get the password of the camera's app from a source, None if it has none."""
    if _scheme(source) != "tapo":
        return None

    url = urlsplit(source.split("#")[0])

    # somebody may have written it scrambled, which only go2rtc can use
    if url.password or not url.username or url.hostname != host.lower():
        return None

    return unquote(url.username)


def _find_rtsp(sources: Iterable[str], host: str) -> str | None:
    """Get a stream of a camera, all of which share its speaker."""
    rtsp = [source.split("#")[0] for source in sources if _scheme(source) in RTSP]
    # video could also come through another program
    own = [s for s in rtsp if (address := _read_source(s)) and address.host == host]
    return next(iter(own or rtsp), None)


def _read_source(source: str) -> Address | None:
    """Get where a source of video is."""
    source = source.removeprefix("ffmpeg:").split("#")[0]
    scheme = _scheme(source)

    if scheme not in (*RTSP, "http", "https", "rtmp", "onvif", *APPS):
        return None

    try:
        url = urlsplit(source)
        # the property would make it lower case, and with it the names of variables
        host = url.netloc.rpartition("@")[2]
    except ValueError:
        return None

    host = re.sub(r":\d+$", "", host)

    if not host or host in ("127.0.0.1", "localhost"):
        return None

    query = parse_qs(url.query)
    user = url.username or next(iter(query.get("user", [])), None)
    password = url.password or next(iter(query.get("password", [])), "")

    if not user or scheme == "tapo":
        return Address(host, None)

    return Address(host, Login(unquote(user), unquote(password)))


def _lets_talk(source: str) -> bool:
    """Whether go2rtc uses the speaker of a source, which options turn off."""
    _, _, options = source.partition("#")
    scheme = _scheme(source)
    return (scheme in APPS and NO_TALK not in options) or (
        scheme in RTSP and (not options or "backchannel=1" in options)
    )


def _scheme(source: str) -> str:
    return source.partition("://")[0].lower() if "://" in source else ""


def _resolve(text: str) -> str:
    try:
        return substitute_frigate_vars(text)
    except (UnknownVariableError, ValueError):
        return text


def resolve_sources(sources: Iterable[str]) -> list[str]:
    """Fill in what's kept outside of the settings."""
    return [_resolve(source) for source in sources]


def dig(settings: Any, *keys: str) -> Mapping[str, Any]:
    """Get a part of the settings, which is empty if it isn't there."""
    for key in keys:
        settings = settings.get(key) if isinstance(settings, Mapping) else None

    return settings if isinstance(settings, Mapping) else {}


def as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]

    return [str(one) for one in value] if isinstance(value, list) else []
