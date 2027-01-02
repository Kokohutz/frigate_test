"""Finding tracked objects by words, with the help of viewing devices."""

import time
from collections.abc import Collection

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import allow_any_authenticated, require_role
from frigate.api.defs.tags import Tags
from frigate.comms.event_metadata_updater import (
    EventMetadataPublisher,
    EventMetadataTypeEnum,
)
from frigate.messages.watcher import LATE_NEWS
from frigate.models import Event
from frigate.pictures import store
from frigate.pictures.answers import Numbers, unpack
from frigate.pictures.describer import COUNT, Reason
from frigate.pictures.words import MAX_TEXT, get_word_model, look_up, simplify

router = APIRouter(tags=[Tags.picture_search])

# only the devices of admins look at pictures
ADMIN = [Depends(require_role(["admin"]))]
ANYBODY = [Depends(allow_any_authenticated())]


class PageBody(BaseModel):
    page: str = Field(
        min_length=1, max_length=64, description="Tells one open page from another"
    )


class MeaningsBody(PageBody):
    kind: str = Field(max_length=40, description="The model that has looked at them")
    meanings: list[Numbers | None] = Field(
        max_length=COUNT,
        description="768 signed bytes for each picture in Base64, or null if it can't be opened",
    )


class TextBody(BaseModel):
    text: str = Field(
        min_length=1, max_length=MAX_TEXT, description="What somebody searches for"
    )


class WordsBody(TextBody):
    kind: str = Field(max_length=40, description="The model that was used")
    numbers: Numbers = Field(description="768 signed bytes in Base64")


def announce(ids: Collection[str], updater: EventMetadataPublisher) -> None:
    """Let the rules for messages know that it's known now what something looks like.

    Args:
        ids: The tracked objects
        updater: Tells those who send messages
    """
    # there may be thousands of old ones, which are no news
    recent = Event.select(Event.id).where(
        Event.id << list(ids), Event.end_time > time.time() - LATE_NEWS
    )

    for event in recent:
        updater.publish(event.id, EventMetadataTypeEnum.late_look.value)


def _refuse(message: str, status: int) -> JSONResponse:
    return JSONResponse({"success": False, "message": message}, status_code=status)


@router.get(
    "/picture_search",
    dependencies=ADMIN,
    summary="How many pictures can be found by words",
    description="""Tells whether it's on, how many pictures can be found, how many still
    wait, and who looks at them at the moment.""",
)
def get_state(request: Request) -> JSONResponse:
    return JSONResponse(
        request.app.picture_describer.describe(request.app.frigate_config)
    )


@router.post(
    "/picture_search/next",
    dependencies=ADMIN,
    summary="Get pictures to look at",
    description="""Hands out small pictures of tracked objects to a device that has the
    time to tell what they show. The response starts with the length of its header (4
    bytes, little endian), then comes the header as JSON, and then the pictures one after
    the other. If there's nothing to do, it's empty with status 204.""",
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
def next_pictures(request: Request, body: PageBody) -> Response:
    package = request.app.picture_describer.hand_out(
        request.app.frigate_config, body.page
    )

    if isinstance(package, Reason):
        return Response(status_code=204, headers={"X-Reason": package})

    return Response(package, media_type="application/octet-stream")


@router.post(
    "/picture_search/leave",
    dependencies=ADMIN,
    summary="Stop looking at pictures",
    description="""Tells that a page has been closed or does something else from now on, so
    that others get the pictures that it was about to look at.""",
)
def leave(request: Request, body: PageBody) -> JSONResponse:
    request.app.picture_describer.let_go(body.page)
    return JSONResponse({"success": True})


@router.post(
    "/picture_search/{package_id}/answer",
    dependencies=ADMIN,
    summary="Tell what pictures show",
    description="Keeps the numbers that a device has calculated for each picture.",
)
def save_answer(request: Request, package_id: str, body: MeaningsBody) -> JSONResponse:
    if not request.app.picture_describer.take_in(
        body.page,
        package_id,
        body.kind,
        [unpack(numbers) for numbers in body.meanings],
    ):
        return _refuse("Somebody else is looking at them by now", 404)

    return JSONResponse({"success": True})


@router.get(
    "/words/model",
    dependencies=ANYBODY,
    summary="Get the model for words",
    description="""Tells where devices find the model that turns words into numbers, which
    pictures can be compared with.""",
)
def get_model() -> JSONResponse:
    model = get_word_model()

    if model is None:
        return _refuse("This installation has no such model", 404)

    return JSONResponse(model)


@router.post(
    "/words/pieces",
    dependencies=ANYBODY,
    summary="Get what the model for words needs",
    description="""Splits a text into pieces, and gives back the numbers of each piece
    (float32, little endian), then of the end and of what fills up the rest. It's empty
    with status 204 if somebody has searched for the same before, as its numbers are known
    then.""",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {}}},
        204: {"description": "The text is known"},
    },
)
def get_pieces(body: TextBody) -> Response:
    model = get_word_model()

    if model is None:
        return _refuse("This installation has no such model", 404)

    if not simplify(body.text):
        return _refuse("There's nothing to search for", 400)

    if store.find_words(body.text, model["kind"]) is not None:
        store.note_use(body.text)
        return Response(status_code=204)

    return Response(look_up(body.text), media_type="application/octet-stream")


@router.post(
    "/words",
    dependencies=ANYBODY,
    summary="Keep the numbers of words",
    description="""Keeps what a device has calculated, so that anybody can search for
    these words from now on.""",
)
def keep_words(request: Request, body: WordsBody) -> JSONResponse:
    model = get_word_model()

    if model is None or model["kind"] != body.kind:
        return _refuse("This installation uses another model", 409)

    if not simplify(body.text):
        return _refuse("There's nothing to search for", 400)

    role = request.headers.get("remote-role", "viewer")
    store.keep_words(body.text, body.kind, unpack(body.numbers), role == "admin")
    return JSONResponse({"success": True})
