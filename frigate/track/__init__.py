from abc import ABC, abstractmethod
from typing import Any

from frigate.config import DetectConfig


class ObjectTracker(ABC):
    # how many frames went by since the last update, more than one while a camera rests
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
    ) -> None:
        pass
