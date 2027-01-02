"""Reading license plates, with the help of viewing devices."""

import json
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from peewee import fn
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.comms.dispatcher import Dispatcher
from frigate.comms.event_metadata_updater import (
    EventMetadataPublisher,
    EventMetadataTypeEnum,
)
from frigate.models import Event, PlateReading
from frigate.names.kinds import VEHICLES, labels_of
from frigate.plates import store
from frigate.plates.answers import PlateBody, get_kind
from frigate.plates.model import get_plate_models
from frigate.plates.reading import normalize, pool
from frigate.plates.recognizer import FIELD, Changed, NotThere, Reason
from frigate.types import TrackedObjectUpdateTypesEnum

# only those who may give names have any use for this
router = APIRouter(tags=[Tags.plates], dependencies=[Depends(require_role(["admin"]))])

MAX_SIGHTINGS = 200

# a plate comes by regularly once it was there on so many days
MIN_DAYS = 3
MAX_REGULARS = 10


class PlatesRequest(BaseModel):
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
    models: str = Field(max_length=40, description="What has read it")
    plate: PlateBody | None = Field(
        description="What the plate says, or null if the video couldn't be decoded"
    )


class SeenBody(BaseModel):
    models: str = Field(max_length=40, description="What has read it")
    plate: PlateBody


class CorrectionBody(BaseModel):
    plate: str | None = Field(
        max_length=20, description="What it says, or null if nobody can read it"
    )


class KnownPlateBody(BaseModel):
    plate: str = Field(min_length=1, max_length=20, description="What it says")
    name: str = Field(min_length=1, max_length=100, description="Whose it is")


def announce(
    changed: Changed, updater: EventMetadataPublisher, dispatcher: Dispatcher | None
) -> None:
    """Let others know what a plate says, and whose it is.

    Args:
        changed: The vehicle
        updater: Tells those who keep track of what's still in the picture
        dispatcher: Tells everybody else, also over MQTT
    """
    event = changed.event

    if event.end_time is None:
        if changed.has_new_name:
            # before its plate, or it would seem for a moment that it's unknown
            updater.publish(
                (event.id, changed.name, changed.score),
                EventMetadataTypeEnum.sub_label.value,
            )

        updater.publish(
            (event.id, FIELD, changed.plate, changed.certainty),
            EventMetadataTypeEnum.attribute.value,
        )
    elif changed.is_new:
        # somebody may be waiting for the news that it was there
        updater.publish(event.id, EventMetadataTypeEnum.late_name.value)

    if changed.is_new and changed.plate is not None and dispatcher is not None:
        dispatcher.publish(
            "tracked_object_update",
            json.dumps(
                {
                    "type": TrackedObjectUpdateTypesEnum.lpr,
                    "name": changed.name or event.sub_label,
                    "plate": changed.plate,
                    "score": changed.certainty,
                    "id": event.id,
                    "camera": event.camera,
                    "timestamp": time.time(),
                    # it may have taken a while to find out
                    "last_seen": event.end_time or time.time(),
                    "plate_box": None,
                }
            ),
        )


def _refuse(message: str, status: int) -> JSONResponse:
    return JSONResponse({"success": False, "message": message}, status_code=status)


@router.get(
    "/plates",
    summary="How far reading license plates has got",
    description="""Tells whether it's on, how many vehicles still wait, and who looks at
    them at the moment.""",
)
def get_state(request: Request) -> JSONResponse:
    return JSONResponse(
        request.app.plate_recognizer.describe(request.app.frigate_config)
    )


@router.get(
    "/plates/models",
    summary="Get the models that read license plates",
    description="""Tells where devices find the models, and what kind of pictures they
    take.""",
)
def get_models() -> JSONResponse:
    models = get_plate_models()

    if models is None:
        return _refuse("This installation has no such models", 404)

    return JSONResponse(models)


