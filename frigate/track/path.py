"""The way that an object takes through the picture."""

import math
from collections import deque
from statistics import median

# a place on the way, as shares of the width and the height of the picture, and when
PathPoint = tuple[tuple[float, float], float]

# there's a new point at least each time that an object went on this far, as a share
# of the longer side of the picture
LONGEST_STEP = 0.057

# how far the line may be from where the object was. Nobody sees less than that, and
# boxes aren't more exact than a part of their height.
MIN_ERROR = 0.005
ERROR_OF_HEIGHT = 0.12

# how many places to remember at most since the last point
MAX_PENDING = 100

# a box shorter than this part of the usual height may not show the whole object
WHOLE_HEIGHT = 0.8
# how much of what a box has lost must be missing at its lower end
CUT_BELOW = 0.6
# how long something in front of it is believed, in seconds
LONGEST_CUT = 6.0

# which objects keep their height, so the place of their feet is known if they're covered
UPRIGHT = {"person"}


class PathRecorder:
    """Notes the way of an object with few points, which only ever get more.

    A point is noted wherever a straight line at an even pace would be too far from
    where the object really was.
    """

    def __init__(self, label: str, width: int, height: int) -> None:
        self.points: list[PathPoint] = []
        self.width = width
        self.height = height
        self.is_upright = label in UPRIGHT
        # the last places in pixels, before a single wrong one is left out
        self.recent: deque[tuple[float, float, float]] = deque(maxlen=3)
        # where it was since the last point
        self.pending: list[tuple[float, float, float]] = []
        self.last: tuple[float, float, float] | None = None
        self.heights: deque[int] = deque(maxlen=9)
        self.bottom = 0.0
        self.short_since: float | None = None

    def add(self, box: tuple[int, int, int, int], time: float) -> bool:
        """Note where an object was seen.

        Returns:
            Whether there's a new point
        """
        if self.recent and time <= self.recent[-1][2]:
            return False

        self.recent.append(((box[0] + box[2]) / 2, self._find_feet(box, time), time))

        if len(self.recent) == 1:
            return self._move_to(self.recent[0])

        if len(self.recent) == 2:
            return False

        # one that is out of line with those around it is wrong
        return self._move_to(
            (
                median(x for x, _, _ in self.recent),
                median(y for _, y, _ in self.recent),
                self.recent[1][2],
            )
        )

    def finish(self) -> bool:
        """Note where an object was at last.

        Returns:
            Whether there's a new point
        """
        is_new = len(self.recent) > 1 and self._move_to(self.recent[-1])

        if not self.pending:
            return is_new

        end = self.pending[-1]
        last = self.last
        assert last is not None
        error = self._allowed_error()

        if math.dist(last[:2], end[:2]) < error:
            return is_new

        # it may have stood there for a while already
        arrived = next(
            place for place in self.pending if math.dist(place[:2], end[:2]) < error
        )
        self._note((end[0], end[1], arrived[2]))
        self.pending = []
        return True

    def _find_feet(self, box: tuple[int, int, int, int], time: float) -> float:
        """Tell where an object stands, even if something is in front of its feet."""
        _, top, _, bottom = box
        height = bottom - top

        usual = median(self.heights) if len(self.heights) >= 3 else 0

        if not self.is_upright or height >= WHOLE_HEIGHT * usual:
            self.heights.append(height)
            self.bottom = bottom
            self.short_since = None
            return bottom

        if self.short_since is None:
            self.short_since = time

        if time - self.short_since > LONGEST_CUT:
            # that's how high it is now
            self.heights.clear()
            return bottom

        # someone who bends down gets shorter at the upper end
        is_cut = self.bottom - bottom > CUT_BELOW * (usual - height)
        return min(top + usual, self.height) if is_cut else bottom

    def _allowed_error(self) -> float:
        side = max(self.width, self.height)
        height = median(self.heights) if self.heights else 0
        return max(MIN_ERROR * side, min(ERROR_OF_HEIGHT * height, LONGEST_STEP * side))

    def _move_to(self, place: tuple[float, float, float]) -> bool:
        if self.last is None:
            self._note(place)
            return True

        worst, index = self._find_worst(place)
        is_new = False

        if worst > self._allowed_error():
            self._note(self.pending[index])
            self.pending = self.pending[index + 1 :]
            is_new = True

        self.pending.append(place)

        if math.dist(self.last[:2], place[:2]) >= LONGEST_STEP * max(
            self.width, self.height
        ):
            self._note(place)
            self.pending = []
            return True

        if len(self.pending) > MAX_PENDING:
            # it stands still, so every other place says the same
            self.pending = self.pending[::2]

        return is_new

    def _find_worst(self, place: tuple[float, float, float]) -> tuple[float, int]:
        """Find the place that a straight line at an even pace would miss the most."""
        assert self.last is not None
        x, y, start = self.last
        to_x, to_y, end = place
        worst, index = 0.0, 0

        for i, (was_x, was_y, time) in enumerate(self.pending):
            share = (time - start) / (end - start)
            error = math.hypot(
                x + (to_x - x) * share - was_x, y + (to_y - y) * share - was_y
            )

            if error > worst:
                worst, index = error, i

        return worst, index

    def _note(self, place: tuple[float, float, float]) -> None:
        x, y, time = place
        self.points.append(
            ((round(x / self.width, 4), round(y / self.height, 4)), time)
        )
        self.last = place
