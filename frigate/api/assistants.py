"""Assistants API: status, run now, away mode and channel tests (admin only)."""

from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.assistants.delivery import AssistantMessage, channel_ready
from frigate.assistants.service import get_service
from frigate.config.assistants import AssistantChannelEnum

router = APIRouter(tags=[Tags.app])


class RunBody(BaseModel):
    kind: Literal["recap", "watch"]
    name: str = Field(default="", max_length=40)


class AwayBody(BaseModel):
    away: bool


class TestBody(BaseModel):
    channel: AssistantChannelEnum


def _unavailable() -> JSONResponse:
    return JSONResponse(
        {"success": False, "message": "Assistants are not running"}, status_code=503
    )


@router.get("/assistants/status", dependencies=[Depends(require_role(["admin"]))])
def assistants_status() -> JSONResponse:
    service = get_service()
    if service is None:
        return _unavailable()
    return JSONResponse(service.status())


@router.post("/assistants/run", dependencies=[Depends(require_role(["admin"]))])
def assistants_run(body: RunBody) -> JSONResponse:
    service = get_service()
    if service is None:
        return _unavailable()
    if not service.config.assistants.enabled:
        return JSONResponse(
            {"success": False, "message": "Turn on assistants first"}, status_code=400
        )
    if not service.request(body.kind, body.name):
        return JSONResponse(
            {"success": False, "message": "Could not queue that run"}, status_code=400
        )
    return JSONResponse({"success": True, "message": "Queued"})


@router.post("/assistants/away", dependencies=[Depends(require_role(["admin"]))])
def assistants_away(body: AwayBody) -> JSONResponse:
    service = get_service()
    if service is None:
        return _unavailable()
    service.set_away(body.away)
    return JSONResponse({"success": True, "away": body.away})


@router.post("/assistants/test", dependencies=[Depends(require_role(["admin"]))])
def assistants_test(body: TestBody) -> JSONResponse:
    service = get_service()
    if service is None:
        return _unavailable()
    config = service.config
    if not channel_ready(config, body.channel):
        return JSONResponse(
            {"success": False, "message": "That channel is not set up"},
            status_code=400,
        )

    # send through only the requested channel
    try:
        getattr(service.notifier, f"_send_{body.channel.value}")(
            config,
            AssistantMessage(
                "test",
                "Frigate assistants",
                "Test message: this channel works.",
                cameras=list(config.cameras),
            ),
        )
    except Exception as e:  # noqa: BLE001
        return JSONResponse(
            {"success": False, "message": f"Sending failed ({type(e).__name__})"},
            status_code=502,
        )
    return JSONResponse({"success": True, "message": "Sent"})
