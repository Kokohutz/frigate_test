"""Recognizing people who have a name, with the help of viewing devices."""

import json
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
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
from frigate.people.answers import DescriptionBody
from frigate.people.models import get_people_models
from frigate.people.recognizer import MAX_GROUPED, Changed, NotThere, Reason
from frigate.types import TrackedObjectUpdateTypesEnum

# only those who may give names have any use for this
router = APIRouter(tags=[Tags.people], dependencies=[Depends(require_role(["admin"]))])

MAX_IDS = 500
MAX_PICTURES = 20

Id = Annotated[str, Field(min_length=1, max_length=30)]


class PeopleRequest(BaseModel):
    page: str = Field(
        min_length=1, max_length=64, description="Tells one open page from another"
    )
    codecs: list[Literal["avc1", "hvc1"]] = Field(
        description="The kinds of video that it can decode"
    )


class LeaveBody(BaseModel):
    page: str = Field(min_length=1, max_length=64)


class DescriptionsBody(BaseModel):
    page: str = Field(min_length=1, max_length=64)
    models: str = Field(max_length=40, description="What has made the numbers")
    pictures: Annotated[
        list[DescriptionBody | None], Field(max_length=MAX_PICTURES)
    ] = Field(
        description="What somebody looks like in each picture, or null if it couldn't be decoded"
    )


class SeenBody(BaseModel):
    models: str = Field(max_length=40, description="What has made the numbers")
    pictures: Annotated[
        list[DescriptionBody], Field(min_length=1, max_length=MAX_PICTURES)
    ] = Field(description="What somebody looks like in each picture")
    name: str | None = Field(
        default=None,
        max_length=100,
        description="What somebody has just called them, after tapping them in the live view. Empty if they took a name away",
    )
    former_name: str | None = Field(
        default=None,
        max_length=100,
        description="What they were called by mistake until then",
    )
    is_followed: bool = Field(
        default=False,
        description="Whether they were another tracked object when they were tapped, and the device has followed them",
    )


class NotBody(BaseModel):
    ids: Annotated[list[Id], Field(min_length=1, max_length=MAX_GROUPED)] = Field(
        description="The tracked objects"
    )
    name: str = Field(min_length=1, max_length=100, description="Who they are not")
    is_undo: bool = Field(
        default=False, description="Take that back, as they may be this one after all"
    )


class IgnoreBody(BaseModel):
    ids: Annotated[list[Id], Field(min_length=1, max_length=MAX_GROUPED)] = Field(
        description="The tracked objects"
    )
    is_undo: bool = Field(
        default=False, description="Take that back, and ask who they are again"
    )


def announce(
    changed: Changed, updater: EventMetadataPublisher, dispatcher: Dispatcher | None
) -> None:
    """Let others know who somebody is.

    Args:
        changed: Who has got a name, or has lost it again
        updater: Tells those who keep track of what's still in the picture
        dispatcher: Tells everybody else, also over MQTT
    """
    event, name, score, is_new = changed

    if event.end_time is None:
        updater.publish((event.id, name, score), EventMetadataTypeEnum.sub_label.value)
    elif is_new:
        # somebody may be waiting for the news that they were there
        updater.publish(event.id, EventMetadataTypeEnum.late_name.value)

    if name is not None and dispatcher is not None:
        dispatcher.publish(
            "tracked_object_update",
            json.dumps(
                {
                    "type": TrackedObjectUpdateTypesEnum.face,
                    "name": name,
                    "score": score,
                    "id": event.id,
                    "camera": event.camera,
                    "timestamp": time.time(),
                    # it may have taken a while to find out
                    "last_seen": event.end_time or time.time(),
                }
            ),
        )


def announce_stranger(
    id: str, is_stranger: bool, updater: EventMetadataPublisher
) -> None:
    """Let those who send messages know that somebody is nobody with a name, or that
    this was a mistake."""
    updater.publish((id, is_stranger), EventMetadataTypeEnum.stranger.value)


@router.get(
    "/people",
    summary="How far recognizing people has got",
    description="""Tells whether it's on, how many of the people of the last 30 days were
    looked at, how many still wait, and who does that at the moment.""",
)
def get_state(request: Request) -> JSONResponse:
    return JSONResponse(request.app.recognizer.describe(request.app.frigate_config))


@router.get(
    "/people/models",
    summary="Get the models that describe people",
    description="""Tells where devices find the models, and what kind of pictures they
    take.""",
)
def get_models() -> JSONResponse:
    models = get_people_models()

    if models is None:
        return JSONResponse(
            {"success": False, "message": "This installation has no such models"},
            status_code=404,
        )

    return JSONResponse(models)


