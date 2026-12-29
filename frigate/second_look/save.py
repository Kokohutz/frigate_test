"""Saves objects that were found in recordings, just like those that were found live."""

import logging
import os
import random
import string
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

import cv2
import numpy as np
from peewee import SQL, fn

from frigate.config import CameraConfig, FfmpegConfig
from frigate.const import CLIPS_DIR, STREAM_TYPE_MAIN, THUMB_DIR
from frigate.habits.keeper import HabitKeeper, Visit
from frigate.models import Event, Recordings, ReviewSegment, Timeline
from frigate.review.types import SeverityEnum
from frigate.second_look.findings import Finding
from frigate.second_look.looks import Area
from frigate.second_look.objects import MAX_DELAY, FoundObject, KnownObject, Sighting
from frigate.util.image import (
    calculate_16_9_crop,
    calculate_region,
    get_image_from_recording,
    get_snapshot_bytes,
    write_image,
)

logger = logging.getLogger(__name__)

# what tells these objects from others
FOUND_BY = "second_look"

THUMB_HEIGHT = 175
REVIEW_THUMB_HEIGHT = 180
REVIEW_THUMB_QUALITY = 60
# seconds between two things that belong to the same review item
REVIEW_GAP = 10.0


class NoPicture(Exception):
    """There's no picture of an object, for example because it was deleted since."""


def load_known(camera: str, start: float, end: float) -> list[KnownObject]:
    """Get the objects that were on a camera around some time.

    Args:
        camera: The camera's name
        start: When the time starts
        end: When the time ends

    Returns:
        What was found live or in an earlier look
    """
    query = (
        Event.select(
            Event.id,
            Event.label,
            Event.start_time,
            Event.end_time,
            Event.data,
        )
        .where(
            (Event.camera == camera)
            & (Event.start_time <= end + MAX_DELAY)
            & (fn.COALESCE(Event.end_time, end) >= start - MAX_DELAY)
        )
        .dicts()
    )
    known = []

    for row in cast(Iterable[dict[str, Any]], query):
        data = row["data"] or {}

        # sounds, and what others have added, aren't in the picture
        if data.get("type") != "object":
            continue

        path = [(time, x, y) for (x, y), time in data.get("path_data") or []]

        if not path and data.get("box"):
            # it never left its place
            x, y, w, h = data["box"]
            path = [(row["start_time"], x + w / 2, y + h)]

        known.append(
            KnownObject(
                row["label"],
                row["start_time"],
                # still there
                row["end_time"] or end + MAX_DELAY,
                path,
                row["id"],
                data.get("found_by"),
            )
        )

    return known


def count_found(since: float) -> int:
    """Count the objects that a second look has found.

    Args:
        since: The time from which on they count

    Returns:
        How many there are
    """
    return int(
        Event.select()
        .where(
            (Event.start_time > since)
            & (fn.json_extract(Event.data, "$.found_by") == FOUND_BY)
        )
        .count()
    )


def save_finding(
    finding: Finding,
    camera_config: CameraConfig,
    ffmpeg: FfmpegConfig,
    habits: HabitKeeper,
) -> str:
    """Save an object with its pictures, and make it show up for review.

    Args:
        finding: The object
        camera_config: The settings of the camera that has recorded it
        ffmpeg: How to run ffmpeg
        habits: What's usual in front of the camera

    Returns:
        The id of the new object

    Raises:
        NoPicture: The recording can't be read anymore
    """
    obj = finding.obj
    camera = str(camera_config.name)
    picture = _get_picture(camera, obj.best, ffmpeg)
    id = _make_id(obj.start)
    unusual = habits.look_back(
        camera_config, Visit(obj.label, obj.start, obj.end, _get_path(obj))
    )

    if finding.has_snapshot:
        write_image(
            os.path.join(CLIPS_DIR, f"{camera}-{id}-clean.webp"),
            picture,
            [int(cv2.IMWRITE_WEBP_QUALITY), camera_config.snapshots.quality],
        )

    _write_thumbnail(os.path.join(THUMB_DIR, camera, f"{id}.webp"), picture, obj.best)
    Event.insert(
        {
            Event.id: id,
            Event.label: obj.label,
            Event.camera: camera,
            Event.start_time: obj.start,
            Event.end_time: obj.end,
            Event.zones: finding.zones,
            Event.has_clip: finding.has_clip,
            Event.has_snapshot: finding.has_snapshot,
            Event.data: {
                **_describe(finding, camera_config),
                **({"unusual": unusual} if unusual else {}),
            },
        }
    ).execute()

    for kind, sighting in (("visible", obj.sightings[0]), ("gone", obj.sightings[-1])):
        Timeline.insert(
            {
                Timeline.timestamp: sighting.time,
                Timeline.camera: camera,
                Timeline.source: "tracked_object",
                Timeline.source_id: id,
                Timeline.class_type: kind,
                Timeline.data: _describe_moment(obj, sighting, camera_config),
            }
        ).execute()

    noted = [{"id": id, "label": obj.label, **unusual}] if unusual else []

    if finding.severity is not None and not _add_to_review(id, finding, camera, noted):
        _add_review_item(id, finding, finding.severity, camera, picture, noted)

    _keep_recordings(camera, obj)
    return id


