"""Adds to the review list what was only found later, in recordings.

Nobody gets a notification about it, unless whoever adds it sends one.
"""

import logging
import os
import random
import string
from collections.abc import Iterable, Sequence
from typing import Any, NamedTuple

import cv2
import numpy as np
from peewee import SQL

from frigate.config import FfmpegConfig
from frigate.const import CLIPS_DIR, STREAM_TYPE_MAIN
from frigate.models import Recordings, ReviewSegment
from frigate.review.types import SeverityEnum
from frigate.util.image import (
    calculate_16_9_crop,
    get_image_from_recording,
    write_image,
)

logger = logging.getLogger(__name__)

THUMB_HEIGHT = 180
THUMB_QUALITY = 60
# seconds between two things that belong to the same review item
GAP = 10.0


class NoPicture(Exception):
    """There's no picture of that moment, for example because it was deleted since."""


class LateFind(NamedTuple):
    """Something that was found in a recording."""

    start: float
    end: float
    severity: SeverityEnum
    # the ids of the events of objects. Those of sounds aren't in any review item, so that
    # nobody takes them for objects
    detections: Sequence[str] = ()
    objects: Sequence[str] = ()
    sounds: Sequence[str] = ()
    zones: Sequence[str] = ()
    # what's so special about it, see frigate.habits
    unusual: Sequence[dict[str, Any]] = ()
    # seconds to other things that it belongs to
    gap: float = GAP


class Change(NamedTuple):
    """What a review item was like before and after something was added to it."""

    before: dict[str, Any]
    after: dict[str, Any]


def make_id(time: float) -> str:
    """Make an id for something that has started at some time."""
    letters = random.choices(string.ascii_lowercase + string.digits, k=6)
    return f"{time}-{''.join(letters)}"


def add_values(values: Iterable[str] | None, *more: str) -> list[str]:
    """Add values that aren't in a list yet."""
    return list(dict.fromkeys([*(values or []), *more]))


def read_picture(camera: str, time: float, ffmpeg: FfmpegConfig) -> np.ndarray:
    """Get the picture that a camera has recorded at some time.

    Raises:
        NoPicture: There's none anymore
    """
    recording = (
        Recordings.select()
        .where(
            (Recordings.camera == camera)
            & (Recordings.stream_type == STREAM_TYPE_MAIN)
            & (Recordings.start_time <= time)
            & (Recordings.end_time >= time)
        )
        .order_by(Recordings.start_time.desc())
        .first()
    )

    if recording is None:
        raise NoPicture(f"There's no recording of {camera} at {time}")

    # it's the first picture that isn't before that time, so it mustn't be too late
    return decode_picture(
        recording.path, max(0.0, time - recording.start_time - 0.001), ffmpeg
    )


def decode_picture(
    path: str, offset: float, ffmpeg: FfmpegConfig, height: int | None = None
) -> np.ndarray:
    """Get the first picture of a recording that isn't before some time in it.

    Args:
        path: The recording
        offset: Seconds since its start
        ffmpeg: How to run ffmpeg
        height: Make the picture smaller if it's taller

    Raises:
        NoPicture: The recording can't be read
    """
    data = get_image_from_recording(ffmpeg, path, round(offset, 3), "bmp", height)
    picture = (
        None
        if data is None
        else cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    )

    if picture is None:
        raise NoPicture(f"There's no picture in {path}")

    return picture


def is_going_on(camera: str, found: LateFind) -> bool:
    """Tell whether something belongs to the review item that hasn't ended yet.

    Only frigate.review.maintainer can add it to that one.
    """
    return bool(
        ReviewSegment.select()
        .where(
            (ReviewSegment.camera == camera)
            & (ReviewSegment.start_time <= found.end + found.gap)
            & ReviewSegment.end_time.is_null()
        )
        .exists()
    )


def add_to_review(camera: str, found: LateFind) -> Change | None:
    """Add something to the review item at that time, if there's one that has ended.

    That's also what keeps the recordings from being deleted early.

    Returns:
        What has become of the item, or None if there isn't any
    """
    item = (
        ReviewSegment.select()
        .where(
            (ReviewSegment.camera == camera)
            & (ReviewSegment.start_time <= found.end + found.gap)
            & (ReviewSegment.end_time >= found.start - found.gap)
        )
        .order_by(SQL("ABS(start_time - ?)", [found.start]))
        .first()
    )

    if item is None:
        return None

    data = item.data
    changed = {
        "start_time": min(item.start_time, found.start),
        "end_time": max(item.end_time, found.end),
        "severity": (
            SeverityEnum.alert.value
            if found.severity == SeverityEnum.alert
            else item.severity
        ),
        "data": {
            **data,
            "detections": add_values(data.get("detections"), *found.detections),
            "objects": add_values(data.get("objects"), *found.objects),
            "audio": add_values(data.get("audio"), *found.sounds),
            "zones": add_values(data.get("zones"), *found.zones),
            "unusual": [*(data.get("unusual") or []), *found.unusual],
        },
    }
    before = {
        name: getattr(item, name)
        for name in ("id", "camera", "thumb_path", *changed.keys())
    }
    ReviewSegment.update(**changed).where(ReviewSegment.id == item.id).execute()
    return Change(before, {**before, **changed})


def add_review_item(
    camera: str,
    found: LateFind,
    picture: np.ndarray,
    time: float,
    area: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """Make something show up for review.

    Args:
        camera: The camera's name
        found: What was found
        picture: What it looked like
        time: When that was
        area: The part of the picture that has to be seen: left, top, right and bottom
            in pixels

    Returns:
        The new item
    """
    id = make_id(found.start)
    path = get_thumbnail_path(camera, id)
    write_thumbnail(path, picture, area)
    item = {
        "id": id,
        "camera": camera,
        "start_time": found.start,
        "end_time": found.end,
        "severity": found.severity.value,
        "thumb_path": path,
        "data": {
            "detections": list(found.detections),
            "objects": list(found.objects),
            "verified_objects": [],
            "sub_labels": [],
            "zones": list(found.zones),
            "audio": list(found.sounds),
            "unusual": list(found.unusual),
            "classification_state_changes": [],
            "thumb_time": time,
            "metadata": None,
        },
    }
    ReviewSegment.insert(**item).execute()
    return item


def get_thumbnail_path(camera: str, id: str) -> str:
    """Tell where the picture of a review item is."""
    return os.path.join(CLIPS_DIR, f"review/thumb-{camera}-{id}.webp")


def write_thumbnail(
    path: str, picture: np.ndarray, area: tuple[int, int, int, int] | None = None
) -> None:
    """Save the picture of a review item.

    Args:
        path: Where to save it
        picture: The whole picture
        area: The part of it that has to be seen
    """
    region = calculate_16_9_crop(picture.shape, *area) if area else None

    if region is not None:
        picture = picture[region[1] : region[3], region[0] : region[2]]

    height, width = picture.shape[:2]
    small = cv2.resize(
        picture,
        (THUMB_HEIGHT * width // height, THUMB_HEIGHT),
        interpolation=cv2.INTER_AREA,
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)

    if not write_image(path, small, [int(cv2.IMWRITE_WEBP_QUALITY), THUMB_QUALITY]):
        logger.error("Failed to write review thumbnail to %s", path)
