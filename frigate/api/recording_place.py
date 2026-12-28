"""Where recordings are, and where new ones go."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config.second_disk import tidy_path
from frigate.recording_place import get_places
from frigate.recording_place.places import RecordingPlaces

router = APIRouter(
    tags=[Tags.recording_place], dependencies=[Depends(require_role(["admin"]))]
)


class PlaceRequest(BaseModel):
    path: str = Field(max_length=4096, description="A folder for recordings")


def the_places() -> RecordingPlaces:
    places = get_places()

    if places is None:
        raise HTTPException(status_code=503, detail="Frigate is still starting")

    return places


@router.get("/recording_place")
def get_status(places: RecordingPlaces = Depends(the_places)) -> JSONResponse:
    """Get the folders with recordings, and the disks that new ones could go to.

    All sizes are in MiB.
    """
    return JSONResponse(
        content=places.status(),
        # it has to be right immediately after somebody has saved another folder
        headers={"Cache-Control": "no-store"},
    )


@router.post("/recording_place/check")
def check_folder(
    body: PlaceRequest, places: RecordingPlaces = Depends(the_places)
) -> JSONResponse:
    """Check whether new recordings could go to a folder. This doesn't change anything."""
    look = places.examine(tidy_path(body.path))
    return JSONResponse(
        content={
            "problem": look.problem,
            "detail": look.detail,
            "space": asdict(look.space) if look.space else None,
        }
    )
