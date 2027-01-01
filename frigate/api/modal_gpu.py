"""AI on rented computers at Modal."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from frigate.api.auth import allow_any_authenticated, require_role
from frigate.api.defs.tags import Tags

router = APIRouter(tags=[Tags.modal])


@router.get(
    "/modal",
    dependencies=[Depends(require_role(["admin"]))],
    summary="What the GPUs at Modal are doing",
    description="""Tells whether a GPU is awake and what it does, how much money was
    used in each account, as told by Modal and counted by Frigate, how the last batches
    of recordings went, and what came out of listening to recordings.""",
)
def get_modal(request: Request) -> JSONResponse:
    return JSONResponse(
        {
            **request.app.modal.describe(),
            "listening": request.app.modal_listener.describe(),
        }
    )


@router.post(
    "/modal/watching",
    dependencies=[Depends(allow_any_authenticated())],
    summary="Tell that somebody is watching",
    description="""Open live views call this three times a minute. As long as they do, a GPU
    at Modal helps when something moves, if that's turned on.""",
)
def note_watching(request: Request) -> JSONResponse:
    request.app.modal.note_watching()
    return JSONResponse({"success": True})


@router.post(
    "/modal/batch",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Go over recordings now",
    description="""Starts a batch of recordings now instead of at the usual time, with
    at most half of what is left for today.""",
)
def start_batch(request: Request) -> JSONResponse:
    if not request.app.modal.request_batch():
        return JSONResponse(
            {
                "success": False,
                "message": "It's turned off, not set up, or has no money left today",
            },
            status_code=409,
        )

    return JSONResponse({"success": True, "message": "The batch starts now"})


@router.get(
    "/modal/clips",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Which exports get a smooth copy",
    description="""Tells for each export that waits for a copy with 60 pictures per second
    how far it is, and why there is none for others.""",
)
def get_clips(request: Request) -> JSONResponse:
    return JSONResponse(request.app.modal.describe_clips())


@router.post(
    "/modal/clips/{export_id}",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Make a smooth copy of an export",
    description="""Makes a copy with 60 pictures per second on a GPU at Modal, as soon as
    there is enough money left for today. It becomes an export of its own.""",
)
def make_clip(request: Request, export_id: str) -> JSONResponse:
    if not request.app.modal.request_clip(export_id):
        return JSONResponse(
            {
                "success": False,
                "message": "Modal isn't set up, there is no such export, or it has a copy already",
            },
            status_code=409,
        )

    return JSONResponse({"success": True, "message": "The copy will be made"})


@router.delete(
    "/modal/clips/{export_id}",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Don't make a smooth copy of an export",
    description="Takes an export off the list, unless its copy is being made already.",
)
def cancel_clip(request: Request, export_id: str) -> JSONResponse:
    if not request.app.modal.cancel_clip(export_id):
        return JSONResponse(
            {"success": False, "message": "It's not on the list, or in progress"},
            status_code=409,
        )

    return JSONResponse({"success": True, "message": "There will be no copy"})


@router.post(
    "/modal/accounts/{name}/publish",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Set up an account",
    description="""Signs in to an account from the settings and publishes the program
    for the GPU there. That takes some minutes the first time. How it's going is part of
    what `/modal` returns.""",
)
def publish_program(request: Request, name: str) -> JSONResponse:
    return _tell(request.app.modal.set_up(name))


@router.delete(
    "/modal/accounts/{name}/publish",
    dependencies=[Depends(require_role(["admin"]))],
    summary="Remove the program from an account",
    description="""Removes the program for the GPU and its key from an account at Modal.
    The account stays in the settings.""",
)
def remove_program(request: Request, name: str) -> JSONResponse:
    return _tell(request.app.modal.remove(name))


def _tell(has_started: bool) -> JSONResponse:
    if has_started:
        return JSONResponse({"success": True, "message": "It has started"})

    return JSONResponse(
        {
            "success": False,
            "message": "Local mode is on, or the settings have no such account with a token",
        },
        status_code=409,
    )
