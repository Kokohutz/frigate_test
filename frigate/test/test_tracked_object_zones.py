"""Zones of tracked objects that the detector has lost, or a resting camera skips."""

import json
import unittest
from unittest.mock import patch

import numpy as np

from frigate.config import FrigateConfig
from frigate.review.types import SeverityEnum
from frigate.track import Step
from frigate.track.tracked_object import TrackedObject

CAMERA = "cam"
FPS = 5
INERTIA = 3
LOITERING_TIME = 10
OUTSIDE_X = 200
INSIDE_X = 480


# 64 pixels are a metre
ROAD = {
    "coordinates": "0,0,1,0,1,1,0,1",
    "inertia": 1,
    "distances": "10,7.5,10,7.5",
}


def _config(**zones: dict) -> FrigateConfig:
    return FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "cameras": {
                CAMERA: {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"width": 640, "height": 480, "fps": FPS},
                    "objects": {"track": ["car"]},
                    "review": {
                        "alerts": {"labels": ["car"], "required_zones": ["bench"]},
                        "detections": {"required_zones": ["zone"]},
                    },
                    "zones": {
                        "zone": {
                            "coordinates": "0.5,0,1,0,1,1,0.5,1",
                            "inertia": INERTIA,
                        },
                        "bench": {
                            "coordinates": "0.5,0,1,0,1,1,0.5,1",
                            "inertia": INERTIA,
                            "loitering_time": LOITERING_TIME,
                        },
                        **zones,
                    },
                }
            },
        }
    )


def _obj_data(x: int, frame_time: float) -> dict:
    return {
        "id": "1000.0-abcdef",
        "label": "car",
        "frame_time": frame_time,
        "start_time": 1000.0,
        "score": 0.9,
        "box": (x - 40, 200, x + 40, 260),
        "area": 4800,
        "ratio": 1.33,
        "region": (0, 0, 640, 480),
        "centroid": (x, 230),
        "position_changes": 1,
        "motionless_count": 0,
        "attributes": [],
    }


