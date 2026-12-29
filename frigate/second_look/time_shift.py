"""Finds out how far the time of the recordings is from the time of live detection.

Many cameras send one stream for recordings and another one for detection, and one of
them arrives later. Whatever is drawn on a recording is in the wrong place then. While
recordings are looked at, it shows where people really were, so the difference can be
measured without any further work.
"""

import json
import logging
import os
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np

from frigate.const import CONFIG_DIR
from frigate.second_look.objects import (
    MAX_DELAY,
    MIN_WAY,
    FoundObject,
    KnownObject,
    are_similar,
    way,
)

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join(CONFIG_DIR, "time_shift.json")
VERSION = 1

STEP = 0.05
SHIFTS = np.round(np.arange(-MAX_DELAY, MAX_DELAY + STEP / 2, STEP), 2)

# how far apart two places are at which they may well be the same, in body heights
CLOSE = 0.25
# sightings that aren't anywhere near a known object say nothing
MIN_CLOSENESS = 0.5

# how much it takes to be sure
MIN_SIGHTINGS = 20
MIN_OBJECTS = 3
# the right shift fits this much better than others usually do
MIN_CONTRAST = 1.5
# older sightings count less and less, as cameras and their settings change
MAX_SIGHTINGS = 200


class TimeShift(NamedTuple):
    """How much later something is in the recording than live detection says."""

    seconds: float
    objects: int


@dataclass
class _Evidence:
    fits: np.ndarray = field(default_factory=lambda: np.zeros(len(SHIFTS)))
    sightings: float = 0.0
    objects: int = 0

    def add(self, fits: np.ndarray, sightings: int, objects: int) -> None:
        kept = min(1.0, MAX_SIGHTINGS / max(1.0, self.sightings + sightings))
        self.fits = kept * (self.fits + fits)
        self.sightings = kept * (self.sightings + sightings)
        self.objects += objects

    def get_shift(self) -> TimeShift | None:
        if self.sightings < MIN_SIGHTINGS or self.objects < MIN_OBJECTS:
            return None

        best = int(self.fits.argmax())
        usual = float(np.median(self.fits))

        if (
            # it may be even further off then
            best in (0, len(SHIFTS) - 1)
            or self.fits[best] < MIN_CLOSENESS * self.sightings
            or self.fits[best] < MIN_CONTRAST * usual
        ):
            return None

        return TimeShift(float(SHIFTS[best]), self.objects)


class TimeShifts:
    """Knows the time shift of each camera."""

    def __init__(self, state_file: str = STATE_FILE) -> None:
        self.state_file = state_file
        self.lock = threading.Lock()
        self.evidence: dict[str, _Evidence] = {}
        self._load()

    def get(self, camera: str) -> TimeShift | None:
        """Get how much later something is in the recordings of a camera.

        Returns:
            None if it isn't known yet
        """
        with self.lock:
            evidence = self.evidence.get(camera)
            return evidence.get_shift() if evidence else None

    def learn(
        self,
        camera: str,
        found: Sequence[FoundObject],
        known: Sequence[KnownObject],
        aspect: float,
    ) -> None:
        """Compare what's in a recording with what live detection has noted.

        Args:
            camera: The name of the camera
            found: The objects in the recording
            known: The ones that live detection has saved around that time
            aspect: The width of the picture divided by its height
        """
        # those that others have found in recordings have the time of the recordings
        live = [o for o in known if len(o.path) > 1 and o.found_by is None]
        fits = np.zeros(len(SHIFTS))
        sightings = objects = 0

        for obj in found:
            # something that stands still is in the same place at any time
            if not live or way(obj, aspect) < MIN_WAY:
                continue

            closeness = _compare(obj, live, aspect)
            is_near = closeness.max(axis=1) >= MIN_CLOSENESS

            if is_near.any():
                fits += closeness[is_near].sum(axis=0)
                sightings += int(is_near.sum())
                objects += 1

        if not objects:
            return

        with self.lock:
            self.evidence.setdefault(camera, _Evidence()).add(fits, sightings, objects)
            self._save()

    def _load(self) -> None:
        try:
            with open(self.state_file) as file:
                state = json.load(file)

            if state["version"] != VERSION:
                return

            for camera, saved in state["cameras"].items():
                fits = np.array(saved["fits"], dtype=float)

                if fits.shape == SHIFTS.shape:
                    self.evidence[camera] = _Evidence(
                        fits, float(saved["sightings"]), int(saved["objects"])
                    )
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logger.warning("Can't read %s, so it's measured again: %s", STATE_FILE, e)

    def _save(self) -> None:
        state = {
            "version": VERSION,
            "cameras": {
                camera: {
                    "fits": evidence.fits.round(3).tolist(),
                    "sightings": round(evidence.sightings, 2),
                    "objects": evidence.objects,
                }
                for camera, evidence in self.evidence.items()
            },
        }
        new_file = f"{self.state_file}.new"

        try:
            with open(new_file, "w") as file:
                json.dump(state, file)

            os.replace(new_file, self.state_file)
        except OSError as e:
            logger.warning("Can't save the time shift of cameras: %s", e)


def _compare(
    obj: FoundObject, known: Sequence[KnownObject], aspect: float
) -> np.ndarray:
    """Compare where an object was in a recording with where live detection saw one.

    Returns:
        For each sighting and each of the SHIFTS how close the nearest one was, from 0
        to 1
    """
    boxes = np.array([sighting.box for sighting in obj.sightings])
    x, feet = (boxes[:, 0] + boxes[:, 2]) / 2, boxes[:, 3]
    height = np.maximum(boxes[:, 3] - boxes[:, 1], 1e-3)
    # what's later in the recording was earlier for live detection
    moments = np.array([s.time for s in obj.sightings])[:, None] - SHIFTS
    closeness = np.zeros(moments.shape)

    for other in known:
        if not are_similar(obj.label, other.label):
            continue

        path = np.array(other.path)
        there = (moments >= path[0, 0]) & (moments <= path[-1, 0])
        away = np.hypot(
            (np.interp(moments, path[:, 0], path[:, 1]) - x[:, None]) * aspect,
            np.interp(moments, path[:, 0], path[:, 2]) - feet[:, None],
        )
        close = np.exp(-((away / height[:, None] / CLOSE) ** 2))
        closeness = np.maximum(closeness, np.where(there, close, 0))

    return closeness
