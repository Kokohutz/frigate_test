"""Follows what models from the library find on a camera.

They only get to look now and then, so the camera's own tracker, which expects news with
every frame, isn't of use here.
"""

import random
import string
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from frigate.config import CameraConfig
from frigate.util.image import calculate_region, intersection_over_union
from frigate.util.matching import Box, pair_up
from frigate.util.object import is_object_filtered

# how often something has to be found before anybody hears about it
MIN_HITS = 2
# looks in vain after which it's gone, and the seconds that this has to take at least
MAX_MISSES = 3
MIN_GONE_TIME = 2.0
# something that nobody has looked for in such a long time could be anywhere
MAX_BLIND_TIME = 60.0
# it hasn't moved if its boxes overlap this much
SAME_PLACE_IOU = 0.6
# seconds for which a place is remembered where something was, while somebody looks
MEMORY = 1800.0
# a look isn't of use for something that was found with more detail than that
MIN_DETAIL = 0.9
# the size of the picture that shows the surroundings
REGION_SIZE = 320

# label, score, and left, top, right and bottom in pixels of the frame
Finding = tuple[str, float, Box]


@dataclass
class Look:
    """A picture that a model has looked at."""

    # which part of the frame it was
    area: Box
    # its size compared to that part
    detail: float
    # when the frame was taken, by the camera's clock
    frame_time: float


@dataclass
class _Track:
    model: str
    # the form that everything else expects
    data: dict[str, Any]
    # with how much detail it was found
    detail: float
    found_at: float
    looked_at: float
    hits: int = 1
    misses: int = 0
    # where it was when it moved last
    anchor: Box = field(default=(0, 0, 0, 0))


@dataclass
class _Place:
    label: str
    box: Box
    left_at: float