class TestTrackedObjectZones(unittest.TestCase):
    def setUp(self):
        self._appear()

    def _appear(self, **zones: dict) -> None:
        config = _config(**zones)
        camera_config = config.cameras[CAMERA]
        self.obj = TrackedObject(
            config.model_for_camera(CAMERA),
            camera_config,
            config.ui,
            {},
            {**_obj_data(OUTSIDE_X, 1000.0), "score_history": [0.9]},
        )
        self.frame = 0

    def _step(self, x: int, detected: bool = True, frames: int = 1) -> None:
        """Advance one frame. A lost object keeps the box from its last detection."""
        self.frame += frames
        current_frame_time = 1000.0 + self.frame / FPS

        if detected:
            self.last_detection = _obj_data(x, current_frame_time)

        self.obj.update(current_frame_time, dict(self.last_detection), False)

    def _follow(self, *places: int, motionless: int = 0) -> None:
        """Hear from somebody else where it was in the next frames."""
        for i, x in enumerate(places):
            data = _obj_data(x, 1000.0 + (self.frame + i + 1) / FPS)
            self.obj.follow(
                Step(data["id"], data["frame_time"], data["box"], motionless, 1)
            )

    def test_lost_object_does_not_enter_zone(self):
        self._step(INSIDE_X)

        for _ in range(INERTIA * 3):
            self._step(INSIDE_X, detected=False)

        self.assertEqual(self.obj.current_zones, [])
        self.assertEqual(self.obj.entered_zones, [])

    def test_lost_object_enters_zone_when_detected_again(self):
        self._step(INSIDE_X)

        for _ in range(INERTIA):
            self._step(INSIDE_X, detected=False)

        self._step(INSIDE_X)
        self.assertEqual(self.obj.entered_zones, ["zone"])

    def test_detected_object_enters_zone(self):
        for _ in range(INERTIA - 1):
            self._step(INSIDE_X)

        self.assertEqual(self.obj.entered_zones, [])

        self._step(INSIDE_X)
        self.assertEqual(self.obj.current_zones, ["zone"])
        self.assertEqual(self.obj.entered_zones, ["zone"])

    def test_object_in_zone_stays_while_lost(self):
        for _ in range(INERTIA):
            self._step(INSIDE_X)

        for _ in range(INERTIA):
            self._step(INSIDE_X, detected=False)

        self.assertEqual(self.obj.current_zones, ["zone"])

    def test_enters_and_leaves_a_zone_in_frames_that_were_left_out(self):
        self._step(OUTSIDE_X)

        self._follow(*[INSIDE_X] * INERTIA)
        self.assertEqual(self.obj.current_zones, ["zone"])
        self._follow(*[INSIDE_X] * INERTIA, OUTSIDE_X)
        self.assertEqual(self.obj.current_zones, [])

        self._step(OUTSIDE_X, frames=2 * INERTIA + 2)
        self.assertEqual(self.obj.current_zones, [])
        self.assertEqual(self.obj.entered_zones, ["zone"])

    def test_frames_that_come_after_all_do_not_count_twice(self):
        """A camera that wakes up goes through those it had left out."""
        count = 4 * INERTIA
        self._follow(*[INSIDE_X] * count)
        loitering = self.obj.zone_loitering["bench"]
        scores = len(self.obj.score_history)

        for i in range(count):
            self._step(INSIDE_X)
            self.assertEqual(self.obj.zone_loitering["bench"], loitering)

        # what the server sees in them counts nevertheless
        self.assertEqual(len(self.obj.score_history), min(10, scores + count))

        self._step(INSIDE_X)
        self.assertEqual(self.obj.zone_loitering["bench"], loitering + 1)

    def test_frames_that_come_after_all_do_not_take_it_back(self):
        """It's known to be somewhere else by now."""
        places = [OUTSIDE_X, OUTSIDE_X, *[INSIDE_X] * INERTIA]
        self._follow(*places)

        for x in places:
            self.assertEqual(self.obj.current_zones, ["zone"])
            self.assertEqual(self.obj.obj_data["box"], _obj_data(INSIDE_X, 0)["box"])
            self._step(x)

        self.assertEqual(self.obj.current_zones, ["zone"])

    def test_only_the_rest_of_them_counts(self):
        self._follow(*[INSIDE_X] * 6)
        loitering = self.obj.zone_loitering["bench"]

        self._step(INSIDE_X, frames=10)

        self.assertEqual(self.obj.zone_loitering["bench"], loitering + 4)

    def test_older_news_do_not_count(self):
        self._step(OUTSIDE_X, frames=10)
        self.frame -= 5

        self._follow(INSIDE_X, INSIDE_X, INSIDE_X)

        self.assertEqual(self.obj.obj_data["box"][0], OUTSIDE_X - 40)
        self.assertEqual(self.obj.entered_zones, [])

    def test_is_lost_where_it_was_seen_last(self):
        """Not where the server has found it before that."""
        self._step(OUTSIDE_X)
        self._follow(*[INSIDE_X] * INERTIA)

        self._step(OUTSIDE_X, detected=False, frames=INERTIA + 2)

        self.assertEqual(self.obj.obj_data["box"], _obj_data(INSIDE_X, 0)["box"])
        self.assertEqual(self.obj.current_zones, ["zone"])
        self.assertEqual(self.obj.score_history[-1], 0)

    def test_speed(self):
        """Of somebody who gets faster while nobody at the server looks."""
        slow, fast = np.array([[16, 0], [16, 0]]), 32
        self._appear(road=ROAD)
        self.obj.obj_data["estimate_velocity"] = slow

        for i in range(4):
            self.frame += 1
            data = _obj_data(100 + 16 * i, 1000.0 + self.frame / FPS)
            self.obj.update(
                data["frame_time"], data | {"estimate_velocity": slow}, False
            )

        self.assertAlmostEqual(
            self.obj.current_estimated_speed, 16 / 64 * FPS * 3.6, delta=0.1
        )

        self._follow(*[data["centroid"][0] + fast * i for i in range(1, 7)])

        self.assertAlmostEqual(
            self.obj.current_estimated_speed, fast / 64 * FPS * 3.6, delta=0.1
        )
        self.assertEqual(self.obj.current_zones, ["road"])

    def test_what_has_passed(self):
        self._step(OUTSIDE_X)
        self.assertIsNone(self.obj.take_passed())

        # not in a zone that matters, then in one, standing there, and on its way again
        self._follow(OUTSIDE_X, OUTSIDE_X)
        self.frame += 2
        self._follow(*[INSIDE_X] * INERTIA)
        self.frame += INERTIA
        self._follow(INSIDE_X, INSIDE_X, motionless=2)
        self.frame += 2
        self._follow(OUTSIDE_X)

        passed = self.obj.take_passed()
        since = 1000.0 + (3 + INERTIA) / FPS
        boxes = [OUTSIDE_X, OUTSIDE_X, *[INSIDE_X] * INERTIA, OUTSIDE_X]
        self.assertEqual(
            passed,
            {
                "severity": "detection",
                "since": since,
                "zones": ["zone"],
                "boxes": [_obj_data(x, 0)["box"] for x in boxes],
            },
        )
        # it goes through a queue as text
        json.dumps(passed)
        self.assertIsNone(self.obj.take_passed())

    def test_the_most_that_has_passed(self):
        self._follow(*[INSIDE_X] * (LOITERING_TIME * FPS + INERTIA))

        passed = self.obj.take_passed()

        # it was an alert in the end, but mattered before that
        self.assertEqual(passed["severity"], "alert")
        self.assertAlmostEqual(passed["since"], 1000.0 + INERTIA / FPS)
        self.assertIn("bench", passed["zones"])

    def test_an_alert_that_has_passed(self):
        """It counts, even if it doesn't matter that much anymore."""
        severities = [SeverityEnum.alert, SeverityEnum.detection, None]

        with patch(f"{TrackedObject.__module__}.get_review_severity") as judge:
            judge.side_effect = severities
            self._follow(*[OUTSIDE_X] * len(severities))

        self.assertEqual(self.obj.take_passed()["severity"], "alert")

    def test_loitering_goes_on_while_the_camera_rests(self):
        # a resting camera only shows one frame every second or two
        for frames in (1, FPS, 2 * FPS):
            with self.subTest(frames=frames):
                self.setUp()
                self._step(OUTSIDE_X)

                while "bench" not in self.obj.entered_zones:
                    self._step(INSIDE_X, frames=frames)

                self.assertAlmostEqual(
                    self.frame / FPS, LOITERING_TIME, delta=INERTIA * frames / FPS
                )


if __name__ == "__main__":
    unittest.main()
