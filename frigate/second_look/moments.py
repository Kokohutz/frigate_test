"""Finds the moments in recordings in which a tracked object is to be seen."""

from collections.abc import Callable
from typing import Any, NamedTuple, cast

import numpy as np

from frigate.const import STREAM_TYPE_MAIN
from frigate.models import Event, Recordings
from frigate.second_look.looks import Area


class Place(NamedTuple):
    """Where an object should be, as shares of the picture's width and height."""

    # in the middle of its lower edge, like between the feet of somebody
    x: float
    y: float
    height: float


class Path:
    """Where a tracked object was at any time."""

    def __init__(self, event: Event, shift: float) -> None:
        """Read it from a tracked object.

        Args:
            event: The tracked object, which has a box
            shift: How many seconds later something is in the recordings than its path
                says
        """
        data = event.data or {}
        x, y, width, height = data["box"]
        points = [
            (time + shift, *place) for place, time in data.get("path_data") or []
        ] or [(cast(float, event.start_time) + shift, x + width / 2, y + height)]
        self.width = width
        self.height = height
        self.times, self.x, self.y = np.array(sorted(points), dtype=float).T

    def at(self, time: float) -> Place:
        return Place(
            float(np.interp(time, self.times, self.x)),
            float(np.interp(time, self.times, self.y)),
            self.height,
        )


def find_recordings(
    camera: str,
    path: Path,
    start: float,
    end: float,
    rate: Callable[[float], float],
    count: int,
) -> list[Any]:
    """Find the recordings in which an object should be.

    Args:
        camera: Where it was
        path: Where it was at any time
        start: When it came
        end: When it was there for the last time
        rate: Tells how much there should be to see of it at a time
        count: How many recordings to return at most. If there are more, it's those in
            which there should be the most to see

    Returns:
        The path, start_time and end_time of each, in the order of their time
    """
    recordings: list[Any] = list(
        Recordings.select(Recordings.path, Recordings.start_time, Recordings.end_time)
        .where(
            Recordings.camera == camera,
            Recordings.stream_type == STREAM_TYPE_MAIN,
            Recordings.start_time <= end,
            Recordings.end_time >= start,
        )
        .order_by(Recordings.start_time)
    )

    if len(recordings) <= count:
        return recordings

    def rate_recording(recording: Any) -> float:
        times = path.times[
            (path.times >= recording.start_time) & (path.times <= recording.end_time)
        ]
        middle = (recording.start_time + recording.end_time) / 2
        return max(rate(time) for time in (*times, middle))

    best = sorted(recordings, key=rate_recording, reverse=True)[:count]
    return sorted(best, key=lambda recording: recording.start_time)


def look_around(place: Place, side: float, width: int, height: int) -> Area:
    """Choose the part of a picture in which a model finds an object easily.

    Args:
        place: Where it should be
        side: How wide and high that part is, in pixels
        width: How wide the whole picture is
        height: How high it is
    """
    w, h = min(1.0, side / width), min(1.0, side / height)
    left = min(1 - w, max(0.0, place.x - w / 2))
    top = min(1 - h, max(0.0, place.y - place.height / 2 - h / 2))
    return left, top, left + w, top + h