def save_longer(
    finding: Finding, id: str, camera_config: CameraConfig, shift: float = 0.0
) -> None:
    """Note that a known object was there for longer than it was seen before.

    Args:
        finding: Where it was before it was noticed, or after it was lost
        id: The id of the known object
        camera_config: The settings of the camera that has recorded it
        shift: How many seconds later something is in the recordings than the known
            object says
    """
    obj = finding.obj
    camera = str(camera_config.name)
    event: Event | None = Event.get_or_none(Event.id == id)

    if event is None:
        return

    data = event.data
    data["path_data"] = sorted(
        [*(data.get("path_data") or []), *_get_path(obj, shift)],
        key=lambda point: point[1],
    )
    start = cast(float, event.start_time)
    # what's still there has no end yet
    end = cast(float | None, event.end_time)
    Event.update(
        start_time=min(start, obj.start),
        end_time=None if end is None else max(end, obj.end),
        zones=_with(event.zones, *finding.zones),
        has_clip=event.has_clip or finding.has_clip,
        data=data,
    ).where(Event.id == id).execute()

    for kind, sighting, is_outside in (
        ("visible", obj.sightings[0], obj.start < start),
        ("gone", obj.sightings[-1], end is not None and obj.end > end),
    ):
        if is_outside:
            Timeline.update(
                timestamp=sighting.time,
                data=_describe_moment(obj, sighting, camera_config),
            ).where(
                (Timeline.source_id == id) & (Timeline.class_type == kind)
            ).execute()

    _add_to_review(id, finding, camera, [])
    _keep_recordings(camera, obj)


def _make_id(time: float) -> str:
    letters = random.choices(string.ascii_lowercase + string.digits, k=6)
    return f"{time}-{''.join(letters)}"


def _keep_recordings(camera: str, obj: FoundObject) -> None:
    """Note that something is in the recordings, as others may be deleted early."""
    Recordings.update(objects=fn.COALESCE(Recordings.objects, 0) + 1).where(
        (Recordings.camera == camera)
        & (Recordings.start_time <= obj.end)
        & (Recordings.end_time >= obj.start)
    ).execute()


def _get_picture(camera: str, sighting: Sighting, ffmpeg: FfmpegConfig) -> np.ndarray:
    """Get the picture in which an object was seen."""
    recording = (
        Recordings.select()
        .where(
            (Recordings.camera == camera)
            & (Recordings.stream_type == STREAM_TYPE_MAIN)
            & (Recordings.start_time <= sighting.time)
            & (Recordings.end_time >= sighting.time)
        )
        .order_by(Recordings.start_time.desc())
        .first()
    )

    if recording is None:
        raise NoPicture(f"There's no recording of {camera} at {sighting.time}")

    # it's the first picture that isn't before that time, so it mustn't be too late
    offset = max(0.0, round(sighting.time - recording.start_time - 0.001, 3))
    data = get_image_from_recording(ffmpeg, recording.path, offset, "bmp")
    picture = (
        None
        if data is None
        else cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    )

    if picture is None:
        raise NoPicture(f"There's no picture in {recording.path}")

    return picture


def _write_thumbnail(path: str, picture: np.ndarray, sighting: Sighting) -> None:
    height, width = picture.shape[:2]
    data, _ = get_snapshot_bytes(
        picture,
        sighting.time,
        "webp",
        crop=True,
        height=THUMB_HEIGHT,
        label="",
        box=_in_pixels(sighting.box, height, width),
        score=None,
        area=None,
        attributes=None,
        color=(0, 0, 0),
    )

    if data is not None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(data)


def _describe(finding: Finding, camera_config: CameraConfig) -> dict[str, Any]:
    """Collect what else is known about an object, in the form of live detection."""
    obj = finding.obj
    best = obj.best
    height, width = camera_config.frame_shape
    left, top, right, bottom = _in_pixels(best.box, height, width)
    return {
        "type": "object",
        "found_by": FOUND_BY,
        "box": _position_and_size(best.box),
        "region": _find_region(best.box, camera_config),
        "score": round(best.score, 4),
        "top_score": round(obj.score, 4),
        "attributes": [],
        "snapshot_clean": finding.has_snapshot,
        "snapshot_frame_time": best.time,
        "snapshot_area": (right - left) * (bottom - top),
        "snapshot_estimated_speed": 0,
        "average_estimated_speed": 0,
        "velocity_angle": 0,
        "max_severity": finding.severity and finding.severity.value,
        "path_data": _get_path(obj),
    }


