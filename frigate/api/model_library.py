"""Finding models on the internet, and bringing them here."""

import logging
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config.model_library import ID_PATTERN
from frigate.model_library.hubs import HubError, HubName
from frigate.model_library.hubs.base import MAX_FILE_SIZE, Format, find_format
from frigate.model_library.kinds import to_label
from frigate.model_library.library import JobError, ModelLibrary, Trouble

logger = logging.getLogger(__name__)

router = APIRouter(
    tags=[Tags.model_library], dependencies=[Depends(require_role(["admin"]))]
)

CHUNK = 1024 * 1024
UPLOAD_PREFIX = "upload-"


class Download(BaseModel):
    hub: HubName = Field(description="Which site it's from")
    id: str = Field(min_length=1, max_length=200, description="What it's called there")
    file: str = Field(min_length=1, max_length=400, description="Which of its files")


def _refuse(problem: str, detail: str = "", status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        {"success": False, "problem": problem, "detail": detail},
        status_code=status_code,
    )


def _suggest_labels(names: dict[str, str]) -> list[dict[str, Any]]:
    """Tell what a model finds, and what that could be called here."""
    return [
        {"number": int(number), "name": name, "label": to_label(name)}
        for number, name in names.items()
    ]


@router.get(
    "/model_library",
    summary="Models that were downloaded",
    description="""Lists the models from the internet with what they find, the downloads
    that are going on, and what's there to get more.""",
)
def list_models(request: Request) -> JSONResponse:
    library: ModelLibrary = request.app.model_library
    trouble = library.converter.find_trouble()
    helpers: dict[str, int] = {}

    for camera in request.app.frigate_config.cameras:
        helpers |= request.app.device_hub.count_library_helpers(camera)

    return JSONResponse(
        {
            "models": [
                {
                    **{k: v for k, v in asdict(model).items() if k != "spec"},
                    "finds": _suggest_labels(model.spec["labels"]),
                    "is_named": model.spec["is_named"],
                }
                for model in library.store.list()
            ],
            # for each that is in use, how many devices can run it right now
            "helpers": helpers,
            "jobs": library.describe_jobs(),
            # why models that were made with PyTorch can't be converted right now
            "converter_problem": trouble,
            "sites": {
                name: {"has_login": library.login_for(name) is not None}
                for name in HubName
            },
            "is_blocked": request.app.frigate_config.local_mode,
        }
    )


@router.get(
    "/model_library/search",
    summary="Search a site for models",
    description="""Looks for models that find objects in pictures. If that doesn't work,
    the answer has the kind of the problem and what the site says about it.""",
)
def search_models(
    request: Request,
    hub: HubName,
    words: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=0, le=19)] = 0,
) -> JSONResponse:
    library: ModelLibrary = request.app.model_library

    try:
        models, has_more = library.open_hub(hub).search(words.strip(), page)
    except HubError as e:
        return _refuse(e.problem, e.message)
    except JobError as e:
        return _refuse(e.trouble, e.detail)

    return JSONResponse(
        {
            "success": True,
            "models": [asdict(model) for model in models],
            "has_more": has_more,
        }
    )


@router.get(
    "/model_library/describe",
    summary="Look closer at a model on a site",
    description="Lists the files of a model that could be used, and what it finds.",
)
def describe_model(
    request: Request, hub: HubName, id: Annotated[str, Query(max_length=200)]
) -> JSONResponse:
    library: ModelLibrary = request.app.model_library

    try:
        site = library.open_hub(hub)
        details = site.describe(id)
        names = details.labels

        if not names and details.files:
            companions = site.get_companions(details, details.files[0])
            labels = (companions.config or {}).get("id2label")
            names = companions.names or (
                [str(name) for name in labels.values()]
                if isinstance(labels, dict)
                else []
            )
    except HubError as e:
        return _refuse(e.problem, e.message)
    except JobError as e:
        return _refuse(e.trouble, e.detail)

    return JSONResponse(
        {
            "success": True,
            "model": asdict(details.model),
            "files": [
                {"name": file.name, "format": file.format, "size": file.size}
                for file in details.files
                if (file.size or 0) <= MAX_FILE_SIZE
            ],
            "finds": names,
        }
    )


@router.post(
    "/model_library/download",
    summary="Download a model",
    description="""Gets a model in the background, and converts it at Modal if it was made
    with PyTorch. GET /model_library tells how far it is.""",
)
def download_model(request: Request, body: Download) -> JSONResponse:
    library: ModelLibrary = request.app.model_library

    if request.app.frigate_config.local_mode:
        return _refuse(Trouble.LOCAL_MODE)

    job = library.download(body.hub, body.id, body.file)
    return JSONResponse({"success": True, "job": job.id})


@router.post(
    "/model_library/upload",
    summary="Add a model from a file",
    description="Takes an .onnx file, or a .pt file, which gets converted at Modal.",
)
async def upload_model(request: Request, file: UploadFile) -> JSONResponse:
    library: ModelLibrary = request.app.model_library
    name = Path(file.filename or "").name

    if (format := find_format(name)) is None:
        return _refuse("format")

    if format is not Format.ONNX and (trouble := library.converter.find_trouble()):
        return _refuse(trouble)

    library.store.directory.mkdir(parents=True, exist_ok=True)
    # it moves on from there without being copied
    target = tempfile.NamedTemporaryFile(
        dir=library.store.directory, prefix=f".work-{UPLOAD_PREFIX}", delete=False
    )
    path = Path(target.name)
    size = 0

    try:
        with target:
            while chunk := await file.read(CHUNK):
                size += len(chunk)

                if size > MAX_FILE_SIZE:
                    path.unlink()
                    return _refuse("too_large")

                await run_in_threadpool(target.write, chunk)
    except OSError as e:
        path.unlink(missing_ok=True)
        return _refuse(Trouble.UNKNOWN, e.strerror or "")

    return JSONResponse({"success": True, "job": library.upload(path, name).id})


@router.delete(
    "/model_library/jobs/{id}",
    summary="Stop a download",
    description="Stops a download, or forgets about one that is over.",
)
def cancel_job(request: Request, id: str) -> JSONResponse:
    if not request.app.model_library.cancel(id):
        return _refuse("missing", status_code=404)

    return JSONResponse({"success": True})


ModelId = Annotated[str, Field(pattern=ID_PATTERN)]


@router.delete(
    "/model_library/{id}",
    summary="Delete a model",
    description="""Deletes the file of a model. It has to be removed from the config
    before.""",
)
def delete_model(request: Request, id: ModelId) -> JSONResponse:
    if id in request.app.frigate_config.model_library.models:
        return _refuse("in_use", status_code=409)

    if not request.app.model_library.store.remove(id):
        return _refuse("missing", status_code=404)

    return JSONResponse({"success": True})
