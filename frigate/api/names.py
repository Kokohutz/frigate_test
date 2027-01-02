"""The names of people, animals, and other objects: which there are, and giving them."""

from collections import defaultdict
from collections.abc import Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from peewee import DoesNotExist, fn
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from frigate.api.auth import (
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    require_camera_access,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.comms.event_metadata_updater import EventMetadataTypeEnum
from frigate.models import Event, KnownName
from frigate.names import changes, known
from frigate.names.kinds import kind_of, labels_of

router = APIRouter(tags=[Tags.events])

# as many as are put together at most because they are the same person
MAX_OBJECTS = 1000
MAX_SIGHTINGS = 200

Label = Annotated[str, Query(max_length=50, description="What a model calls them")]
Name = Annotated[str, Field(min_length=1, max_length=100)]


class NameBody(BaseModel):
    ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=30)]],
        Field(min_length=1, max_length=MAX_OBJECTS),
    ] = Field(description="The tracked objects that are all the same one")
    name: str = Field(
        max_length=100, description="Who or what it is. Empty to take a name away"
    )
    is_undo: bool = Field(
        default=False,
        description="Whether somebody only takes back what they have just done. Otherwise, it means that the former name was wrong",
    )
    scores: dict[str, Annotated[float, Field(gt=0, le=1)]] = Field(
        default={},
        max_length=MAX_OBJECTS,
        description="How certain the name is, for those tracked objects that get it back after they had got it by themselves",
    )


class KnownNameBody(BaseModel):
    label: str = Field(max_length=50, description="What a model calls them")
    name: Name = Field(description="Who it's about")


class NewNameBody(KnownNameBody):
    new_name: Name = Field(
        description="What to call them from now on. If somebody else is called that already, both are one afterwards"
    )


class PictureBody(BaseModel):
    id: str = Field(max_length=30, description="A tracked object that has their name")


