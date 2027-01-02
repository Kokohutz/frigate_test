"""Moving a camera and talking through it: what it can do, and turning that on."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any
from urllib.parse import quote

import requests
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from frigate.api.app import config_set
from frigate.api.auth import (
    allow_any_authenticated,
    require_camera_access,
    require_role,
)
from frigate.api.defs.request.app_body import AppConfigSetBody
from frigate.api.defs.tags import Tags
from frigate.camera_remote import (
    Address,
    Found,
    Login,
    State,
    TalkTrouble,
    TalkWay,
    add_talk,
    can_talk,
    find,
    get_address,
    get_sources,
    resolve_sources,
)
from frigate.camera_remote.app_talk import Door, try_tp_link
from frigate.camera_remote.one_connection import share
from frigate.camera_remote.sound import measure
from frigate.camera_remote.voice import get_voice_model
from frigate.util.builtin import escape_special_characters
from frigate.util.services import has_go2rtc_taken_stream

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.camera], dependencies=[Depends(require_role(["admin"]))])
# for everybody who may watch the camera
sound_router = APIRouter(tags=[Tags.camera])

# Seconds for which an answer is good. A wrong password isn't tried again on its own, as
# some cameras lock everybody out after a few times
FOUND_AGAIN = 24 * 60 * 60.0
ASK_AGAIN = 10 * 60.0
# seconds, also for a camera behind a slow VPN
APP_PATIENCE = 8.0

GO2RTC = "http://127.0.0.1:1984/api/streams"
RESTREAM = "rtsp://127.0.0.1:8554"
# how many may listen at the same time, as each needs a program of its own
LISTENERS = 3
# how often to look whether video arrives, and the seconds before each time
VIDEO_TRIES = 4
VIDEO_PAUSE = 3.0


class LoginBody(BaseModel):
    user: str = Field(min_length=1, max_length=128)
    password: str = Field(default="", max_length=128)


class FindBody(BaseModel):
    login: LoginBody | None = Field(
        default=None, description="If it isn't the one that the camera's video needs"
    )
    is_new: bool = Field(default=False, description="Ask the camera itself once more")


class SetUpBody(BaseModel):
    login: LoginBody | None = None
    move: bool = Field(default=False, description="Turn on moving and zooming")
    talk: bool = Field(default=False, description="Turn on talking")
    app_password: str | None = Field(
        default=None,
        max_length=128,
        description="Of the account in the camera's app, for makes that need it to talk",
    )


class RemoteFinder:
    """Remembers what cameras have answered."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[float, tuple[Address, list[str]], Found]] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.listeners = asyncio.Semaphore(LISTENERS)

    async def find(
        self, camera: str, address: Address, sources: list[str], is_new: bool
    ) -> Found:
        """Get what a camera can do, from itself if it isn't known yet."""
        async with self.locks.setdefault(camera, asyncio.Lock()):
            until, asked, found = self.answers.get(
                camera, (0.0, None, Found(State.NO_ADDRESS))
            )
            question = (address, sources)

            if not is_new and asked == question and time.monotonic() < until:
                return found

            found = await find(address, sources)
            is_all = found.state != State.SILENT and not found.talk_trouble
            lasts = FOUND_AGAIN if is_all else ASK_AGAIN
            self.answers[camera] = (time.monotonic() + lasts, question, found)
            return found


@router.post(
    "/{camera_name}/remote/find",
    summary="Find out whether a camera can be moved and talked through",
    description="""Asks the camera over ONVIF, with the login of its video. It says
    whether it turns, zooms and focuses, how many places it has saved, and whether it
    has a speaker and a microphone. Nothing is changed.""",
)
async def find_remote(
    request: Request, camera_name: str, body: FindBody
) -> JSONResponse:
    camera_config = request.app.frigate_config.cameras.get(camera_name)

    if camera_config is None:
        return _failure("There's no such camera", 404)

    saved = request.app.tune_up.saved_config()
    found = await _find(request, saved, camera_name, body.login, body.is_new)
    abilities = asdict(found.abilities) if found.abilities else None

    if abilities is not None:
        # only for the settings
        del abilities["plain_password"], abilities["wrong_time"]

    return JSONResponse(
        {
            "state": found.state,
            "abilities": abilities,
            "make": found.make,
            "talk": found.talk,
            "talk_trouble": found.talk_trouble,
            "can_move": bool(camera_config.onvif.host),
            # it says so in the settings, but the camera may see it differently
            "can_talk": can_talk(saved, camera_name, found),
        }
    )


