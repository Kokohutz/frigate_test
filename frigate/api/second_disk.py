"""Letting older recordings move to a second disk, and what to do if that doesn't work."""

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from peewee import Expression
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config.second_disk import tidy_path
from frigate.models import Recordings
from frigate.second_disk import get_second_disk, other_folders, out_of_reach
from frigate.second_disk.disk import SecondDisk
from frigate.second_disk.recordings import below

router = APIRouter(
    tags=[Tags.second_disk], dependencies=[Depends(require_role(["admin"]))]
)


class FolderRequest(BaseModel):
    path: str = Field(max_length=4096, description="A folder on the second disk")


def the_second_disk() -> SecondDisk:
    second_disk = get_second_disk()

    if second_disk is None:
        raise HTTPException(status_code=503, detail="Frigate is still starting")

    return second_disk


def check_deletable(recordings: Expression) -> None:
    """Answer with an error if some of these recordings can't be deleted now."""

    def are_some_in(folder: str) -> bool:
        return bool(Recordings.select().where(recordings, below(folder)).exists())

    # asking the disks takes longer than asking the database
    if any(map(are_some_in, other_folders())) and any(map(are_some_in, out_of_reach())):
        raise HTTPException(
            status_code=409,
            detail="Some of these recordings are on a disk that isn't connected",
        )


@router.get("/second_disk")
def get_status(second_disk: SecondDisk = Depends(the_second_disk)) -> JSONResponse:
    """Get what is on both disks, what moves right now, and what's wrong.

    All sizes are in MiB.
    """
    return JSONResponse(content=second_disk.status())


@router.get("/second_disk/disks")
def get_disks(second_disk: SecondDisk = Depends(the_second_disk)) -> JSONResponse:
    """Get the folders where another disk is mounted that could take recordings."""
    return JSONResponse(content=second_disk.find_disks())


@router.post("/second_disk/check")
def check_folder(
    body: FolderRequest, second_disk: SecondDisk = Depends(the_second_disk)
) -> JSONResponse:
    """Check whether older recordings could move to a folder. This doesn't change anything."""
    look = second_disk.examine(tidy_path(body.path))
    return JSONResponse(
        content={
            "problem": look.problem,
            "detail": look.detail,
            "space": asdict(look.space) if look.space else None,
        }
    )


@router.post("/second_disk/move")
def move_now(second_disk: SecondDisk = Depends(the_second_disk)) -> JSONResponse:
    """Move recordings that are old enough now, instead of at the hour in the settings."""
    second_disk.move_now()
    return _success("Moving recordings")


@router.post("/second_disk/look")
def look_again(second_disk: SecondDisk = Depends(the_second_disk)) -> JSONResponse:
    """Look now whether the second disk is connected, and return its status."""
    second_disk.look()
    second_disk.wake()
    return JSONResponse(content=second_disk.status())


@router.post("/second_disk/forget")
def forget(second_disk: SecondDisk = Depends(the_second_disk)) -> JSONResponse:
    """Give up the recordings on a disk that is gone for good.

    They are removed from the database. If there's another disk now, recordings move to
    that one.
    """
    if not second_disk.forget():
        return _failure("The recordings are still there")

    return _success("The recordings on the former disk are forgotten")


@router.post("/second_disk/take_over")
def take_over(second_disk: SecondDisk = Depends(the_second_disk)) -> JSONResponse:
    """Use a disk that another Frigate has used, such as a former installation.

    Its recordings stay there until the media sync deletes them.
    """
    if not second_disk.take_over():
        return _failure("This disk doesn't belong to another Frigate")

    return _success("Recordings move to this disk now")


def _success(message: str) -> JSONResponse:
    return JSONResponse(content={"success": True, "message": message})


def _failure(message: str, status_code: int = 409) -> Any:
    return JSONResponse(
        content={"success": False, "message": message}, status_code=status_code
    )