@router.post(
    "/plates/next",
    summary="Get pictures of a vehicle whose plate nobody has looked for yet",
    description="""Hands out pieces of recordings with one vehicle to a device that has the
    time to read its plate. The response starts with the length of its header (4 bytes,
    little endian), then comes the header as JSON, and then the encoded pictures one after
    the other. If there's nothing to do, it's empty with status 204.""",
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
def next_vehicle(request: Request, body: PlatesRequest) -> Response:
    package = request.app.plate_recognizer.hand_out(
        request.app.frigate_config, body.page, body.codecs
    )

    if isinstance(package, Reason):
        return Response(status_code=204, headers={"X-Reason": package})

    return Response(package, media_type="application/octet-stream")


@router.post(
    "/plates/leave",
    summary="Stop reading license plates",
    description="""Tells that a page has been closed or does something else from now on, so
    that others get the vehicle that it was about to look at.""",
)
def leave(request: Request, body: LeaveBody) -> JSONResponse:
    request.app.plate_recognizer.let_go(body.page)
    return JSONResponse({"success": True})


@router.post(
    "/plates/{package_id}/answer",
    summary="Tell what the plate of a vehicle says",
    description="""Takes in what a device has read in the pictures that it got. They vote on
    what the plate says. If it belongs to a vehicle with a name, this one gets the name.""",
)
def save_answer(request: Request, package_id: str, body: AnswerBody) -> JSONResponse:
    looks, picture = (None, None) if body.plate is None else body.plate.unpack()

    if not request.app.plate_recognizer.take_in(
        request.app.frigate_config,
        body.page,
        package_id,
        body.models,
        looks,
        picture,
    ):
        return _refuse("Somebody else is looking at it by now", 404)

    return JSONResponse({"success": True})


@router.post(
    "/plates/seen/{event_id}",
    summary="Tell what a plate says that can be seen right now",
    description="""Takes in what a device has read while it showed the live view. The
    response tells what the plate says according to all pictures so far, how certain that
    is, and what the vehicle is called.""",
    responses={
        404: {"description": "There's no such vehicle at the moment"},
        409: {"description": "It was read by other models than the server's"},
    },
)
def note_seen(request: Request, event_id: str, body: SeenBody) -> JSONResponse:
    models = get_plate_models()

    if models is None or body.models != models["kind"]:
        return _refuse("This comes from other models", 409)

    try:
        seen = request.app.plate_recognizer.note_seen(
            request.app.frigate_config, event_id, *body.plate.unpack()
        )
    except NotThere:
        return _refuse("There's no such vehicle at the moment", 404)

    return JSONResponse({"success": True, **seen._asdict()})


@router.get(
    "/plates/sightings",
    summary="Get vehicles with what their plates say",
    description="""Gets the latest tracked vehicles on which something could be read, also if
    that isn't certain. The newest ones are first. What isn't certain has `is_sure: false`.""",
)
def get_sightings(
    search: Annotated[
        str, Query(max_length=20, description="Only plates that contain this")
    ] = "",
    unsure: Annotated[
        bool, Query(description="Only those that somebody should have a look at")
    ] = False,
    before: Annotated[
        float | None, Query(description="Only those that came earlier than this")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_SIGHTINGS)] = 60,
) -> JSONResponse:
    certain, text = _get_plate()
    pooled = text

    for character, other in {"O": "0", "Q": "0", "D": "0", "I": "1", "B": "8"}.items():
        pooled = fn.REPLACE(pooled, character, other)

    wanted = [Event.label << labels_of(VEHICLES), text.is_null(False)]

    if part := pool(normalize(search)):
        # only letters and digits are left of it
        wanted.append(pooled.contains(part))

    if unsure:
        wanted.append(certain.is_null())

    if before is not None:
        wanted.append(Event.start_time < before)

    return JSONResponse(_describe(*wanted, limit=limit))


@router.get(
    "/plates/regulars",
    summary="Get license plates that come by again and again",
    description="""Gets plates that were read for certain on at least three days and that
    belong to nobody yet, with the latest of these vehicles. The most frequent ones are
    first.""",
)
def get_regulars(request: Request) -> JSONResponse:
    plate, _ = _get_plate()
    days = fn.COUNT(
        fn.DISTINCT(fn.date(Event.start_time, "unixepoch", "localtime"))
    ).alias("days")
    known = request.app.plate_recognizer.get_owned(request.app.frigate_config)
    rows = (
        Event.select(
            plate.alias("plate"),
            days,
            fn.COUNT(Event.id).alias("count"),
            # with this, the id is that of the latest one
            Event.id,
            fn.MAX(Event.start_time).alias("last_seen"),
        )
        .where(
            Event.label << labels_of(VEHICLES),
            plate.is_null(False),
            Event.sub_label.is_null(),
        )
        .group_by(plate)
        .having(days >= MIN_DAYS)
        .order_by(days.desc(), fn.COUNT(Event.id).desc())
        .dicts()
    )
    regulars = [row for row in rows if row["plate"] not in known][:MAX_REGULARS]
    latest = {
        sighting["id"]: sighting
        for sighting in _describe(Event.id << [row["id"] for row in regulars])
    }
    return JSONResponse(
        [
            {
                "plate": row["plate"],
                "days": row["days"],
                "count": row["count"],
                "latest": latest[row["id"]],
            }
            for row in regulars
            # it may have been deleted since
            if row["id"] in latest
        ]
    )


