"""Draws the picture of a message.

It's looked at on a phone, where somebody far away is only a few pixels tall. So there's
an enlarged part in a corner that shows who it is.
"""

import os
from typing import NamedTuple

import cv2
import numpy as np

from frigate.const import CLIPS_DIR
from frigate.models import Event
from frigate.util.file import get_event_thumbnail_bytes

QUALITY = 85
LARGEST_WIDTH = 1280

# in shares of the picture's size: what's smaller than this is shown enlarged, up to
# that size, but not by more than LARGEST_SCALE
SMALL = 0.4
INSET = 0.45
LARGEST_SCALE = 4.0
# what's shown around it, as a share of its size
SURROUNDINGS = 0.3
# The enlarged part gets that bright if it's darker, up to so many times brighter
BRIGHT = 190
MOST_LIGHT = 4.0

# as blue, green and red
COLOR = (250, 124, 92)
DARK = (30, 24, 20)
LIGHT = (255, 255, 255)

Box = tuple[int, int, int, int]


class Shot(NamedTuple):
    """A picture of a camera with somebody in it."""

    # the way that cameras deliver it, as YUV
    frame: np.ndarray
    # where they are: left, top, right and bottom
    box: Box


def draw(shot: Shot) -> bytes | None:
    """Draw the picture of a message as JPEG, None if that isn't possible."""
    image = cv2.cvtColor(shot.frame, cv2.COLOR_YUV2BGR_I420)
    height, width = image.shape[:2]
    box = shot.box

    if width > LARGEST_WIDTH:
        scale = LARGEST_WIDTH / width
        width, height = LARGEST_WIDTH, round(height * scale)
        image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
        box = _to_box(np.array(box) * scale)

    box = _to_box(np.clip(box, 0, (width, height, width, height)))
    left, top, right, bottom = box

    if right > left and bottom > top:
        # before there's a frame around it
        inset = _enlarge(image, box)
        thickness = max(2, round(height / 360))
        _draw_frame(image, _widen(box, thickness, width, height), COLOR, thickness)

        if inset is not None:
            _put_in_corner(image, inset, box, thickness)

    return _to_jpeg(image)


def load_picture(id: str) -> bytes | None:
    """Get what was saved of an object that has left already, None if there's nothing."""
    event = Event.get_or_none(Event.id == id)
    data = event and get_event_thumbnail_bytes(event)

    if not data:
        return None

    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    return None if image is None else _to_jpeg(image)


def load_snapshot(camera: str, id: str) -> bytes | None:
    """Get the whole picture that was saved of an event, None if there's nothing."""
    image = cv2.imread(os.path.join(CLIPS_DIR, f"{camera}-{id}-clean.webp"))
    return None if image is None else _to_jpeg(image)


def _to_jpeg(image: np.ndarray) -> bytes | None:
    is_drawn, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, QUALITY])
    return data.tobytes() if is_drawn else None


def _to_box(values: np.ndarray) -> Box:
    left, top, right, bottom = (int(value) for value in np.round(values))
    return left, top, right, bottom


def _widen(box: Box, by: int, width: int, height: int) -> Box:
    left, top, right, bottom = box
    return (
        max(0, left - by),
        max(0, top - by),
        min(width, right + by),
        min(height, bottom + by),
    )


def _draw_frame(
    image: np.ndarray, box: Box, color: tuple[int, int, int], thickness: int
) -> None:
    """Draw a frame that can be seen on every background."""
    start, end = box[:2], (box[2] - 1, box[3] - 1)
    cv2.rectangle(image, start, end, DARK, thickness + 2)
    cv2.rectangle(image, start, end, color, thickness)


def _enlarge(image: np.ndarray, box: Box) -> np.ndarray | None:
    """Enlarge what's in a box, None if it's large enough."""
    height, width = image.shape[:2]
    left, top, right, bottom = box

    if right - left > SMALL * width or bottom - top > SMALL * height:
        return None

    around = round(max(right - left, bottom - top) * SURROUNDINGS)
    left, top, right, bottom = _widen(box, around, width, height)
    scale = min(
        LARGEST_SCALE,
        INSET * height / (bottom - top),
        INSET * width / (right - left),
    )

    if scale <= 1:
        return None

    size = round((right - left) * scale), round((bottom - top) * scale)
    part = cv2.resize(
        image[top:bottom, left:right], size, interpolation=cv2.INTER_CUBIC
    )
    # nearly the brightest, so that a lamp doesn't matter
    light = np.percentile(part, 98)
    return cv2.convertScaleAbs(
        part, alpha=min(MOST_LIGHT, max(1.0, BRIGHT / max(1.0, light)))
    )


def _put_in_corner(
    image: np.ndarray, inset: np.ndarray, box: Box, thickness: int
) -> None:
    """Put a picture into the corner that's farthest away from a box."""
    height, width = image.shape[:2]
    inset_height, inset_width = inset.shape[:2]
    margin = 4 * thickness
    is_left = box[0] + box[2] > width
    is_top = box[1] + box[3] > height
    left = margin if is_left else width - margin - inset_width
    top = margin if is_top else height - margin - inset_height
    right, bottom = left + inset_width, top + inset_height

    if (
        left < box[2] + margin
        and right > box[0] - margin
        and top < box[3] + margin
        and bottom > box[1] - margin
    ):
        # it would cover them
        return

    image[top:bottom, left:right] = inset
    frame = _widen((left, top, right, bottom), thickness, width, height)
    _draw_frame(image, frame, LIGHT, thickness)
