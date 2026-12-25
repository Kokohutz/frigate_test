"""Tests for tracking objects when pictures are left out or not looked at everywhere."""

import copy
import json
import unittest
from unittest.mock import MagicMock

import numpy as np

from frigate.camera import PTZMetrics
from frigate.camera.state import CameraState
from frigate.config import CameraConfig, FrigateConfig
from frigate.track.norfair_tracker import NorfairTracker

CAMERA = "front"
FPS = 5
START = 1000.0
WIDTH, HEIGHT = 40, 100


def person(x: float, y: float = 200, score: float = 0.8) -> tuple:
    box = (round(x), round(y), round(x) + WIDTH, round(y) + HEIGHT)
    return ("person", score, box, WIDTH * HEIGHT, 0.4, (0, 0, 320, 320))


class TrackingTest(unittest.TestCase):
    config: FrigateConfig
    camera_config: CameraConfig

    @classmethod
    def setUpClass(cls) -> None:
        cls.config = FrigateConfig(
            **{
                "mqtt": {"enabled": False},
                "cameras": {
                    CAMERA: {
                        "ffmpeg": {
                            "inputs": [
                                {
                                    "path": "rtsp://10.0.0.1:554/video",
                                    "roles": ["detect"],
                                }
                            ]
                        },
                        "detect": {"width": 1280, "height": 720, "fps": FPS},
                    }
                },
            }
        )
        cls.camera_config = cls.config.cameras[CAMERA]

    def setUp(self) -> None:
        self.tracker = NorfairTracker(self.camera_config, PTZMetrics())
        self.tracker.frame_manager = MagicMock()
        self.tracker.frame_manager.get.return_value = np.zeros(
            self.camera_config.frame_shape_yuv, dtype=np.uint8
        )
        self.now = START

    def step(
        self, frames: int, detections: list[tuple], waiting: tuple[str, ...] = ()
    ) -> dict[str, dict]:
        """Track what was found in the picture after some frames."""
        self.now += frames / FPS
        self.tracker.frames_passed = frames
        self.tracker.match_and_update("frame", self.now, detections, waiting)
        return self.tracker.tracked_objects

    def walk(self, frames: int, count: int, speed: float = 60, x: float = 100) -> float:
        """Somebody walks by, of whom there's only every nth frame.

        Args:
            frames: How many frames pass from one picture to the next
            count: How many pictures there are
            speed: Pixels per second
            x: Where they start

        Returns:
            Where they are at the end
        """
        for _ in range(count):
            self.step(frames, [person(x)])
            x += speed * frames / FPS

        return x - speed * frames / FPS


