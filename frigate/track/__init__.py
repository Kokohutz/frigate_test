from abc import ABC, abstractmethod
from collections.abc import Collection
from typing import Any

from frigate.config import DetectConfig


class ObjectTracker(ABC):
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
    ) -> None:
        """Update the tracked objects with what was detected in a frame.

        Args:
            frame_name: Name of the frame in shared memory
            frame_time: Time of the frame
            detections: Everything that was found
            waiting: IDs of the objects that there was no time to look at
        """
