"""Going over recordings again, to find what live detection has missed."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.second_look.jobs import Reason
from frigate.second_look.kaggle_api import Kaggle, KaggleError
from frigate.second_look.objects import Detection
from frigate.util.env import substitute_frigate_vars

router = APIRouter(
    tags=[Tags.second_look], dependencies=[Depends(require_role(["admin"]))]
)

# more can't be useful, a package holds less than a hundred pictures
MAX_PICTURES = 500
MAX_LOOKS = 10
MAX_DETECTIONS = 300

# somebody is waiting for the result
TEST_ATTEMPTS = 2

Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
# label, score, and the box as shares of the whole picture: left, top, right, bottom
FoundInPicture = tuple[
    Annotated[str, Field(max_length=20)], Share, Share, Share, Share, Share
]
FoundInLook = Annotated[list[FoundInPicture], Field(max_length=MAX_DETECTIONS)]


class SecondLookRequest(BaseModel):
    page: str = Field(
        min_length=1, max_length=64, description="Tells one open page from another"
    )
    kind: Literal["gpu", "cpu"] = Field(description="What it detects objects with")
    codecs: list[Literal["avc1", "hvc1"]] = Field(
        description="The kinds of video that it can decode"
    )


class SecondLookResults(BaseModel):
    page: str = Field(min_length=1, max_length=64)
    pictures: Annotated[
        list[Annotated[list[FoundInLook], Field(max_length=MAX_LOOKS)] | None],
        Field(max_length=MAX_PICTURES),
    ] = Field(
        description="For each picture what was found in each of its looks, or null if it couldn't be decoded"
    )


class KaggleLogin(BaseModel):
    token: str | None = Field(
        default=None,
        max_length=1000,
        description="A token that isn't saved yet. Without it, the saved one is tested",
    )


def _may_devices_help(config: FrigateConfig) -> bool:
    """Whether devices may look at recordings for the server."""
    return (
        config.second_look.enabled
        and config.browser_detection.enabled
        and config.browser_detection.save
    )


@router.get(
    "/second_look",
    summary="How far the second look at recordings has got",
    description="""Tells for each camera how many of the last days' recordings with motion
    were looked at again, who is doing that at the moment, and how much was found. Also
    tells what's going on at Kaggle, if that's set up.""",
)
def second_look(request: Request) -> JSONResponse:
    config = request.app.frigate_config
    return JSONResponse(
        {
            **request.app.second_look.describe(config),
            "devices_enabled": _may_devices_help(config),
            "kaggle": request.app.kaggle.describe(),
        }
    )


@router.post(
    "/second_look/next",
    summary="Get recordings that need a second look",
    description="""Hands out pictures from recordings to a device that has the time to
    look at them. The response starts with the length of its header (4 bytes, little
    endian), then comes the header as JSON, and then the encoded pictures one after the
    other. If there's nothing to do, it's empty with status 204.""",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}},
        204: {
            "description": "There's nothing to do",
            "headers": {
                "X-Reason": {
                    "description": "Why there's nothing to do for this device",
                    "schema": {"type": "string", "enum": list(Reason)},
                }
            },
        },
    },
)
def next_recordings(request: Request, body: SecondLookRequest) -> Response:
    config = request.app.frigate_config
    package = (
        request.app.second_look.hand_out(config, body.page, body.kind, body.codecs)
        if _may_devices_help(config)
        else Reason.OFF
    )

    if isinstance(package, Reason):
        return Response(status_code=204, headers={"X-Reason": package})

    return Response(package, media_type="application/octet-stream")


@router.post(
    "/second_look/{package_id}/results",
    summary="Report what was found in recordings",
    description="""Takes in what a device has found in the pictures that it got. Objects
    that nobody has noticed before are saved like those from live detection.""",
)
def save_results(
    request: Request, package_id: str, body: SecondLookResults
) -> JSONResponse:
    found = request.app.second_look.take_in(
        request.app.frigate_config,
        body.page,
        package_id,
        [
            looks
            and [
                [Detection(label, score, box) for label, score, *box in look]
                for look in looks
            ]
            for looks in body.pictures
        ],
    )

    if found is None:
        return JSONResponse(
            {
                "success": False,
                "message": "Somebody else is looking at these recordings by now",
            },
            status_code=404,
        )

    return JSONResponse({"success": True, "found": found})


@router.post(
    "/second_look/kaggle/start",
    summary="Start a run at Kaggle now",
    description="""Uploads pictures from recordings to Kaggle and lets a large model look
    at them, without waiting for the night.""",
)
def start_kaggle(request: Request) -> JSONResponse:
    if not request.app.kaggle.request_run():
        return JSONResponse(
            {
                "success": False,
                "message": "Kaggle is busy already, or it isn't set up",
            },
            status_code=409,
        )

    return JSONResponse({"success": True})


@router.post(
    "/second_look/kaggle/stop",
    summary="Stop the run at Kaggle",
    description="""Stops the script and deletes everything that was uploaded. The same
    recordings can be looked at another time.""",
)
def stop_kaggle(request: Request) -> JSONResponse:
    request.app.kaggle.request_stop()
    return JSONResponse({"success": True})


@router.post(
    "/second_look/kaggle/test",
    summary="Test the login for Kaggle",
    description="""Finds out whose account it is, and how many hours it may still use
    GPUs this week.""",
)
def test_kaggle(request: Request, body: KaggleLogin) -> JSONResponse:
    config = request.app.frigate_config

    if config.local_mode:
        return JSONResponse(
            {"success": False, "message": "Local mode is on"}, status_code=409
        )

    token = config.second_look.kaggle.token or ""

    if body.token is not None and body.token != REDACTED_CREDENTIAL_SENTINEL:
        try:
            token = substitute_frigate_vars(body.token)
        except ValueError as e:
            return JSONResponse(
                {"success": False, "problem": "variable", "message": str(e)}
            )

    kaggle = Kaggle(token, max_attempts=TEST_ATTEMPTS)

    try:
        quota = kaggle.get_quota()
        user = kaggle.user
    except KaggleError as e:
        return JSONResponse(
            {"success": False, "problem": e.problem, "message": e.message}
        )

    return JSONResponse(
        {"success": True, "user": user, "quota": quota and quota._asdict()}
    )
