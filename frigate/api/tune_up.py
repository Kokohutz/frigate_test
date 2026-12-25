"""Showing what takes the server's CPU time, and saving some of it."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.app import config_set
from frigate.api.auth import require_role
from frigate.api.defs.request.app_body import AppConfigSetBody
from frigate.api.defs.tags import Tags
from frigate.tune_up.changes import nested
from frigate.tune_up.overview import is_in_effect

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.tune_up], dependencies=[Depends(require_role(["admin"]))])


class AdviceRequest(BaseModel):
    id: str = Field(
        max_length=200, description="What the advice or the change is called"
    )


class HideRequest(AdviceRequest):
    is_hidden: bool = Field(description="Whether not to show the advice anymore")


class StreamRequest(BaseModel):
    camera: str = Field(max_length=200, description="The camera's name")


@router.get("/tune_up")
def get_tune_up(request: Request) -> JSONResponse:
    """Get what took CPU time in the last minutes, and what would save some of it.

    All costs are in percent of one core.
    """
    app = request.app
    history, started_at = _now(app)
    return JSONResponse(
        content=app.tune_up.overview(app.frigate_config, history, started_at)
    )


@router.post("/tune_up/find_stream")
def find_stream(request: Request, body: StreamRequest) -> JSONResponse:
    """Look for a smaller stream that a camera offers for detection."""
    config = request.app.frigate_config
    camera = config.cameras.get(body.camera)

    if camera is None:
        return _failure("Camera not found", 404)

    if not request.app.tune_up.look_for_stream(config, camera):
        return _failure("The camera doesn't answer", 502)

    return JSONResponse(content={"success": True, "message": "Looked for a stream"})


@router.post("/tune_up/apply")
def apply_advice(request: Request, body: AdviceRequest) -> JSONResponse:
    """Change a camera's settings the way an advice says."""
    tune_up = request.app.tune_up
    config = request.app.frigate_config
    history, started_at = _now(request.app)
    # how much it saves changes all the time, so it may not be much by now
    everything = tune_up.advice(config, history, started_at, min_saving=float("-inf"))
    advice = next((advice for advice in everything if advice.id == body.id), None)

    if advice is None:
        return _failure("This isn't needed anymore", 404)

    saved = tune_up.saved_config()
    settings = tune_up.settings_for(config, advice, saved)

    if settings is None:
        return _failure("This has to be changed by hand", 422)

    response = _save(request, settings, advice.needs_restart)

    if response.status_code == 200:
        tune_up.remember(advice, saved, settings, history, started_at)

    return response


@router.post("/tune_up/undo")
def undo_change(request: Request, body: AdviceRequest) -> JSONResponse:
    """Give a camera the settings back that it had before a change."""
    tune_up = request.app.tune_up
    change = tune_up.log.get(body.id)

    if change is None or not is_in_effect(change, tune_up.saved_config()):
        return _failure("These settings have been changed since", 409)

    response = _save(request, nested(change.before), change.needs_restart)

    if response.status_code == 200:
        tune_up.forget(change)

    return response


@router.put("/tune_up/hidden")
def hide_advice(request: Request, body: HideRequest) -> JSONResponse:
    """Stop showing an advice, or show it again."""
    request.app.tune_up.log.hide(body.id, body.is_hidden)
    return JSONResponse(content={"success": True, "message": "Saved"})


def _now(app: Any) -> tuple[list[dict[str, Any]], float]:
    """Get the statistics of the last minutes, and when Frigate was started."""
    emitter = app.stats_emitter
    return emitter.stats_history, emitter.stats_tracking["started"]


def _save(
    request: Request, settings: dict[str, Any], needs_restart: bool
) -> JSONResponse:
    """Write a camera's settings to the configuration, and use them if that's possible."""
    camera = next(iter(settings["cameras"]))
    response: JSONResponse = config_set(
        request,
        AppConfigSetBody(
            config_data=settings,
            requires_restart=int(needs_restart),
            update_topic=None if needs_restart else f"config/cameras/{camera}/detect",
        ),
    )
    return response


def _failure(message: str, status_code: int) -> JSONResponse:
    return JSONResponse(
        content={"success": False, "message": message}, status_code=status_code
    )
