"""What usually happens in front of the cameras, and what users have called normal."""

import time
from typing import cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import (
    allow_any_authenticated,
    get_allowed_cameras_for_filter,
    require_role,
)
from frigate.api.defs.tags import Tags
from frigate.habits.habits import Accepted, Reason
from frigate.models import Event

router = APIRouter(tags=[Tags.habits])


class AcceptRequest(BaseModel):
    id: str = Field(max_length=30, description="The tracked object's id")


@router.get("/habits", dependencies=[Depends(allow_any_authenticated())])
def get_habits(
    request: Request,
    allowed_cameras: list[str] = Depends(get_allowed_cameras_for_filter),
) -> JSONResponse:
    """Get what usually happens in front of each camera.

    For each kind of objects, that's on how many of the last days they would have been
    noticed at each hour of the day in UTC, and on how many of them there was one. It
    also has the objects that users have called normal in that time. What's unusual can
    be told as soon as enough days are known.
    """
    app = request.app
    return JSONResponse(
        content={
            name: app.habits.describe(camera)
            for name, camera in app.frigate_config.cameras.items()
            if name in allowed_cameras
        }
    )


@router.post("/habits/accepted", dependencies=[Depends(require_role(["admin"]))])
def accept(request: Request, body: AcceptRequest) -> JSONResponse:
    """Call an unusual object normal.

    For the next four weeks, others like it aren't unusual either. By then, they have
    been there often enough to be usual, or they are unusual again.
    """
    event = Event.get_or_none(Event.id == body.id)

    if event is None:
        return _failure("There's no such object anymore", 404)

    unusual = event.data.get("unusual")

    if unusual is None:
        return _failure("There's nothing unusual about it", 400)

    start = cast(float, event.start_time)
    # it may still be there
    end = cast(float | None, event.end_time) or time.time()
    request.app.habits.accept(
        event.camera,
        event.label,
        Accepted(
            event.id,
            Reason(unusual["reason"]),
            time.time(),
            end - start,
            event.data["path_data"],
        ),
    )
    return JSONResponse(content={"success": True, "message": "This is normal now"})


@router.delete(
    "/habits/accepted/{event_id}", dependencies=[Depends(require_role(["admin"]))]
)
def take_back(request: Request, event_id: str) -> JSONResponse:
    """Don't call an object normal anymore."""
    if not request.app.habits.take_back(event_id):
        return _failure("Nobody has called this normal", 404)

    return JSONResponse(content={"success": True, "message": "This is unusual again"})


@router.delete("/habits/{camera_name}", dependencies=[Depends(require_role(["admin"]))])
def start_anew(request: Request, camera_name: str) -> JSONResponse:
    """Forget what usually happens in front of a camera, and learn it again.

    That helps after a camera was moved, for example. It takes a week until it can tell
    again what's unusual.
    """
    if camera_name not in request.app.frigate_config.cameras:
        return _failure("Camera not found", 404)

    request.app.habits.start_anew(camera_name)
    return JSONResponse(content={"success": True, "message": "Learning again"})


def _failure(message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        content={"success": False, "message": message}, status_code=status_code
    )
