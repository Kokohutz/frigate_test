"""The objects in recordings: those that are known, and more that somebody notices."""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from frigate.api.auth import require_camera_access, require_role
from frigate.api.defs.tags import Tags
from frigate.second_look.objects import FoundObject, Sighting
from frigate.second_look.save import NoPicture, load_known

router = APIRouter(tags=[Tags.recordings])

# a day, also when the clocks change
MAX_TIME = 25 * 60 * 60
MAX_SIGHTINGS = 500

Time = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class NoticedObject(BaseModel):
    label: str = Field(max_length=50, description="What it is, like in the settings")
    sightings: Annotated[
        list[tuple[Time, Share, Share, Share, Share, Share]],
        Field(min_length=1, max_length=MAX_SIGHTINGS),
    ] = Field(
        description="When it was where in the recording, in the order of time: the "
        "time, the score, and the box as shares of the picture (left, top, right, bottom)"
    )
    id: str | None = Field(
        default=None,
        max_length=30,
        description="Set if it was saved before, and was there for longer than that",
    )

    @field_validator("sightings")
    @classmethod
    def check_order(cls, sightings: list[tuple[float, ...]]) -> list[tuple[float, ...]]:
        times = [sighting[0] for sighting in sightings]

        if times != sorted(set(times)) or times[-1] - times[0] > MAX_TIME:
            raise ValueError("The times aren't in order, or too far apart")

        if any(
            left >= right or top >= bottom
            for _, _, left, top, right, bottom in sightings
        ):
            raise ValueError("There's an empty box")

        return sightings


@router.get(
    "/{camera_name}/objects",
    dependencies=[Depends(require_camera_access)],
    summary="Get the objects of a camera and where they went",
    description="""Gets the tracked objects that were on a camera during some time of
    up to a day. Each one comes with its path: a time in seconds and where it stood
    then, as shares of the picture's width and height, for every time it had moved on.""",
)
def camera_objects(
    camera_name: str,
    after: Annotated[float, Query(gt=0, allow_inf_nan=False)],
    before: Annotated[float, Query(gt=0, allow_inf_nan=False)],
) -> JSONResponse:
    if not 0 <= before - after <= MAX_TIME:
        return JSONResponse(
            {"success": False, "message": "The time has to be a day at most"},
            status_code=400,
        )

    return JSONResponse(
        [
            {
                "id": known.id,
                "label": known.label,
                "name": known.name,
                "start_time": known.start,
                "end_time": known.end,
                "path": [(round(time, 3), x, y) for time, x, y in known.path],
                "found_by": known.found_by,
            }
            for known in load_known(camera_name, after, before)
        ]
    )


@router.post(
    "/{camera_name}/objects",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Save an object from a recording",
    description="""Saves an object that somebody has noticed in a recording. It gets the
    same pictures and details as others. If it's one that was only lost for a moment, or
    too early, that one gets the rest of its way instead.""",
)
def save_object(
    request: Request, camera_name: str, body: NoticedObject
) -> JSONResponse:
    config = request.app.frigate_config
    camera = config.cameras.get(camera_name)

    if camera is None:
        return JSONResponse(
            {"success": False, "message": "There's no such camera"}, status_code=404
        )

    if body.label not in camera.objects.track or body.sightings[-1][0] > time.time():
        return JSONResponse(
            {"success": False, "message": "The camera can't have recorded that"},
            status_code=400,
        )

    obj = FoundObject(
        body.label, [Sighting(time, score, box) for time, score, *box in body.sightings]
    )

    try:
        id = request.app.second_look.save_noticed(config, camera_name, obj, body.id)
    except NoPicture:
        return JSONResponse(
            {"success": False, "message": "There's no recording of it anymore"},
            status_code=404,
        )
    except KeyError:
        return JSONResponse(
            {"success": False, "message": "It was deleted since"}, status_code=404
        )

    return JSONResponse({"success": True, "id": id})
