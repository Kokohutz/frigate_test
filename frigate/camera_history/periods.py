"""When a camera has recorded something."""

from bisect import bisect_right
from collections.abc import Iterable, Iterator

from peewee import Expression

from frigate.models import Recordings

# A camera may only record while something moves. Switching from one to the other all the
# time would be confusing, so shorter breaks than this belong to it as well.
BREAK = 3600


class Periods:
    """Periods of time that don't overlap."""

    def __init__(self, spans: Iterable[tuple[float, float]], gap: float = 0) -> None:
        """Join spans, which come sorted by their start, unless there's a gap between."""
        self._starts: list[float] = []
        self._ends: list[float] = []

        for start, end in spans:
            if self._ends and start <= self._ends[-1] + gap:
                self._ends[-1] = max(self._ends[-1], end)
            else:
                self._starts.append(start)
                self._ends.append(end)

    def overlaps(self, start: float, end: float) -> bool:
        """Whether one of them has something in common with this time."""
        before = bisect_right(self._starts, start) - 1

        if before >= 0 and self._ends[before] > start:
            return True

        return before + 1 < len(self._starts) and self._starts[before + 1] < end

    def __iter__(self) -> Iterator[tuple[float, float]]:
        return zip(self._starts, self._ends)


def recorded_by(camera: str, but_not_by: str) -> Expression:
    """The recordings of a camera, without those that came from another one."""
    return (Recordings.camera == camera) & (
        Recordings.moved_from.is_null() | (Recordings.moved_from != but_not_by)
    )


def own_periods(camera: str, but_not_by: str) -> Periods:
    """When a camera has recorded, without what came from another one."""
    recordings = (
        Recordings.select(Recordings.start_time, Recordings.end_time)
        .where(recorded_by(camera, but_not_by))
        .order_by(Recordings.start_time)
        .tuples()
    )
    return Periods(recordings.iterator(), BREAK)