@router.post(
    "/{camera_name}/remote/set_up",
    summary="Turn on moving a camera or talking through it",
    description="""Writes what's needed for that to the configuration: how to reach the
    camera over ONVIF, and a stream through which sound gets to it.""",
)
async def set_up_remote(
    request: Request, camera_name: str, body: SetUpBody
) -> JSONResponse:
    if camera_name not in request.app.frigate_config.cameras:
        return _failure("There's no such camera", 404)

    saved = request.app.tune_up.saved_config()
    address = _address_of(saved, camera_name, body.login)

    if address is None:
        return _failure("The settings don't tell where the camera is", 422)

    found = await _find(request, saved, camera_name, body.login)
    settings: dict[str, Any] = {}
    topic: str | None = None
    streams: dict[str, list[str]] | None = None

    if body.move:
        if found.abilities is None or not found.abilities.is_movable:
            return _failure("The camera can't be moved", 422)

        topic = f"config/cameras/{camera_name}/onvif"
        settings["cameras"] = {
            camera_name: {"onvif": _onvif_settings(address, found)},
        }

    if body.talk:
        if found.talk is None:
            return _failure("The camera doesn't let anybody talk", 422)

        if found.talk == TalkWay.TAPO:
            if not body.app_password:
                return _failure("Talking needs the password of the camera's app", 422)

            # go2rtc wouldn't tell, there would just be no way to talk
            door = await try_tp_link(
                address.resolved().host, body.app_password, APP_PATIENCE
            )

            if door == Door.WRONG_PASSWORD:
                return _failure(
                    "The camera doesn't take this password", 422, TalkTrouble.REFUSED
                )

            if door == Door.CLOSED:
                return _failure(
                    "The camera doesn't let other programs talk",
                    422,
                    TalkTrouble.CLOSED,
                )

        streams = add_talk(saved, camera_name, found, body.app_password)

        if streams is None:
            return _failure("This has to be changed by hand", 422)

        settings["go2rtc"] = {"streams": streams}

    if not settings:
        return _failure("There's nothing to turn on", 422)

    response: JSONResponse = await asyncio.to_thread(
        config_set,
        request,
        AppConfigSetBody(config_data=settings, requires_restart=0, update_topic=topic),
    )

    talk_works = True

    if response.status_code == 200 and streams is not None:
        is_running = all(
            [
                await asyncio.to_thread(_tell_go2rtc, name, resolve_sources(sources))
                for name, sources in streams.items()
            ]
        )

        if not is_running:
            return JSONResponse(
                {"success": True, "message": "Saved", "needs_restart": True}
            )

        talk_works = await asyncio.to_thread(_has_speaker, next(iter(streams)))

    if response.status_code != 200:
        return response

    return JSONResponse(
        {
            "success": True,
            "message": "Saved",
            "needs_restart": False,
            "talk_works": talk_works,
        }
    )


@router.post(
    "/{camera_name}/one_connection",
    summary="Fetch the video of a camera only once",
    description="""Lets recording, detecting and watching share one connection to the
    camera, through go2rtc. If its video doesn't arrive that way, everything stays as it
    was.""",
)
async def share_connection(request: Request, camera_name: str) -> JSONResponse:
    if camera_name not in request.app.frigate_config.cameras:
        return _failure("There's no such camera", 404)

    saved = request.app.tune_up.saved_config()
    inputs, streams = share(saved, camera_name)

    if not inputs:
        return _failure("There's nothing to share", 422)

    old = saved.get("go2rtc", {}).get("streams", {}) or {}

    for name, sources in streams.items():
        if not await asyncio.to_thread(_tell_go2rtc, name, resolve_sources(sources)):
            return _failure("go2rtc doesn't answer", 503)

    def save(settings: dict[str, Any]) -> JSONResponse:
        # this makes the camera's programs start again with the new address
        body = AppConfigSetBody(
            config_data=settings,
            requires_restart=0,
            update_topic=f"config/cameras/{camera_name}/ffmpeg",
            undoable=True,
        )
        return config_set(request, body)

    response = await asyncio.to_thread(
        save,
        {
            "cameras": {camera_name: {"ffmpeg": {"inputs": inputs}}},
            "go2rtc": {"streams": streams},
        },
    )

    if response.status_code != 200:
        return response

    for name in streams:
        if not await _has_video(name):
            undo = json.loads(bytes(response.body))["undo"]
            await asyncio.to_thread(save, undo)

            for new in streams.keys() - old.keys():
                await asyncio.to_thread(_forget, new)

            return _failure("No video came through go2rtc", 502, "no_video")

    return JSONResponse({"success": True, "message": "Saved"})


