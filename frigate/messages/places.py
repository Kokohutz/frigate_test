"""Notices when something crosses a line on a camera's picture, or gets into an area.

It judges like the page with the paths, which shows who has crossed a line that somebody
drew there.
"""

import math
from collections.abc import Iterator, Sequence
from itertools import pairwise

# as shares of the picture's width and height, with y downwards
Place = tuple[float, float]
Area = Sequence[Place]

# Who walks along a line may touch it again and again. It's only on the other side from
# this distance on, as a share of the picture's height
MARGIN = 0.02


class Line:
    """Notices when an object crosses a line."""

    def __init__(self, ends: Sequence[Place], aspect: float) -> None:
        """Prepare it.

        Args:
            ends: Where the line starts and ends. They must be two different places
            aspect: The width of the picture by its height
        """
        (self.x, self.y), (x, y) = ends
        self.aspect = aspect
        self.dx = (x - self.x) * aspect
        self.dy = y - self.y
        self.length = math.hypot(self.dx, self.dy)

        # on which side the object is for sure
        self.is_left: bool | None = None
        # when it touched the line, if it isn't far enough on the other side yet
        self.touched: float | None = None
        # when it was seen last, how far along the line, and how far to its left
        self.last = (0.0, 0.0, 0.0)

    def move(self, time: float, place: Place) -> tuple[float, bool] | None:
        """Go on to the next place of the object.

        Returns:
            If it's on the other side now: when it crossed the line, and whether that
            was to the left, seen from the line's start to its end
        """
        x, y = (place[0] - self.x) * self.aspect, place[1] - self.y
        along = (x * self.dx + y * self.dy) / self.length
        distance = (x * self.dy - y * self.dx) / self.length
        last_time, last_along, last_distance = self.last
        self.last = (time, along, distance)

        if self.is_left is None:
            self.is_left = distance > 0
        elif (distance > 0) != (last_distance > 0):
            share = last_distance / (last_distance - distance)

            if 0 <= last_along + (along - last_along) * share <= self.length:
                self.touched = last_time + (time - last_time) * share

        return self.settle() if abs(distance) >= MARGIN else None

    def settle(self) -> tuple[float, bool] | None:
        """Take the side it's on now for sure, like when it doesn't move on anymore."""
        is_left = self.last[2] > 0
        touched = self.touched if is_left != self.is_left else None
        self.touched, self.is_left = None, is_left
        return None if touched is None else (touched, is_left)


def is_inside(place: Place, area: Area) -> bool:
    """Tell whether a place is in an area, which is given by its corners."""
    x, y = place
    is_in = False

    for i, (x1, y1) in enumerate(area):
        x2, y2 = area[i - 1]

        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) / (y2 - y1) * (x2 - x1):
            is_in = not is_in

    return is_in


def split(
    start: Place, end: Place, areas: Sequence[Area]
) -> Iterator[tuple[float, bool]]:
    """Split the straight way between two places where it gets into an area or out of it.

    Yields:
        From which share of the way on it's inside of any of the areas, or outside
    """
    shares = sorted({0.0, *(s for area in areas for s in _edges(start, end, area))})

    for share, next_share in pairwise([*shares, 1.0]):
        middle = (share + next_share) / 2
        place = (
            start[0] + (end[0] - start[0]) * middle,
            start[1] + (end[1] - start[1]) * middle,
        )
        yield share, any(is_inside(place, area) for area in areas)


def _edges(start: Place, end: Place, area: Area) -> Iterator[float]:
    """Find where a straight way crosses the edges of an area, as shares of the way."""
    dx, dy = end[0] - start[0], end[1] - start[1]

    for i, (x1, y1) in enumerate(area):
        x2, y2 = area[i - 1]
        # on which sides of the way both ends of the edge are, and how far
        a = dx * (y1 - start[1]) - dy * (x1 - start[0])
        b = dx * (y2 - start[1]) - dy * (x2 - start[0])

        if (a > 0) == (b > 0):
            continue

        at = a / (a - b)
        x = x1 + (x2 - x1) * at - start[0]
        y = y1 + (y2 - y1) * at - start[1]
        share = x / dx if abs(dx) > abs(dy) else y / dy

        if 0 < share < 1:
            yield share
