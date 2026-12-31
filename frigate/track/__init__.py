from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping
from typing import Any, NamedTuple

from frigate.config import DetectConfig


class Sight(NamedTuple):
    """Where something was at a time."""

    time: float
    box: tuple[float, float, float, float]


class Step(NamedTuple):
    """Where an object was in a picture that the server has left out."""

    id: str
    time: float
    box: tuple[int, int, int, int]
    # what the tracker has counted until then
    motionless_count: int
    position_changes: int


class Claim(NamedTuple):
    """What somebody who has seen all the pictures in between can say about a detection."""

    # the ID of the object that it is, None if it's none of those that they know
    id: str | None
    # the IDs of objects that it can't be, as they were seen beside it
    others: frozenset[str]
    # where it was seen first since the last frame
    first: Sight
    # since when it's there, if it's new and they have followed it for long enough, and
    # where it was at the times of the pictures that were left out since then
    since: float | None = None
    way: tuple[tuple[float, tuple[int, int, int, int]], ...] = ()


class ObjectTracker(ABC):
    tracked_objects: dict[str, dict[str, Any]]
    # how many frames went by since the last update, more than one while a camera rests
    # or if there was no time for all of them
    frames_passed = 1

    @abstractmethod
    def __init__(self, config: DetectConfig) -> None:
        pass

    @abstractmethod
    def match_and_update(
        self,
        frame_name: str,
        frame_time: float,
        detections: list[tuple[Any, Any, Any, Any, Any, Any]],
        waiting: Collection[str] = (),
        is_seen: bool = True,
        claims: Mapping[tuple[int, int, int, int], Claim] | None = None,
    ) -> None:
        """Update the tracked objects with what was detected in a frame.

        Args:
            frame_name: Name of the frame in shared memory
            frame_time: Time of the frame
            detections: Everything that was found
            waiting: IDs of the objects that there was no time to look at
            is_seen: Whether somebody has really looked, or objects that stand still are
                only assumed to be there
            claims: What somebody who has seen the pictures in between knows about the
                detections, by their boxes
        """

    def carry(self, places: Mapping[str, Sight], frame_time: float) -> None:
        """Move objects to where they are in the next frame, if somebody knows that.

        Args:
            places: Where they were seen last, by their IDs
            frame_time: When the next frame was taken
        """

    def follow(
        self, time: float, boxes: Mapping[str, tuple[int, int, int, int]]
    ) -> None:
        """Note where objects were in a frame that was left out, if somebody knows that.

        Args:
            time: When it was taken
            boxes: Where they were, by their IDs
        """

    def take_steps(self) -> list[Step]:
        """Get where objects were in frames that were left out, since the last time."""
        return []
