"""Messages: what they are about is in the settings, this shows what becomes of them."""

import time
from typing import Any

import cv2
import requests
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.config.messages import (
    ChannelEnum,
    ChannelsConfig,
    MessageRuleConfig,
    check_timezone,
)
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.messages import get_messenger
from frigate.messages.channels import Message, NotSent, Trouble
from frigate.messages.messenger import Messenger
from frigate.messages.preview import preview
from frigate.messages.telegram import find_chats

router = APIRouter(
    tags=[Tags.messages], dependencies=[Depends(require_role(["admin"]))]
)

# pixels
MOST_WIDTH = 1280


class PreviewBody(BaseModel):
    rule: MessageRuleConfig
    timezone: str = Field(
        default="",
        description="The time zone that will be saved with the rule, if it's a new one",
    )

    _check_timezone = field_validator("timezone")(check_timezone)


class TestBody(BaseModel):
    channel: ChannelEnum
    settings: dict[str, Any] = Field(
        default_factory=dict,
        description="Settings of the channel that aren't saved yet",
    )
    camera: str | None = Field(
        default=None, description="Whose picture to send, if it has one"
    )


class ChatsBody(BaseModel):
    bot_token: str = Field(max_length=500)


class PauseBody(BaseModel):
    is_paused: bool
    until: float | None = Field(
        default=None, description="When they go on by themselves, if they do"
    )


def the_messenger() -> Messenger:
    messenger = get_messenger()

    if messenger is None:
        raise HTTPException(status_code=503, detail="Frigate is still starting")

    return messenger


@router.get("/messages")
def get_status(messenger: Messenger = Depends(the_messenger)) -> JSONResponse:
    """Get which channels work, what was sent lately, and whether there's a pause."""
    return JSONResponse(content=messenger.describe())


@router.post("/messages/preview")
def get_preview(request: Request, body: PreviewBody) -> JSONResponse:
    """Get what a rule would have sent in the last seven days.

    It's applied to the stored objects, whether it's saved or not.
    """
    config: FrigateConfig = request.app.frigate_config

    if body.timezone:
        messages = config.messages.model_copy(update={"timezone": body.timezone})
        config = config.model_copy(update={"messages": messages})

    strangers = request.app.recognizer.find_strangers
    return JSONResponse(content=preview(config, body.rule, strangers))


@router.post("/messages/test")
def send_test(
    request: Request, body: TestBody, messenger: Messenger = Depends(the_messenger)
) -> JSONResponse:
    """Send a message to try out a channel, with a picture from one of the cameras."""
    config: FrigateConfig = request.app.frigate_config
    channels = config.messages.channels

    if body.settings:
        channels = _change(channels, body.channel, body.settings)

    camera, picture = _take_picture(request, config, body.camera)
    message = Message(
        title="Test message",
        text="Messages from Frigate arrive here.",
        time=time.time(),
        kind="test",
        camera=camera,
        picture=picture,
        page="/settings?page=messages",
    )

    try:
        messenger.try_out(channels, body.channel, message)
    except NotSent as error:
        return _tell_trouble(error)

    return JSONResponse(content={"success": True})


@router.post("/messages/telegram/chats")
def get_telegram_chats(request: Request, body: ChatsBody) -> JSONResponse:
    """Get the chats that a Telegram bot can write to.

    These are the ones where somebody has written to it or added it in the last day.
    """
    config: FrigateConfig = request.app.frigate_config
    channels = _change(
        config.messages.channels, ChannelEnum.telegram, {"bot_token": body.bot_token}
    )
    token = channels.telegram.bot_token

    try:
        if config.local_mode:
            raise NotSent(Trouble.offline)

        if not token:
            raise NotSent(Trouble.missing)

        with requests.Session() as session:
            bot = find_chats(session, token)
    except NotSent as error:
        return _tell_trouble(error)

    return JSONResponse(
        content={
            "success": True,
            "bot": bot.name,
            "chats": [chat._asdict() for chat in bot.chats],
        }
    )


@router.post("/messages/pause")
def pause(
    body: PauseBody, messenger: Messenger = Depends(the_messenger)
) -> JSONResponse:
    """Send no messages for a while, or go on.

    What happens meanwhile isn't told later. Messages about problems still come.
    """
    messenger.pause(body.is_paused, body.until)
    return JSONResponse(content=messenger.describe())


def _change(
    channels: ChannelsConfig, channel: ChannelEnum, settings: dict[str, Any]
) -> ChannelsConfig:
    """Use other settings for a channel. What's masked there is what's saved."""
    if channel == ChannelEnum.push:
        return channels

    saved = getattr(channels, channel.value)
    changed = {
        key: value
        for key, value in settings.items()
        if value != REDACTED_CREDENTIAL_SENTINEL
    }

    try:
        new = type(saved).model_validate({**saved.model_dump(), **changed})
    except ValidationError as error:
        # the values are secret
        fields = ", ".join(str(one["loc"][0]) for one in error.errors())
        raise HTTPException(status_code=422, detail=f"Not valid: {fields}") from None

    return channels.model_copy(update={channel.value: new})


def _take_picture(
    request: Request, config: FrigateConfig, wanted: str | None = None
) -> tuple[str | None, bytes | None]:
    """Get a picture from the wanted camera, or else from the first that works."""
    for name, camera in sorted(
        config.cameras.items(), key=lambda item: item[0] != wanted
    ):
        if not camera.enabled:
            continue

        frame = request.app.detected_frames_processor.get_current_frame(name, {})

        if frame is None or not frame.any():
            continue

        height, width = frame.shape[:2]

        if width > MOST_WIDTH:
            size = MOST_WIDTH, round(height * MOST_WIDTH / width)
            frame = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)

        is_done, picture = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])

        if is_done:
            return name, picture.tobytes()

    return None, None


def _tell_trouble(error: NotSent) -> JSONResponse:
    return JSONResponse(
        content={
            "success": False,
            "trouble": error.trouble.value,
            "detail": error.detail,
        }
    )