@router.post(
    "/people/next",
    summary="Get pictures of somebody who wasn't described yet",
    description="""Hands out pictures of one person to a device that has the time to
    describe them. The response starts with the length of its header (4 bytes, little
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
def next_person(request: Request, body: PeopleRequest) -> Response:
    package = request.app.recognizer.hand_out(
        request.app.frigate_config, body.page, body.codecs
    )

    if isinstance(package, Reason):
        return Response(status_code=204, headers={"X-Reason": package})

    return Response(package, media_type="application/octet-stream")


@router.post(
    "/people/leave",
    summary="Stop describing people",
    description="""Tells that a page has been closed or does something else from now on, so
    that others get the person that it was about to describe.""",
)
def leave(request: Request, body: LeaveBody) -> JSONResponse:
    request.app.recognizer.let_go(body.page)
    return JSONResponse({"success": True})


@router.post(
    "/people/{package_id}/description",
    summary="Tell what somebody looks like",
    description="""Takes in the numbers that a device has calculated for the pictures that
    it got. If their face is clearly that of somebody with a name, they get this name.""",
)
def save_description(
    request: Request, package_id: str, body: DescriptionsBody
) -> JSONResponse:
    if not request.app.recognizer.take_in(
        request.app.frigate_config,
        body.page,
        package_id,
        body.models,
        [picture and picture.unpack() for picture in body.pictures],
    ):
        return JSONResponse(
            {"success": False, "message": "Somebody else is looking at them by now"},
            status_code=404,
        )

    return JSONResponse({"success": True})


@router.post(
    "/people/seen/{event_id}",
    summary="Tell what somebody looks like who is there right now",
    description="""Takes in the numbers that a device has calculated while it showed the
    live view. If their face is clearly that of somebody with a name, they get this name
    at once. The response tells who is in these pictures. In a crowd, that may be somebody
    else than the one whom the tracked object is called after.""",
    responses={
        404: {"description": "There's no such person at the moment"},
        409: {"description": "The numbers come from other models than the server's"},
    },
)
def note_seen(request: Request, event_id: str, body: SeenBody) -> JSONResponse:
    models = get_people_models()

    if models is None or body.models != models["kind"]:
        return JSONResponse(
            {"success": False, "message": "These are numbers of other models"},
            status_code=409,
        )

    recognizer = request.app.recognizer
    config = request.app.frigate_config
    pictures = [picture.unpack() for picture in body.pictures]

    try:
        if body.name is None:
            name = recognizer.note_seen(config, event_id, pictures)
        else:
            name = body.name.strip() or None
            recognizer.note_tapped(
                config,
                event_id,
                pictures,
                name or "",
                body.former_name,
                body.is_followed,
            )
    except NotThere:
        return JSONResponse(
            {"success": False, "message": "There's no such person at the moment"},
            status_code=404,
        )

    return JSONResponse({"success": True, "name": name})


@router.get(
    "/people/guesses",
    summary="Find out who some people may be",
    description="""Compares people without a name with everybody who has one. For each
    tracked object that's similar to somebody, it tells the name, how certain that is from
    0 to 1, and whether it's by the face or only by the clothes.""",
)
def get_guesses(
    request: Request,
    ids: Annotated[
        str, Query(max_length=MAX_IDS * 31, description="Separated by commas")
    ],
) -> JSONResponse:
    if not request.app.frigate_config.people.enabled:
        return JSONResponse({})

    return JSONResponse(request.app.recognizer.guess(ids.split(",")[:MAX_IDS]))


@router.get(
    "/people/groups",
    summary="Find out which people without a name are the same",
    description="""Puts the latest ones together that probably are the same person. First
    come those who look like somebody with a name, then those who nobody knows. Whoever is
    ignored isn't there, and neither is anybody who looks like them.""",
)
def get_groups(request: Request) -> JSONResponse:
    if not request.app.frigate_config.people.enabled:
        return JSONResponse([])

    groups = request.app.recognizer.group()
    ids = [id for group in groups for id in group.ids]
    rows = (
        Event.select(
            Event.id,
            Event.label,
            Event.camera,
            Event.start_time,
            Event.end_time,
            Event.has_clip,
            Event.has_snapshot,
        )
        .where(Event.id << ids)
        .dicts()
    )
    sightings = {row["id"]: row for row in rows}
    return JSONResponse(
        [
            {
                "name": group.name,
                "by": group.by,
                "sightings": [sightings[id] for id in group.ids if id in sightings],
            }
            for group in groups
        ]
    )


@router.get(
    "/people/known",
    summary="Find out how well everybody with a name is known",
    description="""Tells for each name how many of the tracked objects were looked at that
    somebody has given it to, and in how many of them their face was seen well enough.
    Without that, they are only recognized by their clothes, for a day.""",
)
def get_known(request: Request) -> JSONResponse:
    if not request.app.frigate_config.people.enabled:
        return JSONResponse({})

    return JSONResponse(request.app.recognizer.get_known())


@router.post(
    "/people/not",
    summary="Tell that some people aren't who it seems",
    description="""They won't be taken for this one again, and neither will others that
    look like them.""",
)
def refuse(request: Request, body: NotBody) -> JSONResponse:
    request.app.recognizer.refuse(body.ids, body.name, body.is_undo)
    return JSONResponse({"success": True})


@router.post(
    "/people/ignore",
    summary="Don't ask any more who some people are",
    description="""Whoever is probably the same person is left out as well when people
    without a name are put together.""",
)
def ignore(request: Request, body: IgnoreBody) -> JSONResponse:
    request.app.recognizer.ignore(body.ids, body.is_undo)
    return JSONResponse({"success": True})


@router.delete(
    "/people",
    summary="Forget what everybody looks like",
    description="""Deletes all numbers that describe faces and clothes. Names stay as they
    are.""",
)
def forget(request: Request) -> JSONResponse:
    request.app.recognizer.forget()
    return JSONResponse({"success": True})
