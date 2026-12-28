"""Videos with more pictures per second than cameras send."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from frigate.api.auth import allow_any_authenticated
from frigate.api.defs.tags import Tags
from frigate.smooth_video.model import get_motion_model

router = APIRouter(tags=[Tags.smooth_video])


@router.get(
    "/smooth_video/model",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Model for smooth motion in the browser",
    description="""Describes the model with which browsers calculate the pictures
    between those of a camera: its files, sizes and how to check the results.""",
)
def smooth_video_model(request: Request) -> JSONResponse:
    if not request.app.frigate_config.smooth_video.enabled:
        return JSONResponse(
            {"success": False, "message": "Smooth motion is turned off"},
            status_code=404,
        )

    model = get_motion_model()

    if model is None:
        return JSONResponse(
            {"success": False, "message": "This installation has no motion model"},
            status_code=404,
        )

    return JSONResponse(model)