@router.get(
    "/names",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Get the names of people, animals, or other objects",
    description="""Gets the names that objects of a kind have got, whether somebody has
    entered them or Frigate has recognized them. Each one comes with how often it was
    seen, and with when and where that was the last time. That one is first that was
    seen last. Names that somebody has entered stay, even if nothing is left of the
    recordings.""",
)
def get_names(
    request: Request,
    label: Label = "person",
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    config = request.app.frigate_config
    return JSONResponse(
        known.list_known(
            None if label == "all" else label,
            allowed_cameras,
            len(allowed_cameras) == len(config.cameras),
            # the logo of a delivery service is saved in the same place
            config.all_attributes,
        )
    )


@router.get(
    "/names/sightings",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Get the tracked objects that have a name, or none",
    description="""Gets the tracked objects of a kind with a name, or those that have no
    name yet if it's empty. The newest ones are first. Also tells how many there are
    altogether, and what to ask for next if there may be more: only those before that.
    There can be a few more than the limit if they came at the same moment.""",
)
def get_sightings(
    label: Label = "person",
    name: Annotated[str, Query(max_length=100)] = "",
    before: Annotated[
        float | None, Query(description="Only those that came earlier than this")
    ] = None,
    by_itself: Annotated[
        bool, Query(description="Only those that have got the name by themselves")
    ] = False,
    limit: Annotated[int, Query(ge=1, le=MAX_SIGHTINGS)] = 60,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    is_wanted = [
        Event.label << labels_of(kind_of(label)),
        Event.sub_label == name if name else Event.sub_label.is_null(),
        Event.camera << allowed_cameras,
    ]
    score: Any = fn.json_extract(Event.data, "$.sub_label_score")

    if by_itself:
        is_wanted.append(score < changes.GIVEN)

    # an index has all of the rest, while the objects themselves are large
    ids = Event.select(Event.id).where(*is_wanted)
    total = ids.count()

    if before is not None:
        ids = ids.where(Event.start_time < before)

    # several can come at the same moment, and none of them should be left out
    last = (
        ids.select(Event.start_time)
        .order_by(Event.start_time.desc())
        .offset(limit - 1)
        .limit(1)
        .scalar()
    )

    if last is not None:
        ids = ids.where(Event.start_time >= last)

    rows = (
        Event.select(
            Event.id,
            Event.label,
            Event.camera,
            Event.start_time,
            Event.end_time,
            Event.has_clip,
            Event.has_snapshot,
            # it's 1 if somebody has given them the name
            score.alias("score"),
        )
        .where(Event.id << ids)
        .order_by(Event.start_time.desc(), Event.id)
    )

    return JSONResponse({"total": total, "next": last, "sightings": list(rows.dicts())})


@router.get(
    "/names/{picture}/picture.webp",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Get the picture of somebody who has a name",
    description="""The address of each picture is what /names tells as the picture of
    somebody. It changes whenever they get another one.""",
    response_class=Response,
    responses={200: {"content": {"image/webp": {}}}, 404: {}},
)
def get_picture(
    request: Request,
    picture: str,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> Response:
    number, _, _ = picture.partition("-")
    row = KnownName.get_or_none(KnownName.id == number) if number.isdigit() else None
    sees_all = len(allowed_cameras) == len(request.app.frigate_config.cameras)

    if (
        row is None
        or row.picture is None
        or not (sees_all or row.camera in allowed_cameras)
    ):
        return Response(status_code=404)

    return Response(
        bytes(row.picture),
        media_type="image/webp",
        headers={"Cache-Control": "private, max-age=31536000, immutable"},
    )


@router.post(
    "/names",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Give several objects the same name",
    description="""Tells that these tracked objects are all the same person, animal, or
    thing. The name shows up wherever they do, also in the history. Those that don't
    exist any more are left out. The answer says in `former` what they were called before.
    To take it back, send each entry of it again, with `is_undo`.""",
)
async def give_name(request: Request, body: NameBody) -> JSONResponse:
    ids = set(body.ids)
    events: list[Event] = list(Event.select().where(Event.id << ids))

    for camera in {event.camera for event in events}:
        await require_camera_access(camera, request=request)

    if not events:
        return JSONResponse(
            {"success": False, "message": "They were deleted since"}, status_code=404
        )

    name = body.name.strip() or None
    former = _describe_names(events)
    await run_in_threadpool(_give, request, events, name, body.is_undo, body.scores)

    for event in events:
        if event.end_time is None:
            score = body.scores.get(str(event.id), changes.GIVEN)
            _publish(request, str(event.id), name, score)

    return JSONResponse({"success": True, "count": len(events), "former": former})


def _describe_names(events: list[Event]) -> list[dict[str, Any]]:
    """Tell what some objects are called, the way it's sent to give them these names."""
    found: dict[str, dict[str, Any]] = {}

    for event in events:
        name = str(event.sub_label or "")
        id = str(event.id)
        those = found.setdefault(name, {"ids": [], "name": name, "scores": {}})
        those["ids"].append(id)
        score = (event.data or {}).get("sub_label_score")

        if name and score and score < changes.GIVEN:
            those["scores"][id] = score

    return list(found.values())


def _give(
    request: Request,
    events: list[Event],
    name: str | None,
    is_undo: bool,
    scores: Mapping[str, float],
) -> None:
    former_names = {str(event.id): event.sub_label for event in events}

    for id, former in former_names.items():
        if former and former != name:
            # it may be how they are shown
            known.forget_picture(id)

    by_score = defaultdict(list)

    for event in events:
        by_score[scores.get(str(event.id), changes.GIVEN)].append(event)

    for score, those in by_score.items():
        changes.give(those, name, score)

    if name is not None:
        known.keep(name, events)

    # others may be the same person
    config = request.app.frigate_config
    request.app.recognizer.note_names(config, former_names, is_undo)
    # and vehicles with the same plate are the same one
    request.app.plate_recognizer.note_names(config, former_names)

    if is_undo:
        known.drop({former for former in former_names.values() if former})


@router.post(
    "/names/rename",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Change somebody's name everywhere",
    description="""Changes a name in all tracked objects and review items. If somebody
    else has the new name already, both are the same one afterwards.""",
)
def rename(request: Request, body: NewNameBody) -> JSONResponse:
    new_name = body.new_name.strip()

    if not new_name:
        return JSONResponse(
            {"success": False, "message": "It can't be empty"}, status_code=422
        )

    return _change(request, body, new_name)


@router.post(
    "/names/forget",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Forget somebody's name",
    description="""Takes a name away from all tracked objects and review items. They stay
    otherwise as they are.""",
)
def forget(request: Request, body: KnownNameBody) -> JSONResponse:
    return _change(request, body, None)


def _change(
    request: Request, body: KnownNameBody, new_name: str | None
) -> JSONResponse:
    changed = changes.rename(kind_of(body.label), body.name, new_name)

    if changed is None:
        return JSONResponse(
            {"success": False, "message": f"Nobody is called {body.name}"},
            status_code=404,
        )

    for object in changed:
        if object["end_time"] is None:
            _publish(request, object["id"], new_name)

    return JSONResponse({"success": True, "count": len(changed)})


@router.post(
    "/names/picture",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Choose the picture of somebody who has a name",
    description="""Shows them the way they are in the picture of this tracked object,
    wherever their name is chosen.""",
)
def choose_picture(body: PictureBody) -> JSONResponse:
    try:
        event: Any = Event.get(Event.id == body.id)
    except DoesNotExist:
        event = None

    if event is None or not event.sub_label or not known.set_picture(event):
        return JSONResponse(
            {"success": False, "message": "There's no picture of them"},
            status_code=404,
        )

    return JSONResponse({"success": True})


def _publish(
    request: Request, id: str, name: str | None, score: float = changes.GIVEN
) -> None:
    """Let the process know that keeps track of what's still in the picture."""
    request.app.event_metadata_updater.publish(
        (id, name, None if name is None else score),
        EventMetadataTypeEnum.sub_label.value,
    )
