"""Makes a small picture of somebody that can stay when the recordings are gone."""

import cv2
import numpy as np

from frigate.models import Event
from frigate.names.kinds import PEOPLE, kind_of
from frigate.util.file import get_event_thumbnail_bytes, load_event_snapshot_image

# twice as large as it's ever shown, for screens with small pixels
SIDE = 192
QUALITY = 80

# how much of a standing person's height shows the head and the shoulders
PORTRAIT = 0.45
# of somebody who sits or bends down, it takes nearly everything
CROUCHING = 0.8
# from further away, a face is only a few dots, and the whole person tells more
MIN_PORTRAIT = 48
# some space around it, as a share of its size
MARGIN = 0.05


def make_picture(event: Event) -> bytes | None:
    """Cut somebody out of the picture that was saved of them.

    Args:
        event: Where they were seen

    Returns:
        A square picture as WebP, or None if there's none
    """
    picture, is_clean = load_event_snapshot_image(event, clean_only=True)
    box = (event.data or {}).get("box")

    if picture is None or not is_clean or not box:
        # it's cut out already
        thumbnail = get_event_thumbnail_bytes(event)
        picture = (
            None
            if thumbnail is None
            else cv2.imdecode(np.frombuffer(thumbnail, np.uint8), cv2.IMREAD_COLOR)
        )

        if picture is None:
            return None

        height, width = picture.shape[:2]
        area = _fit((width - min(width, height)) / 2, 0, height, width, height)
    else:
        height, width = picture.shape[:2]
        x, y, w, h = box
        area = choose_area(
            kind_of(str(event.label)) == PEOPLE,
            (x * width, y * height, w * width, h * height),
            width,
            height,
        )

    left, top, side = area
    cut = picture[top : top + side, left : left + side]
    scaled = cv2.resize(
        cut,
        (SIDE, SIDE),
        interpolation=cv2.INTER_AREA if side > SIDE else cv2.INTER_CUBIC,
    )
    is_done, data = cv2.imencode(
        ".webp", scaled, [int(cv2.IMWRITE_WEBP_QUALITY), QUALITY]
    )
    return data.tobytes() if is_done else None


def choose_area(
    is_person: bool,
    box: tuple[float, float, float, float],
    width: int,
    height: int,
) -> tuple[int, int, int]:
    """Decide what the small picture shows.

    Args:
        is_person: Whether there's a face at the top
        box: Where somebody is in pixels: left, top, width, height
        width: Width of the whole picture
        height: Its height

    Returns:
        The left and the top side of a square, and how large it is
    """
    x, y, w, h = box
    portrait = max(h * PORTRAIT, min(w, h) * CROUCHING)

    if is_person and portrait >= MIN_PORTRAIT:
        side = portrait * (1 + 2 * MARGIN)
        return _fit(x + (w - side) / 2, y - portrait * MARGIN, side, width, height)

    side = max(w, h) * (1 + 2 * MARGIN)
    return _fit(x + (w - side) / 2, y + (h - side) / 2, side, width, height)


def _fit(
    left: float, top: float, side: float, width: int, height: int
) -> tuple[int, int, int]:
    """Move a square so that it's inside of the picture."""
    size = max(1, min(round(side), width, height))
    return (
        min(max(0, round(left)), width - size),
        min(max(0, round(top)), height - size),
        size,
    )
