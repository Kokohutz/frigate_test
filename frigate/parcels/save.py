"""Finds out what has happened to packages, and saves that like a tracked object."""

from collections.abc import Iterable, Sequence
from typing import NamedTuple

from frigate.config import CameraConfig, FfmpegConfig
from frigate.models import Event
from frigate.parcels.answers import PlaceBody
from frigate.parcels.kinds import LEFT, TAKEN
from frigate.second_look.findings import judge
from frigate.second_look.looks import Area
from frigate.second_look.objects import FoundObject, Sighting
from frigate.second_look.save import save_finding

# what tells these from other objects
FOUND_BY = "packages"

# How much more certain it has to be that there's a package than it was before, or the
# other way around
MIN_CHANGE = 0.5
# Several people may have been there at the same time. What overlaps this much was found
# twice
SAME_PLACE = 0.3


class Visit(NamedTuple):
    """The time when somebody was there."""

    id: str
    # when the closest pictures were taken, in the time of the recordings
    before: float
    after: float


class Change(NamedTuple):
    """Something that somebody has left or taken."""

    label: str
    box: Area
    certainty: float


def find_changes(places: Iterable[PlaceBody]) -> list[Change]:
    """Tell which of the changed places are about packages."""
    return [
        Change(
            LEFT if place.after > place.before else TAKEN,
            place.box,
            max(place.before, place.after),
        )
        for place in places
        if abs(place.after - place.before) >= MIN_CHANGE
    ]


def save_changes(
    visit: Visit,
    changes: Sequence[Change],
    camera_config: CameraConfig,
    ffmpeg: FfmpegConfig,
) -> list[str]:
    """Save what hasn't been found before.

    Args:
        visit: When it has happened
        changes: What somebody has left or taken
        camera_config: The settings of the camera
        ffmpeg: How to run ffmpeg

    Returns:
        The ids of the new objects

    Raises:
        NoPicture: The recording can't be read anymore
    """
    ids = []

    for change in changes:
        if _is_known(visit, change, str(camera_config.name)):
            continue

        # it can only be seen on one side of the visit
        certain = [0.0, change.certainty]
        scores = certain if change.label == LEFT else certain[::-1]
        obj = FoundObject(
            change.label,
            [
                Sighting(time, score, change.box)
                for time, score in zip((visit.before, visit.after), scores)
            ],
        )
        finding = judge(obj, camera_config, is_wanted=True)
        assert finding is not None
        ids.append(
            save_finding(
                finding,
                camera_config,
                ffmpeg,
                found_by=FOUND_BY,
                more={
                    "score": round(change.certainty, 4),
                    "top_score": round(change.certainty, 4),
                    "visitor": visit.id,
                    # It hasn't moved, and it's news from the beginning on, unlike a car
                    # that was parked there before it was noticed
                    "path_data": [[_get_foot(change.box), visit.before]],
                },
            )
        )

    return ids


def _get_foot(box: Area) -> tuple[float, float]:
    """Get the middle of the lower side, which is where things are."""
    return round((box[0] + box[2]) / 2, 4), round(box[3], 4)


def _is_known(visit: Visit, change: Change, camera: str) -> bool:
    """Whether the same was found already, after the visit of somebody else."""
    others = Event.select(Event.data).where(
        Event.camera == camera,
        Event.label == change.label,
        Event.start_time <= visit.after,
        Event.end_time >= visit.before,
    )
    return any(
        _overlap(change.box, (x, y, x + width, y + height)) >= SAME_PLACE
        for x, y, width, height in (
            (other.data or {}).get("box") or (0, 0, 0, 0) for other in others
        )
    )


def _overlap(one: Area, other: Area) -> float:
    """Tell which share of two boxes together is in both of them."""
    width = min(one[2], other[2]) - max(one[0], other[0])
    height = min(one[3], other[3]) - max(one[1], other[1])
    both = max(0.0, width) * max(0.0, height)
    sizes = [(box[2] - box[0]) * (box[3] - box[1]) for box in (one, other)]
    return both / max(1e-9, sum(sizes) - both)
