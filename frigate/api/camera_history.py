"""Moving the history of a camera to another one that takes its place."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.camera_history import (
    cameras_with_history,
    cancel_job,
    current_job,
    make_plan,
    start_job,
)
from frigate.config import FrigateConfig
from frigate.const import REPLAY_CAMERA_PREFIX
from frigate.jobs.manager import job_is_running

router = APIRouter(
    tags=[Tags.camera_history], dependencies=[Depends(require_role(["admin"]))]
)


class MoveRequest(BaseModel):
    source: str = Field(max_length=100, description="The camera whose history moves")
    target: str = Field(max_length=100, description="The camera that gets it")


def check_cameras(config: FrigateConfig, source: str, target: str) -> None:
    if source == target:
        raise HTTPException(400, "These are the same camera")

    if target not in config.cameras or target.startswith(REPLAY_CAMERA_PREFIX):
        raise HTTPException(404, "There's no camera that could get the history")

    if source not in cameras_with_history():
        raise HTTPException(404, "This camera has no history")


@router.get("/camera_history")
def get_status(request: Request) -> JSONResponse:
    """Get which cameras have a history, and how far moving one has come.

    That includes cameras that aren't in the config any more.
    """
    config: FrigateConfig = request.app.frigate_config
    job = current_job()
    return JSONResponse(
        content={
            "cameras": [
                {"name": name, "in_config": name in config.cameras}
                for name in cameras_with_history()
            ],
            "job": job.to_dict() if job else None,
        }
    )


@router.get("/camera_history/plan")
def get_plan(request: Request, source: str, target: str) -> JSONResponse:
    """Get what would move from one camera to another, and what wouldn't.

    The size is in MiB. This doesn't change anything.
    """
    config: FrigateConfig = request.app.frigate_config
    check_cameras(config, source, target)
    camera = config.cameras.get(source)
    return JSONResponse(
        content=asdict(make_plan(config, source, target))
        # what it records from now on stays there
        | {"is_recording": bool(camera and camera.enabled and camera.record.enabled)}
    )


@router.post("/camera_history/move")
def move(request: Request, body: MoveRequest) -> JSONResponse:
    """Move the history of a camera to another one, in the background."""
    check_cameras(request.app.frigate_config, body.source, body.target)

    if job_is_running("media_sync"):
        raise HTTPException(409, "Wait until the media sync is done")

    if not (job := start_job(body.source, body.target)):
        raise HTTPException(409, "Another history is still moving")

    return JSONResponse(content=job.to_dict(), status_code=202)


@router.post("/camera_history/cancel")
def cancel() -> JSONResponse:
    """Stop moving. What has moved so far stays with the new camera."""
    if not cancel_job():
        raise HTTPException(409, "Nothing is moving")

    return JSONResponse(content={"success": True})
