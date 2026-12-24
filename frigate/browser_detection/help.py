"""What the devices that show the UI do for one camera."""

import time
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import numpy as np

from frigate.browser_detection.looks import Detection, DeviceLooks
from frigate.browser_detection.seen import SeenObjects
from frigate.config import CameraConfig
from frigate.detectors.detector_config import ModelConfig
from frigate.util.builtin import EventsPerSecond
from frigate.util.matching import Box

# what a camera's own detector returns at least
MIN_SCORE = 0.4

# marks the events of objects that the server couldn't find itself
FOUND_BY_DEVICE = "device"


class DeviceHelp:
    """Lets devices look for a camera and uses what they see in the live view."""

    def __init__(
        self,
        name: str,
        camera_config: CameraConfig,
        model_config: ModelConfig,
        device_models: dict[str, set[str]],
    ) -> None:
        """Set up in the process that detects for the camera.

        Args:
            name: The camera's name
            camera_config: Its config, which may change
            model_config: The model that the camera runs on
            device_models: The kinds of devices that can stand in for that model,
                with the labels that they know
        """
        self.camera_config = camera_config
        self.model_config = model_config
        self.looks = DeviceLooks(name, model_config.input_pixel_format, device_models)
        self.seen = SeenObjects(camera_config)
        # looks that devices did instead of the camera's own detector
        self.fps = EventsPerSecond()
        self.fps.start()
        self.now = 0.0
        # labels and boxes of tracked objects that are only known from devices
        self.added: set[tuple[str, Box]] = set()

    def start_frame(self) -> None:
        """Catch up with the devices before a frame."""
        self.now = time.monotonic()
        self.looks.set_labels(self._labels())
        self.seen.note(self.looks.take_reports(), self.now)

    def detect(
        self,
        pictures: Sequence[np.ndarray],
        regions: Sequence[Box],
        detect_here: Callable[[np.ndarray], list[Detection]],
    ) -> list[list[Detection]]:
        """Find the objects in regions of the frame.

        Args:
            pictures: The regions as input for the camera's own detector
            regions: Where they are in the frame
            detect_here: Runs the camera's own detector

        Returns:
            Labels, scores and boxes relative to the region, for each of them
        """
        results: list[list[Detection]] = [[] for _ in pictures]

        for index, found in self.looks.look(pictures, MIN_SCORE):
            if found is None:
                found = detect_here(pictures[index])
                self.looks.check(pictures[index], regions[index], found)
            else:
                self.fps.update()

            results[index] = self._with_agreed_scores(found, regions[index])

        return results

    def _with_agreed_scores(
        self, found: list[Detection], region: Box
    ) -> list[Detection]:
        left, top, right, bottom = region
        width, height = right - left, bottom - top
        return [
            (
                label,
                self.seen.agreed_score(
                    label,
                    score,
                    (
                        round(left + box[1] * width),
                        round(top + box[0] * height),
                        round(left + box[3] * width),
                        round(top + box[2] * height),
                    ),
                    self.now,
                ),
                box,
            )
            for label, score, box in found
        ]

    def where_to_look(
        self, tracked_objects: Iterable[dict[str, Any]]
    ) -> list[tuple[str, Box]]:
        """Return labels and boxes of what devices see and the server doesn't track.

        Args:
            tracked_objects: What the server tracks already
        """
        return self.seen.where_to_look(tracked_objects, self.now)

    def missed(self, detections: Sequence[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        """Return detections of what the server can't find, but devices see for certain.

        Args:
            detections: Everything that the server knows to be in the frame
        """
        return self.seen.missed(detections, self.now, self.added)

    def mark(
        self,
        tracked_objects: Iterable[dict[str, Any]],
        found: Iterable[tuple[Any, ...]],
        missed: Iterable[tuple[Any, ...]],
    ) -> None:
        """Remember which objects are only known from devices.

        Args:
            tracked_objects: What the server tracks, where this is noted
            found: What its own detector has just found
            missed: What was added on the word of devices
        """
        own = {(detection[0], detection[2]) for detection in found}
        added = {(detection[0], detection[2]) for detection in missed}
        self.added = set()

        for obj in tracked_objects:
            key = (obj["label"], obj["box"])

            if key in own:
                obj["found_by"] = None
            elif key in added:
                # unless the server has found it before
                obj.setdefault("found_by", FOUND_BY_DEVICE)

            if obj.get("found_by") == FOUND_BY_DEVICE:
                self.added.add(key)

    def _labels(self) -> set[str]:
        """What the camera's own detector looks for."""
        tracked = self.camera_config.objects.track
        attributes = {
            attribute
            for label in tracked
            for attribute in self.model_config.attributes_map.get(label, [])
        }
        return {*tracked, *attributes} & set(self.model_config.merged_labelmap.values())
