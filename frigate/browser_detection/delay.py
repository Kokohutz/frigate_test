"""How far the live view on a device is behind the frames that the server detects in.

Depending on the way the video takes, that can be several seconds, or the device is
even a little ahead. Until this is known, a person who walks by seems to be somebody
else in each of the two views.
"""

from collections import deque
from collections.abc import Sequence

import numpy as np

from frigate.util.matching import Box

STEP = 0.25
DELAYS = np.arange(-1.5, 8 + STEP / 2, STEP)
# how long to remember what the server knew
MEMORY = float(DELAYS[-1]) + 4.0

# with every report, the older ones count a little less
FORGETTING = 0.95
# how many moving objects it takes, how close they have to be with the best delay, and
# how many times closer than on average
MIN_COMPARED = 6.0
MIN_CLOSENESS = 0.4
MIN_CONTRAST = 1.5


class KnownObjects:
    """What the server has found in the latest frames."""

    def __init__(self) -> None:
        """Set up without any frames."""
        self.frames: deque[tuple[float, np.ndarray]] = deque()
        self.numbers: dict[str, int] = {}

    def add(self, objects: Sequence[tuple[str, Box]], now: float) -> None:
        """Remember a frame.

        Args:
            objects: Labels and boxes of what the server has found
            now: The current time in seconds
        """
        self.frames.append((now, self._as_rows(objects)))

        while now - self.frames[0][0] > MEMORY:
            self.frames.popleft()

    def closeness(
        self, seen: Sequence[tuple[float, str, Box]]
    ) -> tuple[np.ndarray, np.ndarray]:
        """Compare places where devices have seen something with what the server knew.

        Args:
            seen: Times, labels and boxes

        Returns:
            For every place and each of the DELAYS, how close the nearest object with
            the same label was, from 1 at the very same place down to 0 at a distance
            of its own size, and whether there was a frame at that time
        """
        closeness = np.zeros((len(seen), len(DELAYS)))
        is_known = np.zeros((len(seen), len(DELAYS)), dtype=bool)

        if not seen or not self.frames:
            return closeness, is_known

        times = np.array([time for time, _, _ in seen])
        places = self._as_rows([(label, box) for _, label, box in seen])
        frame_times = np.array([time for time, _ in self.frames])
        # which delay each frame stands for, seen from each place
        steps = np.rint((times[:, None] - frame_times - DELAYS[0]) / STEP).astype(int)
        is_in_range = (steps >= 0) & (steps < len(DELAYS))

        rows, columns = np.nonzero(is_in_range)
        is_known[rows, steps[rows, columns]] = True

        objects = np.concatenate([rows for _, rows in self.frames])
        frame_of = np.repeat(
            np.arange(len(self.frames)), [len(rows) for _, rows in self.frames]
        )
        gaps = np.abs(objects[:, 1:3] - places[:, None, 1:3]) / places[:, None, 3:5]
        near = np.maximum(0, 1 - gaps.max(axis=2))
        near[objects[:, 0] != places[:, None, 0]] = 0
        near[~is_in_range[:, frame_of]] = 0
        rows, columns = np.nonzero(near)
        np.maximum.at(
            closeness,
            (rows, steps[rows, frame_of[columns]]),
            near[rows, columns],
        )
        return closeness, is_known

    def _as_rows(self, objects: Sequence[tuple[str, Box]]) -> np.ndarray:
        """Number of the label, bottom center, width and height of each object."""
        return np.array(
            [
                (
                    self.numbers.setdefault(label, len(self.numbers)),
                    (box[0] + box[2]) / 2,
                    box[3],
                    max(1, box[2] - box[0]),
                    max(1, box[3] - box[1]),
                )
                for label, box in objects
            ],
            dtype=float,
        ).reshape(-1, 5)


class LiveDelay:
    """Finds out the delay of one device from objects that both see moving."""

    def __init__(self) -> None:
        """Set up without knowing anything."""
        self.closeness = np.zeros(len(DELAYS))
        self.compared = np.zeros(len(DELAYS))
        # how far the live view is behind, None if that isn't clear yet
        self.seconds: float | None = None

    def compare(self, closeness: np.ndarray, is_known: np.ndarray) -> None:
        """Take in how close moving objects of a report were to known ones.

        Args:
            closeness: For every object and each of the DELAYS
            is_known: Whether there was a frame to compare with
        """
        self.closeness = self.closeness * FORGETTING + closeness.sum(axis=0)
        self.compared = self.compared * FORGETTING + is_known.sum(axis=0)
        self.seconds = self._best()

    def _best(self) -> float | None:
        """Find the delay with which both views fit together, if there is one."""
        is_compared = self.compared >= MIN_COMPARED

        if not is_compared.any():
            return None

        fit = np.where(is_compared, self.closeness / np.maximum(1, self.compared), 0)
        best = int(fit.argmax())

        if fit[best] < max(MIN_CLOSENESS, MIN_CONTRAST * fit[is_compared].mean()):
            return None

        offset = 0.0

        if 0 < best < len(DELAYS) - 1:
            # the peak of a parabola through the best one and its neighbors
            before, peak, after = fit[best - 1 : best + 2]
            bend = before - 2 * peak + after
            offset = 0.5 * (before - after) / bend if bend else 0.0

        return float(DELAYS[best] + offset * STEP)