class LibraryObjects:
    """The objects on a camera that only models from the library know."""

    def __init__(self, camera_config: CameraConfig) -> None:
        """Set up without knowing anything.

        Args:
            camera_config: The camera's config, which may change
        """
        self.camera_config = camera_config
        self.tracks: list[_Track] = []
        self.places: list[_Place] = []
        # how many seconds of the past somebody has looked at
        self.watched_time = 0.0
        self.last_look = 0.0

    def is_sure(self, model: str) -> bool:
        """Whether nothing changes at the moment, as far as a model knows."""
        return all(
            track.hits >= MIN_HITS
            and track.misses == 0
            and track.data["motionless_count"] > self.camera_config.detect.fps
            for track in self.tracks
            if track.model == model
        )

    def has_objects(self, model: str) -> bool:
        """Whether there's something that a model has found."""
        return any(track.model == model for track in self.tracks)

    @property
    def boxes(self) -> list[Box]:
        """Where everything is."""
        return [track.data["box"] for track in self.tracks]

    def note(self, model: str, look: Look, findings: Sequence[Finding]) -> None:
        """Take in what a model has found.

        Args:
            model: Which model it was
            look: What it has looked at
            findings: Everything that it has seen there
        """
        passed = look.frame_time - self.last_look
        self.last_look = max(self.last_look, look.frame_time)

        if 0 < passed <= MAX_BLIND_TIME:
            self.watched_time += passed

        findings = [finding for finding in findings if self._counts(finding)]
        tracks = [track for track in self.tracks if track.model == model]
        pairs = pair_up(
            [(track.data["label"], track.data["box"]) for track in tracks],
            [(label, box) for label, _, box in findings],
        )

        for i, track in enumerate(tracks):
            if i in pairs:
                self._move(track, look, findings[pairs[i]])
            elif self._should_show(look, track):
                track.misses += 1
                track.looked_at = look.frame_time

                if track.hits < MIN_HITS or (
                    track.misses >= MAX_MISSES
                    and look.frame_time - track.found_at >= MIN_GONE_TIME
                ):
                    self._forget(track)

        found = [(track.data["label"], track.data["box"]) for track in self.tracks]

        for finding in findings:
            # overlapping boxes, or another model that finds the same
            if not any(
                finding[0] == label
                and intersection_over_union(finding[2], box) >= SAME_PLACE_IOU
                for label, box in found
            ):
                self._start(model, look, finding)
                found.append((finding[0], finding[2]))

    def update(self, frame_time: float, frames_passed: int = 1) -> list[dict[str, Any]]:
        """Go on to the next frame.

        Args:
            frame_time: When it was taken
            frames_passed: How many frames that is after the last one

        Returns:
            What's there, in the form of tracked objects
        """
        objects = []

        for track in list(self.tracks):
            if (
                frame_time - track.looked_at > MAX_BLIND_TIME
                or track.data["label"] not in self.camera_config.objects.track
            ):
                self._forget(track)
                continue

            if track.hits < MIN_HITS:
                continue

            # nothing else is known, so it's still there
            if track.misses == 0:
                track.data["frame_time"] = frame_time
                track.data["motionless_count"] += frames_passed

            objects.append(track.data)

        return objects

    def keep(self, frame_time: float) -> None:
        """Expect everything to stay as it is while nobody has to look."""
        for track in self.tracks:
            track.looked_at = max(track.looked_at, frame_time)

    def clear(self) -> None:
        """Forget everything, for example because the camera is off."""
        self.tracks.clear()

    def _counts(self, finding: Finding) -> bool:
        label, score, box = finding
        width, height = box[2] - box[0], box[3] - box[1]
        return (
            width > 0
            and height > 0
            and not is_object_filtered(
                (label, score, box, width * height, width / height),
                self.camera_config.objects.track,
                self.camera_config.objects.filters,
            )
        )

    @staticmethod
    def _should_show(look: Look, track: _Track) -> bool:
        """Whether something would have been found if it was still there."""
        left, top, right, bottom = track.data["box"]
        return (
            look.area[0] <= left
            and look.area[1] <= top
            and look.area[2] >= right
            and look.area[3] >= bottom
            and look.detail >= MIN_DETAIL * track.detail
        )

    def _start(self, model: str, look: Look, finding: Finding) -> None:
        label, _, box = finding
        id = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
        place = next(
            (
                place
                for place in self.places
                if place.label == label
                and self.watched_time - place.left_at <= MEMORY
                and intersection_over_union(place.box, box) >= SAME_PLACE_IOU
            ),
            None,
        )

        if place is not None:
            self.places.remove(place)

        track = _Track(model, {}, look.detail, look.frame_time, look.frame_time)
        track.anchor = box
        track.data = {
            "id": f"{look.frame_time}-{id}",
            "label": label,
            "start_time": look.frame_time,
            "motionless_count": 0,
            # that something is there is news, even if it doesn't move, like smoke or a
            # package. Unless it was only overlooked for a while
            "position_changes": int(place is None),
            "score_history": [],
        }
        self._describe(track, look, finding)
        self.tracks.append(track)

    def _move(self, track: _Track, look: Look, finding: Finding) -> None:
        box = finding[2]
        track.hits += 1
        track.misses = 0
        track.found_at = track.looked_at = look.frame_time
        track.detail = look.detail

        if intersection_over_union(track.anchor, box) < SAME_PLACE_IOU:
            track.anchor = box

            # it hasn't moved again if it's still on its way
            if track.data["motionless_count"] > self.camera_config.detect.fps:
                track.data["position_changes"] += 1

            track.data["motionless_count"] = 0

        self._describe(track, look, finding)

    def _describe(self, track: _Track, look: Look, finding: Finding) -> None:
        _, score, box = finding
        left, top, right, bottom = box
        track.data |= {
            "score": score,
            "box": box,
            "estimate": box,
            "estimate_velocity": np.zeros((2, 2)),
            "area": (right - left) * (bottom - top),
            "ratio": (right - left) / (bottom - top),
            # snapshots show this part of the frame
            "region": calculate_region(
                self.camera_config.frame_shape, left, top, right, bottom, REGION_SIZE
            ),
            "frame_time": look.frame_time,
            "centroid": ((left + right) // 2, (top + bottom) // 2),
        }

    def _forget(self, track: _Track) -> None:
        self.tracks.remove(track)

        if track.hits >= MIN_HITS:
            self.places = [
                place
                for place in self.places
                if self.watched_time - place.left_at <= MEMORY
            ][-20:]
            self.places.append(
                _Place(track.data["label"], track.data["box"], self.watched_time)
            )