class TestFramesLeftOut(TrackingTest):
    def test_two_pictures_are_enough_if_they_are_far_apart(self) -> None:
        for frames, pictures in ((1, 3), (2, 2), (5, 2), (10, 2)):
            with self.subTest(frames=frames):
                self.setUp()

                self.walk(frames, pictures - 1)
                self.assertEqual(self.tracker.tracked_objects, {})
                self.step(frames, [person(100)])
                self.assertEqual(len(self.tracker.tracked_objects), 1)

    def test_somebody_who_walks_stays_the_same(self) -> None:
        for frames in (1, 3, 5, 8):
            # up to more than three times their own width per second
            for speed in (30, 60, 100, 130):
                with self.subTest(frames=frames, speed=speed):
                    self.setUp()
                    self.walk(frames, 60 // frames, speed)
                    self.assertEqual(len(self.tracker.tracked_objects), 1)

    def test_nobody_grows_that_fast(self) -> None:
        """Somebody far away and somebody close by are two people."""
        self.walk(5, 5, speed=0)
        (name,) = self.tracker.tracked_objects
        box = (100, 200, 100 + 5 * WIDTH, 200 + 5 * HEIGHT)
        close = ("person", 0.8, box, 25 * WIDTH * HEIGHT, 0.4, (0, 0, 640, 640))

        for _ in range(3):
            self.step(5, [close])

        self.assertEqual(len(self.tracker.tracked_objects), 2)
        self.assertEqual(self.tracker.tracked_objects[name]["box"], person(100)[2])

    def test_somebody_who_stops_is_still_the_same(self) -> None:
        """They're not where they were expected, but where they were last."""
        x = self.walk(2, 15, speed=110)
        (name,) = self.tracker.tracked_objects

        # as fast as before, that would have been a long way
        self.step(8, [person(x + 5)])

        self.assertEqual(list(self.tracker.tracked_objects), [name])
        self.assertEqual(self.tracker.tracked_objects[name]["box"], person(x + 5)[2])

    def test_everything_counts_as_before_without_gaps(self) -> None:
        """Then an object is only where it's expected to be."""
        x = self.walk(1, 20, speed=110)
        (first,) = self.tracker.tracked_objects

        # it goes on unseen, and somebody else comes where it was last
        for _ in range(8):
            self.step(1, [])

        for _ in range(3):
            self.step(1, [person(x + 5)])

        self.assertEqual(len(self.tracker.tracked_objects), 2)

    def test_is_given_up_after_the_same_time(self) -> None:
        for frames in (1, 5, 10):
            with self.subTest(frames=frames):
                self.setUp()
                self.walk(frames, 60 // frames, speed=0)
                gone_since = self.now

                while self.tracker.tracked_objects:
                    self.step(frames, [])

                self.assertAlmostEqual(self.now - gone_since, 5.2, delta=2)


class TestWaiting(TrackingTest):
    """Objects that there was no time to look at."""

    def test_is_expected_to_go_on(self) -> None:
        x = self.walk(2, 15, speed=60)
        ((name, obj),) = self.tracker.tracked_objects.items()
        self.assertFalse(obj["is_waiting"])

        for i in range(1, 5):
            self.step(2, [], waiting=(name,))

            obj = self.tracker.tracked_objects[name]
            self.assertTrue(obj["is_waiting"])
            self.assertEqual(obj["frame_time"], self.now)
            # which isn't the same as not finding it
            self.assertEqual(self.tracker.disappeared[name], 0)
            self.assertAlmostEqual(obj["box"][0], x + i * 24, delta=6)

        # it goes into messages
        json.dumps(obj["box"])

        self.step(2, [person(x + 5 * 24)])
        obj = self.tracker.tracked_objects[name]
        self.assertFalse(obj["is_waiting"])
        self.assertEqual(obj["box"], person(x + 5 * 24)[2])

    def test_may_wait_longer_than_it_may_be_gone(self) -> None:
        self.walk(5, 5, speed=0)
        (name,) = self.tracker.tracked_objects

        for _ in range(12):
            self.step(5, [], waiting=(name,))

        self.assertEqual(list(self.tracker.tracked_objects), [name])

    def test_is_missing_if_it_was_not_there(self) -> None:
        self.walk(5, 5, speed=0)
        (name,) = self.tracker.tracked_objects
        self.step(5, [], waiting=(name,))
        waited_at = self.now

        self.step(5, [])

        obj = self.tracker.tracked_objects[name]
        self.assertFalse(obj["is_waiting"])
        self.assertEqual(obj["frame_time"], waited_at)
        self.assertEqual(self.tracker.disappeared[name], 1)


class TestWaitingObjectsInReviews(TrackingTest):
    """What the main process makes of objects that there was no time to look at."""

    def setUp(self) -> None:
        super().setUp()
        frame_manager = MagicMock()
        frame_manager.get.return_value = np.zeros(
            self.camera_config.frame_shape_yuv, dtype=np.uint8
        )
        self.state = CameraState(CAMERA, self.config, frame_manager, MagicMock())
        self.events: list[str] = []
        self.activity: dict = {}

        for kind in ("start", "update", "end", "snapshot", "autotrack"):
            self.state.on(kind, lambda *_, kind=kind: self.events.append(kind))

        self.state.on(
            "camera_activity", lambda _, activity: self.activity.update(activity)
        )

    def step(
        self, frames: int, detections: list[tuple], waiting: tuple[str, ...] = ()
    ) -> dict[str, dict]:
        super().step(frames, detections, waiting)
        return self.pass_on()

    def pass_on(self) -> dict[str, dict]:
        """Give the main process a copy, as the queue between them does."""
        objects = copy.deepcopy(self.tracker.tracked_objects)

        for obj in objects.values():
            obj["attributes"] = []

        self.state.update("frame", self.now, objects, [], [])
        return objects

    def test_stay_as_they_were(self) -> None:
        self.walk(2, 15)
        ((name, obj),) = self.state.tracked_objects.items()
        self.assertFalse(obj.false_positive)
        before = obj.to_dict()
        thumbnail, scores = obj.thumbnail_data, list(obj.score_history)
        self.events.clear()

        for _ in range(5):
            self.step(2, [], waiting=(name,))

        self.assertEqual(self.events, [])
        self.assertIs(self.state.tracked_objects[name], obj)
        self.assertEqual(obj.to_dict(), {**before, "frame_time": self.now})
        self.assertIs(obj.thumbnail_data, thumbnail)
        self.assertEqual(list(obj.score_history), scores)
        # so that the review goes on
        self.assertEqual([o["id"] for o in self.activity["objects"]], [name])
        json.dumps(obj.to_dict())

    def test_have_been_there_since_they_were_found(self) -> None:
        """Whoever opens the live view later still gets to know for how long."""
        self.walk(1, 40)
        (activity,) = self.activity["objects"]
        # a few pictures are needed to be sure that somebody is there
        self.assertAlmostEqual(activity["start_time"], START, delta=1)
        self.assertGreater(self.now, START + 7)

    def test_first_state_tells_how_much_they_matter(self) -> None:
        """Like an event does, for whoever opens a page later."""
        self.walk(2, 15)
        (activity,) = self.activity["objects"]
        (obj,) = self.state.tracked_objects.values()
        self.assertEqual(activity["severity"], "alert")
        self.assertEqual(activity["severity"], obj.to_dict()["max_severity"])
        self.assertEqual(json.loads(json.dumps(activity))["severity"], "alert")

    def test_first_state_tells_what_is_unusual(self) -> None:
        self.walk(2, 15)
        self.assertIsNone(self.activity["objects"][0]["unusual"])

        (obj,) = self.state.tracked_objects.values()
        obj.unusual = {"reason": "time", "time": self.now, "days": 27, "seen": 0}
        self.pass_on()
        (activity,) = self.activity["objects"]
        self.assertEqual(activity["unusual"], obj.to_dict()["unusual"])
        self.assertEqual(activity["unusual"]["reason"], "time")

    def test_go_on_when_they_are_seen_again(self) -> None:
        x = self.walk(2, 15)
        (name,) = self.state.tracked_objects
        self.step(2, [], waiting=(name,))
        self.step(2, [person(x + 48)])

        obj = self.state.tracked_objects[name]
        self.assertEqual(obj.obj_data["box"], person(x + 48)[2])
        self.assertNotIn("is_waiting", obj.to_dict())

    def test_end_as_usual(self) -> None:
        self.walk(2, 15)
        (name,) = self.state.tracked_objects
        self.step(2, [], waiting=(name,))
        self.events.clear()

        while self.step(2, []):
            self.assertNotIn("end", self.events)

        self.assertEqual(self.events[-1:], ["end"])
        self.assertEqual(
            self.state.tracked_objects[name].obj_data["end_time"], self.now
        )

    def test_nothing_begins_with_one(self) -> None:
        """It isn't known what's there now."""
        self.walk(2, 1)
        (name,) = super().step(2, [person(112)])

        self.step(2, [], waiting=(name,))
        self.assertEqual(self.state.tracked_objects, {})

        self.step(2, [person(160)])
        self.assertEqual(list(self.state.tracked_objects), [name])


if __name__ == "__main__":
    unittest.main()
