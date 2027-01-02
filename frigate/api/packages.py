"""Noticing packages that somebody has left or taken, with the help of viewing devices."""

import json
import time
from collections.abc import Sequence
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.comms.dispatcher import Dispatcher
from frigate.comms.event_metadata_updater import (
    EventMetadataPublisher,
    EventMetadataTypeEnum,
)
from frigate.models import Event
from frigate.parcels.answers import Places
from frigate.parcels.recognizer import Reason
from frigate.pictures.model import get_picture_model
from frigate.types import TrackedObjectUpdateTypesEnum

# only the devices of admins do that
router = APIRouter(
    tags=[Tags.packages], dependencies=[Depends(require_role(["admin"]))]
)


class VisitRequest(BaseModel):
    page: str = Field(
        min_length=1, max_length=64, description="Tells one open page from another"
    )
    codecs: list[Literal["avc1", "hvc1"]] = Field(
        description="The kinds of video that it can decode"
    )


class LeaveBody(BaseModel):
    page: str = Field(min_length=1, max_length=64)


class AnswerBody(BaseModel):
    page: str = Field(min_length=1, max_length=64)
    models: str = Field(max_length=40, description="What has looked at it")
    places: Places | None = Field(
        description="What has changed, or null if the video couldn't be decoded"
    )


def announce(
    ids: Sequence[str], updater: EventMetadataPublisher, dispatcher: Dispatcher | None
) -> None:
    """Let others know what somebody has left or taken.

    Args:
        ids: What was found
        updater: Tells those who send messages
        dispatcher: Tells everybody else, also over MQTT
    """
    for event in Event.select().where(Event.id << list(ids)):
        updater.publish(event.id, EventMetadataTypeEnum.late_object.value)

        if dispatcher is not None:
            dispatcher.publish(
                "tracked_object_update",
                json.dumps(
                    {
                        "type": TrackedObjectUpdateTypesEnum.package,
                        "label": event.label,
                        "score": event.data["score"],
                        "id": event.id,
                        "camera": event.camera,
                        "zones": event.zones,
                        "timestamp": time.time(),
                        # it may have taken a while to find out
                        "last_seen": event.end_time,
                    }
                ),
            )


def _refuse(message: str, status: int) -> JSONResponse:
    return JSONResponse({"success": False, "message": message}, status_code=status)


@router.get(
    "/packages",
    summary="How far looking for packages has got",
    description="""Tells whether it's on, how many visits still wait, and who looks at them
    at the moment.""",
)
def get_state(request: Request) -> JSONResponse:
    return JSONResponse(
        request.app.package_recognizer.describe(request.app.frigate_config)
    )


@router.get(
    "/pictures/model",
    summary="Get the model that tells what's in a picture",
    description="""Tells where devices find the model, what kind of pictures it takes, and
    what fits to packages.""",
)
def get_model() -> JSONResponse:
    model = get_picture_model()

    if model is None:
        return _refuse("This installation has no such model", 404)

    # only the server needs to know how colors and animals look
    return JSONResponse({key: model[key] for key in model if key != "looks"})


@router.post(
    "/packages/next",
    summary="Get pictures from before and after somebody was there",
    description="""Hands out whole pictures from recordings to a device that has the time to
    compare them. The response starts with the length of its header (4 bytes, little
    endian), then comes the header as JSON, and then the encoded pictures one after the
    other. If there's nothing to do, it's empty with status 204.""",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}},
        204: {
            "description": "There's nothing to do",
            "headers": {
                "X-Reason": {
                    "description": "Why there's nothing to do for this device",
                    "schema": {"type": "string", "enum": list(Reason)},
                }
            },
        },
    },
)
def next_visit(request: Request, body: VisitRequest) -> Response:
    package = request.app.package_recognizer.hand_out(
        request.app.frigate_config, body.page, body.codecs
    )

    if isinstance(package, Reason):
        return Response(status_code=204, headers={"X-Reason": package})

    return Response(package, media_type="application/octet-stream")


@router.post(
    "/packages/leave",
    summary="Stop looking for packages",
    description="""Tells that a page has been closed or does something else from now on, so
    that others get the visit that it was about to look at.""",
)
def leave(request: Request, body: LeaveBody) -> JSONResponse:
    request.app.package_recognizer.let_go(body.page)
    return JSONResponse({"success": True})


@router.post(
    "/packages/{package_id}/answer",
    summary="Tell what has changed since somebody was there",
    description="""Takes in which places a device has found that look different, and how
    certain it is that there was a package before, and that there's one now. What somebody
    has left or taken is saved like a tracked object.""",
)
def save_answer(request: Request, package_id: str, body: AnswerBody) -> JSONResponse:
    if not request.app.package_recognizer.take_in(
        request.app.frigate_config,
        body.page,
        package_id,
        body.models,
        body.places,
    ):
        return _refuse("Somebody else is looking at it by now", 404)

    return JSONResponse({"success": True})
