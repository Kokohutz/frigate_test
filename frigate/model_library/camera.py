"""Decides when models from the library get to look at a camera, and at what."""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from frigate.browser_detection.looks import DeviceLooks
from frigate.config import CameraConfig
from frigate.model_library.tracking import Finding, LibraryObjects, Look
from frigate.util.image import calculate_region, yuv_region_to_size
from frigate.util.matching import Box

# Seconds between two looks of a model: while something new happens, while something
# moves, and while everything that was found stands still
FAST_INTERVAL = 0.4
INTERVAL = 1.0
QUIET_INTERVAL = 20.0
# nobody waits for these, but late answers are of no use
MAX_WAIT = 3.0
# the longer side of pictures. More than most models take in
MAX_SIDE = 640
MIN_REGION = 320
# a part of the frame that is larger than this doesn't show more than all of it
MAX_PART = 0.5
JPEG_QUALITY = 85


@dataclass
class _Asked:
    look: Look
    until: float


class LibraryLooks:
    """Lets models from the library look at one camera, without ever waiting for them."""

    def __init__(self, camera_config: CameraConfig, looks: DeviceLooks) -> None:
        """Get ready.

        Args:
            camera_config: The camera's config, which may change
            looks: The line to whoever can run these models
        """
        self.camera_config = camera_config
        self.looks = looks
        self.objects = LibraryObjects(camera_config)
        self.asked: dict[tuple[str, int], _Asked] = {}
        self.looked_at: dict[str, float] = {}
        # those that got to see only a part of the frame the last time
        self.has_seen_part: dict[str, bool] = {}
        self.last_id = 0

    def update(
        self,
        frame: np.ndarray,
        frame_time: float,
        busy_boxes: Sequence[Box],
        frames_passed: int = 1,
    ) -> list[dict[str, Any]]:
        """Go on to the next frame.

        Args:
            frame: The picture, as I420
            frame_time: When it was taken
            busy_boxes: Where something moves
            frames_passed: How many frames that is after the last one

        Returns:
            What the models have found, in the form of tracked objects
        """
        now = time.monotonic()
        self._take_answers()
        self.asked = {
            key: asked for key, asked in self.asked.items() if asked.until > now
        }
        waiting = {model for model, _ in self.asked}

        for model in self.looks.library:
            if model not in waiting and self._is_due(model, now, bool(busy_boxes)):
                self._ask(model, frame, frame_time, busy_boxes, now)

        if not busy_boxes and self.looks.library:
            self.objects.keep(frame_time)

        return self.objects.update(frame_time, frames_passed)

    def _is_due(self, model: str, now: float, is_busy: bool) -> bool:
        passed = now - self.looked_at.get(model, float("-inf"))

        if not self.objects.is_sure(model):
            return passed >= FAST_INTERVAL

        if is_busy:
            return passed >= INTERVAL

        return passed >= QUIET_INTERVAL and self.objects.has_objects(model)

    def _ask(
        self,
        model: str,
        frame: np.ndarray,
        frame_time: float,
        busy_boxes: Sequence[Box],
        now: float,
    ) -> None:
        height, width = self.camera_config.frame_shape
        area: Box = (0, 0, width, height)
        is_part = False

        # small things are only seen from close up, large ones only from afar
        if not self.has_seen_part.get(model, True):
            boxes = [*busy_boxes, *self.objects.boxes]
            part = self._find_part(boxes) if boxes else None

            if part is not None:
                area = part
                is_part = True

        scale = min(1.0, MAX_SIDE / max(area[2] - area[0], area[3] - area[1]))
        # the colors of video belong to two pixels in both directions
        shape = tuple(
            max(2, round(side * scale / 2) * 2)
            for side in (area[3] - area[1], area[2] - area[0])
        )
        picture = cv2.cvtColor(
            yuv_region_to_size(frame, area, (shape[0], shape[1])),
            cv2.COLOR_YUV2BGR_I420,
        )
        _, jpeg = cv2.imencode(
            ".jpg", picture, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY]
        )
        self.last_id += 1
        self.looked_at[model] = now

        if self.looks.ask_library(model, self.last_id, MAX_WAIT, jpeg.tobytes()):
            self.has_seen_part[model] = is_part
            self.asked[model, self.last_id] = _Asked(
                Look(area, scale, frame_time), now + MAX_WAIT
            )

    def _find_part(self, boxes: Sequence[Box]) -> Box | None:
        """Find a part of the frame that shows all of these boxes, if that's worth it."""
        shape = self.camera_config.frame_shape
        height, width = shape
        lefts, tops, rights, bottoms = zip(*boxes)
        left, top, right, bottom = calculate_region(
            shape, min(lefts), min(tops), max(rights), max(bottoms), MIN_REGION, 1.4
        )
        # everything on even pixels, and inside of the frame
        part = (
            left // 2 * 2,
            top // 2 * 2,
            min(width, right) // 2 * 2,
            min(height, bottom) // 2 * 2,
        )
        size = (part[2] - part[0]) * (part[3] - part[1])
        return part if size <= MAX_PART * width * height else None

    def _take_answers(self) -> None:
        while self.looks.library_answers:
            model, id, found = self.looks.library_answers.popleft()
            asked = self.asked.pop((model, id), None)

            # nobody may have had the time
            if asked is not None and found is not None:
                self.objects.note(
                    model, asked.look, [self._place(item, asked.look) for item in found]
                )

    @staticmethod
    def _place(found: Sequence[Any], look: Look) -> Finding:
        label, score, box = found
        left, top, right, bottom = look.area
        width, height = right - left, bottom - top
        return (
            str(label),
            float(score),
            (
                round(left + box[0] * width),
                round(top + box[1] * height),
                min(right - 1, round(left + box[2] * width)),
                min(bottom - 1, round(top + box[3] * height)),
            ),
        )
