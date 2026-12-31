"""Object detection on the devices that show the UI."""

import asyncio
import logging
import os
from dataclasses import asdict
from enum import StrEnum
from typing import Any

import ruamel.yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.websockets import WebSocket

from frigate.api.auth import allow_any_authenticated, require_role
from frigate.api.defs.tags import Tags
from frigate.browser_detection.models import get_browser_models
from frigate.browser_detection.trial import PEOPLE, Trial, get_picture
from frigate.stats.watching import describe_watching
from frigate.util.config import find_config_file
from frigate.util.origin import origin_allowed
from frigate.util.processor import missing_instructions

logger = logging.getLogger(__name__)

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
    the devices that show the UI look at, and how each of these devices is doing.
    And for each camera, whether the server watches it, or can rest because nothing
    moves or a device follows what does, with the costs in percent of a CPU core.""",
)
async def browser_detection_devices(request: Request) -> JSONResponse:
    app = request.app
    emitter = app.stats_emitter

    def watching() -> dict[str, Any]:
        # other processes keep these values
        metrics = list(emitter.stats_tracking["camera_metrics"].values())
        history = emitter.get_stats_history()
        load = history[-1].get("server_load") or {}
        return {
            "server_rate": round(sum(m.detection_fps.value for m in metrics), 2),
            "cores": load.get("cores"),
            "cameras": describe_watching(app.frigate_config, history),
        }

    return JSONResponse(
        {**await asyncio.to_thread(watching), "devices": app.device_hub.describe()}
    )


class Candidate(StrEnum):
    """Who can be tested here. A device does it itself."""

    modal = "modal"
    server = "server"


def _will_server_detect() -> bool:
    """Whether the server detects after a restart, as the config file says."""
    try:
        with open(find_config_file()) as file:
            saved = ruamel.yaml.YAML(typ="safe").load(file)

        return bool(saved["browser_detection"]["on_server"])
    except (KeyError, TypeError):
        return True
    except (OSError, ruamel.yaml.YAMLError):
        logger.exception("Unable to read the config file")
        return True


def _describe_trial(trial: Trial | None) -> dict[str, Any] | None:
    return None if trial is None else asdict(trial)


@router.get(
    "/browser_detection/who",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Who can find objects",
    description="""Tells what the server has to offer, who goes first, and how the
    server and a GPU at Modal have done with the test picture.""",
)
def who_detects(request: Request) -> JSONResponse:
    app = request.app
    return JSONResponse(
        {
            "order": app.frigate_config.browser_detection.order,
            # where the people are on the test picture
            "people": PEOPLE,
            "server": {
                # this only changes with a restart
                "is_on": not app.device_hub.is_alone,
                "will_be_on": _will_server_detect(),
                "cores": len(os.sched_getaffinity(0)),
                "missing": missing_instructions(),
                "trial": _describe_trial(app.server_trial.trial),
            },
            "modal": {"trial": _describe_trial(app.modal.trial)},
        }
    )


@router.get(
    "/browser_detection/test_picture",
    dependencies=[Depends(require_role(["admin"]))],
    summary="The picture that everybody is tested with",
    response_class=Response,
)
def test_picture() -> Response:
    return Response(
        get_picture(),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post(
    "/browser_detection/test/{candidate}",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Test who can find objects",
    description="""Lets the server or a GPU at Modal look at the test picture, also if
    it's turned off as far as the server is concerned. How it goes is part of what
    `/browser_detection/who` returns.""",
)
def test_candidate(request: Request, candidate: Candidate) -> JSONResponse:
    if candidate == Candidate.server:
        request.app.server_trial.start()
    else:
        request.app.modal.try_out()

    return JSONResponse({"success": True})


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
