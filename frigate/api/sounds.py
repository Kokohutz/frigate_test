"""Recognizing sounds in recordings, with the help of viewing devices."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.sounds import live
from frigate.sounds.answers import HeardBody, LiveBody
from frigate.sounds.microphones import find_microphones
from frigate.sounds.model import get_sound_model
from frigate.sounds.recognizer import MAX_RECORDINGS, Reason

# what devices tell becomes events, which not everybody may add
router = APIRouter(tags=[Tags.sounds], dependencies=[Depends(require_role(["admin"]))])

NOT_WANTED = "Nobody has to listen to this camera, or there is another model by now"

Page = Annotated[
    str,
    Field(min_length=1, max_length=64, description="Tells one open page from another"),
]


class PageBody(BaseModel):
    page: Page


class NextBody(PageBody):
    brief: bool = Field(
        False,
        description="Only take what was recorded a moment ago and is remarkable, which isn't much to download",
    )


class SoundsBody(BaseModel):
    page: Page
    model: str = Field(max_length=40, description="What has listened")
    recordings: Annotated[list[HeardBody | None], Field(max_length=MAX_RECORDINGS)] = (
        Field(
            description="What can be heard in each recording, or null if it couldn't be decoded"
        )
    )


@router.get(
    "/sounds",
    summary="How far recognizing sounds has got",
    description="""Tells whether any camera has it on, how many recordings of the last two
    days still wait for somebody who listens to them, and who does that at the moment. Also
    tells which cameras send sound, with null for those that haven't recorded anything.""",
)
def get_state(request: Request) -> JSONResponse:
    config = request.app.frigate_config
    return JSONResponse(
        request.app.sound_recognizer.describe(config)
        | {"microphones": find_microphones(config.cameras)}
    )


@router.get(
    "/sounds/model",
    summary="Get the model that recognizes sounds",
    description="Tells where devices find the model, and what kind of sound it takes.",
)
def get_model() -> JSONResponse:
    model = get_sound_model()

    if model is None:
        return JSONResponse(
            {"success": False, "message": "This installation has no such model"},
            status_code=404,
        )

    return JSONResponse(model)


@router.get(
    "/sounds/live/{camera_name}",
    summary="Get what to listen for live",
    description="""Tells a device that shows the live video of a camera which sounds
    somebody wants to know about, and how sure it has to be about them.""",
    responses={404: {"description": "Nobody has to listen to this camera"}},
)
def get_live_sounds(
    request: Request,
    camera_name: str,
    rate: Annotated[
        int,
        Query(ge=1, le=384000, description="Samples per second that the camera sends"),
    ],
) -> JSONResponse:
    wanted = live.find_wanted(request.app.frigate_config, camera_name, rate)

    if wanted is None:
        return JSONResponse({"success": False, "message": NOT_WANTED}, status_code=404)

    return JSONResponse(wanted._asdict())


@router.post(
    "/sounds/live/{camera_name}",
    summary="Tell what can be heard live",
    description="""Takes in what a device hears while it shows the live video of a camera.
    What goes on has to be told again every few seconds.""",
    responses={404: {"description": NOT_WANTED}},
)
def save_live_sounds(
    request: Request, camera_name: str, body: LiveBody
) -> JSONResponse:
    found = live.judge(request.app.frigate_config, camera_name, body)

    if found is None:
        return JSONResponse({"success": False, "message": NOT_WANTED}, status_code=404)

    request.app.sound_recognizer.keep(found)
    return JSONResponse({"success": True})


@router.post(
    "/sounds/next",
    summary="Get recordings that nobody has listened to yet",
    description="""Hands out the sound of a few recordings to a device that has the time to
    listen to them. The response starts with the length of its header (4 bytes, little
    endian), then comes the header as JSON, and then the sound of one recording after the
    other, as AAC in frames of ADTS. If there's nothing to do, it's empty with status
    204.""",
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
def next_recordings(request: Request, body: NextBody) -> Response:
    package = request.app.sound_recognizer.hand_out(
        request.app.frigate_config, body.page, body.brief
    )

    if isinstance(package, Reason):
        return Response(status_code=204, headers={"X-Reason": package})

    return Response(package, media_type="application/octet-stream")


@router.post(
    "/sounds/leave",
    summary="Stop listening to recordings",
    description="""Tells that a page has been closed or does something else from now on, so
    that others get the recordings that it was about to listen to.""",
)
def leave(request: Request, body: PageBody) -> JSONResponse:
    request.app.sound_recognizer.let_go(body.page)
    return JSONResponse({"success": True})


@router.post(
    "/sounds/{package_id}",
    summary="Tell what can be heard",
    description="""Takes in what a device has heard in the recordings that it got. What's
    likely enough and wanted for that camera becomes an event.""",
    responses={404: {"description": "Somebody else is listening to them by now"}},
)
def save_sounds(request: Request, package_id: str, body: SoundsBody) -> JSONResponse:
    if not request.app.sound_recognizer.take_in(
        request.app.frigate_config, body.page, package_id, body.model, body.recordings
    ):
        return JSONResponse(
            {"success": False, "message": "Somebody else is listening to them by now"},
            status_code=404,
        )

    return JSONResponse({"success": True})