def _get_path(obj: FoundObject, shift: float = 0.0) -> list[list[Any]]:
    """Get where an object stood, and when in the time of live detection."""
    return [
        [[round((left + right) / 2, 4), round(bottom, 4)], time - shift]
        for time, _, (left, _, right, bottom) in obj.sightings
    ]


def _describe_moment(
    obj: FoundObject, sighting: Sighting, camera_config: CameraConfig
) -> dict[str, Any]:
    """Describe an object at some time, for its details."""
    return {
        "box": _position_and_size(sighting.box),
        "label": obj.label,
        "sub_label": None,
        "region": _find_region(sighting.box, camera_config),
        "attribute": "",
        "score": round(sighting.score, 4),
        "computed_score": round(obj.score, 4),
        "top_score": round(obj.score, 4),
    }


def _add_to_review(
    id: str, finding: Finding, camera: str, unusual: list[dict[str, Any]]
) -> bool:
    """Add an object to the review item at that time, if there is one.

    That's also what keeps the recordings from being deleted early.
    """
    obj = finding.obj
    item = (
        ReviewSegment.select()
        .where(
            (ReviewSegment.camera == camera)
            & (ReviewSegment.start_time <= obj.end + REVIEW_GAP)
            & (ReviewSegment.end_time >= obj.start - REVIEW_GAP)
        )
        .order_by(SQL("ABS(start_time - ?)", [obj.start]))
        .first()
    )

    if item is None or finding.severity is None:
        return False

    data = item.data
    data["detections"] = _with(data.get("detections"), id)
    data["objects"] = _with(data.get("objects"), obj.label)
    data["zones"] = _with(data.get("zones"), *finding.zones)
    data["unusual"] = [*(data.get("unusual") or []), *unusual]
    ReviewSegment.update(
        start_time=min(item.start_time, obj.start),
        end_time=max(item.end_time, obj.end),
        severity=(
            SeverityEnum.alert.value
            if finding.severity == SeverityEnum.alert
            else item.severity
        ),
        data=data,
    ).where(ReviewSegment.id == item.id).execute()
    return True


def _add_review_item(
    id: str,
    finding: Finding,
    severity: SeverityEnum,
    camera: str,
    picture: np.ndarray,
    unusual: list[dict[str, Any]],
) -> None:
    """Make an object show up for review.

    Nobody gets a notification about it, as it's long over.
    """
    obj = finding.obj
    review_id = _make_id(obj.start)
    thumb_path = os.path.join(CLIPS_DIR, f"review/thumb-{camera}-{review_id}.webp")
    _write_review_thumbnail(thumb_path, picture, obj.best.box)
    ReviewSegment.insert(
        {
            ReviewSegment.id: review_id,
            ReviewSegment.camera: camera,
            ReviewSegment.start_time: obj.start,
            ReviewSegment.end_time: obj.end,
            ReviewSegment.severity: severity.value,
            ReviewSegment.thumb_path: thumb_path,
            ReviewSegment.data: {
                "detections": [id],
                "objects": [obj.label],
                "verified_objects": [],
                "sub_labels": [],
                "zones": finding.zones,
                "audio": [],
                "unusual": unusual,
                "classification_state_changes": [],
                "thumb_time": obj.best.time,
                "metadata": None,
            },
        }
    ).execute()


def _write_review_thumbnail(path: str, picture: np.ndarray, box: Area) -> None:
    height, width = picture.shape[:2]
    region = calculate_16_9_crop(picture.shape, *_in_pixels(box, height, width))

    if region is not None:
        picture = picture[region[1] : region[3], region[0] : region[2]]

    height, width = picture.shape[:2]
    small = cv2.resize(
        picture,
        (REVIEW_THUMB_HEIGHT * width // height, REVIEW_THUMB_HEIGHT),
        interpolation=cv2.INTER_AREA,
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)

    if not write_image(
        path, small, [int(cv2.IMWRITE_WEBP_QUALITY), REVIEW_THUMB_QUALITY]
    ):
        logger.error("Failed to write review thumbnail to %s", path)


def _with(values: list[str] | None, *more: str) -> list[str]:
    """Add values that aren't in a list yet."""
    return list(dict.fromkeys([*(values or []), *more]))


def _in_pixels(box: Area, height: int, width: int) -> tuple[int, int, int, int]:
    return (
        round(box[0] * width),
        round(box[1] * height),
        min(width - 1, round(box[2] * width)),
        min(height - 1, round(box[3] * height)),
    )


def _position_and_size(box: Area) -> list[float]:
    left, top, right, bottom = box
    return [round(v, 4) for v in (left, top, right - left, bottom - top)]


def _find_region(box: Area, camera_config: CameraConfig) -> list[float]:
    """Choose the part of the picture around an object that details show."""
    height, width = camera_config.frame_shape
    left, top, right, bottom = calculate_region(
        camera_config.frame_shape, *_in_pixels(box, height, width), 320
    )
    return _position_and_size(
        (left / width, top / height, right / width, bottom / height)
    )