@sound_router.get(
    "/speaking/model",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Get the voice for typed sentences",
    description="""Tells where devices find the voice with which they make the sound of a
    typed sentence. They send it to a camera the same way as that of a microphone.""",
)
def get_voice() -> JSONResponse:
    model = get_voice_model()
    return JSONResponse(model) if model else _failure("There's no such voice", 404)


@sound_router.get(
    "/{camera_name}/sound",
    dependencies=[Depends(require_camera_access)],
    summary="Measure how loud a camera is",
    description="""Listens to the camera for ten seconds, and sends a line of JSON for
    each tenth of a second, with its level in decibels. The last line has a state: "done",
    "none" if the stream has no sound, or "unreachable".""",
)
async def measure_sound(request: Request, camera_name: str) -> Any:
    config = request.app.frigate_config
    camera_config = config.cameras.get(camera_name)

    if camera_config is None:
        return _failure("There's no such camera", 404)

    name = next(iter(camera_config.live.streams.values()), camera_name)

    if name in (config.go2rtc.model_dump().get("streams") or {}):
        # this way, the camera has no more connections than before
        source = f"{RESTREAM}/{quote(name)}"
    else:
        inputs = camera_config.ffmpeg.inputs
        recorded = [one for one in inputs if "record" in one.roles] or inputs
        source = escape_special_characters(recorded[0].path)

    listeners: asyncio.Semaphore = request.app.remote_finder.listeners

    if listeners.locked():
        return _failure("Others are listening right now", 429)

    async def listen() -> AsyncIterator[str]:
        async with listeners:
            async for line in measure(camera_config.ffmpeg.ffmpeg_path, source):
                yield line

    return StreamingResponse(
        listen(),
        media_type="application/x-ndjson",
        # nginx would keep it until it's complete
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


async def _find(
    request: Request,
    saved: dict[str, Any],
    camera: str,
    login: LoginBody | None,
    is_new: bool = False,
) -> Found:
    address = _address_of(saved, camera, login)

    if address is None:
        return Found(State.NO_ADDRESS)

    finder: RemoteFinder = request.app.remote_finder
    sources = resolve_sources(get_sources(saved, camera))
    return await finder.find(camera, address.resolved(), sources, is_new)


def _address_of(
    saved: dict[str, Any], camera: str, login: LoginBody | None
) -> Address | None:
    address = get_address(saved, camera)

    if address is None or login is None:
        return address

    return address._replace(login=Login(login.user, login.password))


def _onvif_settings(address: Address, found: Found) -> dict[str, Any]:
    assert found.abilities is not None
    login = address.login
    return {
        "host": address.host,
        "port": found.port,
        **({"user": login.user, "password": login.password} if login else {}),
        **({"tls_insecure": True} if found.abilities.plain_password else {}),
        **({"ignore_time_mismatch": True} if found.abilities.wrong_time else {}),
    }


def _tell_go2rtc(name: str, sources: list[str]) -> bool:
    """Let the running go2rtc know of a stream, which otherwise takes a restart."""
    try:
        response = requests.put(
            GO2RTC, params={"name": name, "src": sources}, timeout=10
        )
    except requests.RequestException:
        # the message could contain a password
        logger.warning("go2rtc doesn't answer, so talking takes a restart")
        return False

    return has_go2rtc_taken_stream(response)


def _forget(name: str) -> None:
    try:
        requests.delete(GO2RTC, params={"src": name}, timeout=10)
    except requests.RequestException:
        logger.debug("go2rtc didn't forget a stream")


async def _has_video(name: str) -> bool:
    """Whether video arrives in go2rtc. The camera may first have to notice that its
    old connections have ended."""
    for _ in range(VIDEO_TRIES):
        await asyncio.sleep(VIDEO_PAUSE)

        if await asyncio.to_thread(_offers, name, "video", "video, recvonly"):
            return True

    return False


def _has_speaker(name: str) -> bool:
    """Whether go2rtc finds a way to send sound to a camera."""
    return _offers(name, "microphone", "audio, sendonly")


def _offers(name: str, what: str, media: str) -> bool:
    try:
        response = requests.get(GO2RTC, params={"src": name, what: ""}, timeout=(2, 20))
        producers = response.json().get("producers") or []
    except (requests.RequestException, ValueError, AttributeError):
        return False

    return any(
        media in offered
        for producer in producers
        for offered in producer.get("medias") or []
    )


def _failure(message: str, status_code: int, code: str | None = None) -> JSONResponse:
    return JSONResponse(
        content={"success": False, "message": message, "code": code},
        status_code=status_code,
    )