def _get_plate() -> tuple[Any, Any]:
    """Tell where the database has the plate of a vehicle.

    Returns:
        What it says for certain, and what it says probably otherwise
    """
    certain: Any = fn.json_extract(Event.data, f"$.{FIELD}")
    return certain, fn.COALESCE(certain, PlateReading.text)


def _describe(*wanted: Any, limit: int | None = None) -> list[dict[str, Any]]:
    """Get vehicles with what their plates say, the newest ones first."""
    certain, text = _get_plate()
    rows = (
        Event.select(
            Event.id,
            Event.label,
            Event.sub_label.alias("name"),
            Event.camera,
            Event.start_time,
            Event.end_time,
            Event.has_clip,
            Event.has_snapshot,
            text.alias("plate"),
            certain.is_null(False).alias("is_sure"),
            fn.COALESCE(
                fn.json_extract(Event.data, f"$.{FIELD}_score"), PlateReading.certainty
            ).alias("certainty"),
            PlateReading.picture.is_null(False).alias("has_plate_picture"),
        )
        .left_outer_join(PlateReading, on=(PlateReading.event == Event.id))
        .where(*wanted)
        .order_by(Event.start_time.desc())
        .limit(limit)
        .dicts()
    )
    return [
        {
            **row,
            "is_sure": bool(row["is_sure"]),
            "has_plate_picture": bool(row["has_plate_picture"]),
        }
        for row in rows
    ]


@router.get(
    "/plates/sightings/{event_id}/picture",
    summary="Get the picture of a license plate",
    response_class=Response,
    responses={200: {"content": {"image/webp": {}, "image/jpeg": {}}}, 404: {}},
)
def get_picture(event_id: str) -> Response:
    picture = store.load_picture(event_id)

    if picture is None:
        return Response(status_code=404)

    return Response(
        picture,
        media_type=get_kind(picture),
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put(
    "/plates/sightings/{event_id}",
    summary="Correct what a license plate says",
    description="""Notes what somebody has read themselves. If the plate belongs to a vehicle
    with a name, this one gets the name. Null means that nobody can read it.""",
)
def correct(request: Request, event_id: str, body: CorrectionBody) -> JSONResponse:
    try:
        request.app.plate_recognizer.correct(
            request.app.frigate_config, event_id, body.plate
        )
    except NotThere:
        return _refuse("It was deleted since", 404)
    except ValueError as e:
        return _refuse(str(e), 422)

    return JSONResponse({"success": True})


@router.get(
    "/plates/known",
    summary="Get the license plates that belong to somebody",
    description="""Tells for each plate what the vehicle is called. They are learned when
    somebody gives a name to a vehicle, or entered here.""",
)
def get_known() -> JSONResponse:
    return JSONResponse(
        [
            {"plate": plate, "name": name}
            for plate, (_, name) in store.load_known().items()
        ]
    )


@router.post(
    "/plates/known",
    summary="Tell whose license plate it is",
    description="""Every vehicle with this plate gets the name, also those that were there
    before.""",
)
def add_known(request: Request, body: KnownPlateBody) -> JSONResponse:
    try:
        request.app.plate_recognizer.add(
            request.app.frigate_config, body.plate, body.name
        )
    except ValueError as e:
        return _refuse(str(e), 422)

    return JSONResponse({"success": True})


@router.delete(
    "/plates/known/{plate}",
    summary="Forget whose license plate it is",
    description="""Vehicles lose the name that they have got because of this plate. If
    somebody has entered it, they keep it.""",
)
def remove_known(request: Request, plate: str) -> JSONResponse:
    request.app.plate_recognizer.remove(request.app.frigate_config, normalize(plate))
    return JSONResponse({"success": True})


@router.delete(
    "/plates",
    summary="Forget what was read on all license plates",
    description="""Deletes the pictures of plates and how certain each character was. What's
    noted in the history stays, and so do the plates that belong to somebody.""",
)
def forget(request: Request) -> JSONResponse:
    request.app.plate_recognizer.forget()
    return JSONResponse({"success": True})
