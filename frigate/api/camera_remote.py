"""Moving a camera and talking through it: what it can do, and turning that on."""

import asyncio
import logging
import time
from dataclasses import asdict
from typing import Any

import requests
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.app import config_set
from frigate.api.auth import require_role
from frigate.api.defs.request.app_body import AppConfigSetBody
from frigate.api.defs.tags import Tags
from frigate.camera_remote import (
    Address,
    Found,
    Login,
    State,
    TalkWay,
    add_talk,
    can_talk,
    find,
    get_address,
    get_sources,
    resolve_sources,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.camera], dependencies=[Depends(require_role(["admin"]))])

# Seconds for which an answer is good. A wrong password isn't tried again on its own, as
# some cameras lock everybody out after a few times
FOUND_AGAIN = 24 * 60 * 60.0
ASK_AGAIN = 10 * 60.0

GO2RTC = "http://127.0.0.1:1984/api/streams"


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
        self.answers: dict[str, tuple[float, Address, Found]] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def find(
        self, camera: str, address: Address, sources: list[str], is_new: bool
    ) -> Found:
        """Get what a camera can do, from itself if it isn't known yet."""
        async with self.locks.setdefault(camera, asyncio.Lock()):
            until, known_address, found = self.answers.get(
                camera, (0.0, None, Found(State.NO_ADDRESS))
            )

            if not is_new and known_address == address and time.monotonic() < until:
                return found

            found = await find(address, sources)
            lasts = ASK_AGAIN if found.state == State.SILENT else FOUND_AGAIN
            self.answers[camera] = (time.monotonic() + lasts, address, found)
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
            "can_move": bool(camera_config.onvif.host),
            "can_talk": can_talk(saved, camera_name),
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

        if found.talk == TalkWay.TAPO and not body.app_password:
            return _failure("Talking needs the password of the camera's app", 422)

        streams = add_talk(saved, camera_name, found.talk, body.app_password)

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

    if response.status_code != 200:
        return response

    return JSONResponse({"success": True, "message": "Saved", "needs_restart": False})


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

    return response.ok


def _failure(message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        content={"success": False, "message": message}, status_code=status_code
    )
