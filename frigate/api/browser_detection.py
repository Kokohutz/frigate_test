"""Object detection on the devices that show the UI."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.websockets import WebSocket

from frigate.api.auth import allow_any_authenticated, require_role
from frigate.api.defs.tags import Tags
from frigate.browser_detection.models import get_browser_models
from frigate.util.origin import origin_allowed

router = APIRouter(tags=[Tags.browser_detection])


@router.get(
    "/browser_detection/models",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Models for detection in the browser",
    description="""Describes the models that browsers download to detect objects
    in the live view themselves: their files, labels and how to check the results.""",
)
def browser_detection_models(request: Request) -> JSONResponse:
    if not request.app.frigate_config.browser_detection.enabled:
        return JSONResponse(
            {"success": False, "message": "Browser detection is turned off"},
            status_code=404,
        )

    models = get_browser_models()

    if models is None:
        return JSONResponse(
            {"success": False, "message": "This installation has no browser models"},
            status_code=404,
        )

    return JSONResponse(models)


@router.get(
    "/browser_detection/devices",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Who looks at the pictures of the cameras",
    description="""Tells how many pictures per second the server's own detectors and
    the devices that show the UI look at, and how each of these devices is doing.""",
)
async def browser_detection_devices(request: Request) -> JSONResponse:
    metrics = request.app.stats_emitter.stats_tracking["camera_metrics"]

    def server_rate() -> float:
        # these values live in another process
        return sum(camera.detection_fps.value for camera in list(metrics.values()))

    return JSONResponse(
        {
            "server_rate": round(await asyncio.to_thread(server_rate), 2),
            "devices": request.app.device_hub.describe(),
        }
    )


async def work_for_server(websocket: WebSocket) -> None:
    """Let the device of an admin look at pictures for the server.

    The app's default dependencies only work for requests, so this checks everything
    itself. Closing an unaccepted connection answers it with a 403.
    """
    headers = websocket.headers

    if not origin_allowed(
        headers.get("origin"), headers.get("host"), headers.get("x-forwarded-host")
    ):
        await websocket.close()
        return

    try:
        # the pictures can be from any camera
        await require_role(["admin"])(websocket)
    except HTTPException:
        await websocket.close()
        return

    await websocket.app.device_hub.serve(
        websocket, headers.get("remote-user") or "anonymous"
    )
