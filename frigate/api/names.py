"""The names of people, animals, and other objects: which there are, and giving them."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from peewee import fn
from pydantic import BaseModel, Field

from frigate.api.auth import (
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    require_camera_access,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.comms.event_metadata_updater import EventMetadataTypeEnum
from frigate.models import Event

router = APIRouter(tags=[Tags.events])

MAX_NAMES = 200
# the process that saves them has to keep up
MAX_OBJECTS = 200


class NameBody(BaseModel):
    ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=30)]],
        Field(min_length=1, max_length=MAX_OBJECTS),
    ] = Field(description="The tracked objects that are all the same one")
    name: str = Field(
        max_length=100, description="Who or what it is. Empty to take a name away"
    )


@router.get(
    "/names",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Get the names of people, animals, or other objects",
    description="""Gets the names that objects of a kind have got, whether somebody has
    entered them or Frigate has recognized them. Each one comes with how often it was
    seen, and with when and where that was the last time. That one is first that was
    seen last.""",
)
def get_names(
    request: Request,
    label: Annotated[str, Query(max_length=50)] = "person",
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    # the logo of a delivery service is saved in the same place, but it isn't a name
    logos = request.app.frigate_config.all_attributes
    rows = (
        # SQLite takes the other columns from the row with the latest time
        Event.select(
            Event.sub_label.alias("name"),
            fn.COUNT(Event.id).alias("count"),
            fn.MAX(Event.start_time).alias("last_seen"),
            Event.id.alias("last_id"),
            Event.camera,
        )
        .where(
            (Event.label == label)
            & (Event.camera << allowed_cameras)
            & Event.sub_label.is_null(False)
            & (Event.sub_label != "")
            & (Event.sub_label.not_in(logos))
        )
        .group_by(Event.sub_label)
        .order_by(fn.MAX(Event.start_time).desc())
        .limit(MAX_NAMES)
        .dicts()
    )
    return JSONResponse(list(rows))


@router.post(
    "/names",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Give several objects the same name",
    description="""Tells that these tracked objects are all the same person, animal, or
    thing. The name shows up wherever they do, also in the history. Those that don't
    exist any more are left out.""",
)
async def give_name(request: Request, body: NameBody) -> JSONResponse:
    ids = set(body.ids)
    known: list[dict[str, Any]] = list(
        Event.select(Event.id, Event.camera).where(Event.id << ids).dicts()
    )

    for camera in {event["camera"] for event in known}:
        await require_camera_access(camera, request=request)

    if not known:
        return JSONResponse(
            {"success": False, "message": "They were deleted since"}, status_code=404
        )

    name = body.name.strip() or None

    for event in known:
        request.app.event_metadata_updater.publish(
            (event["id"], name, None if name is None else 1.0),
            EventMetadataTypeEnum.sub_label.value,
        )

    return JSONResponse({"success": True, "count": len(known)})
