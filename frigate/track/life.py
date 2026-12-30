"""Tells people and animals from what only looks like them.

A coat on a rack or a traffic cone looks the same in every picture. People and animals
don't, even while they stay where they are.
"""

from collections.abc import Collection
from typing import NamedTuple

import cv2
import numpy as np

Box = tuple[int, int, int, int]

# what moves all the time, if only a little
LIVING = frozenset(
    {
        "person",
        "bear",
        "bird",
        "cat",
        "cow",
        "deer",
        "dog",
        "fox",
        "goat",
        "horse",
        "kangaroo",
        "rabbit",
        "raccoon",
        "sheep",
        "skunk",
        "squirrel",
    }
)
# whatever looks this much like a living being is taken for one at once
CERTAIN_SCORE = 0.85
# something has moved if its box has less than this in common with the first one. The
# boxes of small objects tremble, which isn't a movement
MOVED_OVERLAP = 0.4

# Seconds to wait before comparing a place with what it looked like. Somebody who moves
# slowly should differ from what was there at first, so it isn't forgotten too soon
COMPARE_AFTER = 0.5
FORGET_AFTER = 4.0

# so small that the noise of cameras and videos averages out
WIDTH = 16
HEIGHT = 32
# how much brighter or darker a spot has to be, and the share of all spots
MIN_DIFFERENCE = 14.0
MIN_CHANGED = 0.1
# how often in a row it has to look different, as something may be in front of it for a
# moment
MIN_CHANGES = 2
# Somebody who walks past would make a coat rack look alive, so nothing is compared where
# others are, with some space around them. This much has to be left of a place
SPACE = 0.15
MIN_FREE = 0.5


class _Look(NamedTuple):
    """What a place looked like at some time."""

    time: float
    brightness: np.ndarray
    # where nobody else was
    is_free: np.ndarray


class LifeWatch:
    """Finds out whether an object is alive, by looking at its place again and again."""

    def __init__(self, label: str, box: Box) -> None:
        self.is_alive = label not in LIVING
        self._first_box = box
        self._place = box
        self._memory: _Look | None = None
        self._changes = 0
        self._compared_at = 0.0

    def is_doubtful(self, score: float) -> bool:
        """Whether it could still be a thing.

        Args:
            score: How sure the model is about what it is
        """
        return not self.is_alive and score < CERTAIN_SCORE

    def look(
        self, picture: np.ndarray, time: float, box: Box, others: Collection[Box]
    ) -> None:
        """Compare its place with what it looked like before.

        Args:
            picture: How bright each pixel is
            time: When the picture was taken
            box: Where the object is in it
            others: Where other living beings are
        """
        if self.is_alive:
            return

        if _overlap(box, self._first_box) < MOVED_OVERLAP:
            self.is_alive = True
            self._memory = None
            return

        memory = self._memory

        if memory is None:
            self._remember(picture, time, box, others)
            return

        if time - self._compared_at < COMPARE_AFTER:
            return

        self._compared_at = time
        look = _look_at(picture, time, self._place, others)

        if look is not None and _differs(memory, look):
            self._changes += 1
            self.is_alive = self._changes >= MIN_CHANGES
            return

        self._changes = 0

        if time - memory.time > FORGET_AFTER:
            self._remember(picture, time, box, others)

    def _remember(
        self, picture: np.ndarray, time: float, box: Box, others: Collection[Box]
    ) -> None:
        self._place = box
        self._memory = _look_at(picture, time, box, others)
        self._compared_at = time


def _look_at(
    picture: np.ndarray, time: float, box: Box, others: Collection[Box]
) -> _Look | None:
    height, width = picture.shape
    left, top = max(0, box[0]), max(0, box[1])
    right, bottom = min(width, box[2]), min(height, box[3])

    if right - left < 2 or bottom - top < 2:
        return None

    spots = cv2.resize(
        picture[top:bottom, left:right],
        (WIDTH, HEIGHT),
        interpolation=cv2.INTER_AREA,
    )
    x = left + (np.arange(WIDTH) + 0.5) * (right - left) / WIDTH
    y = top + (np.arange(HEIGHT) + 0.5) * (bottom - top) / HEIGHT
    is_free = np.ones((HEIGHT, WIDTH), bool)

    for other in others:
        dx = (other[2] - other[0]) * SPACE
        dy = (other[3] - other[1]) * SPACE
        is_free &= ~np.outer(
            (y > other[1] - dy) & (y < other[3] + dy),
            (x > other[0] - dx) & (x < other[2] + dx),
        )

    return _Look(time, spots.astype(np.float32), is_free)


def _differs(before: _Look, after: _Look) -> bool:
    """Whether something has changed, other than the light."""
    is_free = before.is_free & after.is_free

    if is_free.mean() < MIN_FREE:
        return False

    differences = (after.brightness - before.brightness)[is_free]
    differences -= np.median(differences)
    return bool((np.abs(differences) > MIN_DIFFERENCE).mean() >= MIN_CHANGED)


def _overlap(a: Box, b: Box) -> float:
    """What two boxes have in common, as a share of both together."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])

    if width <= 0 or height <= 0:
        return 0.0

    common = width * height
    size = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1])
    return common / (size - common)
