"""Object detection on the devices that show the UI."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from frigate.api.auth import allow_any_authenticated
from frigate.api.defs.tags import Tags
from frigate.browser_detection.models import get_browser_models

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
