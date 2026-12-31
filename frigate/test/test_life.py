"""Tests for telling people and animals from what only looks like them."""

import copy
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.camera.state import CameraState
from frigate.test.test_tracking_gaps import CAMERA, FPS, TrackingTest, person
from frigate.track.life import CERTAIN_SCORE, LIVING, THING_TIME, LifeWatch

WIDTH, HEIGHT = 320, 240
# where something hangs or stands
PLACE = (100, 60, 140, 160)


def wall(height: int = HEIGHT, width: int = WIDTH) -> np.ndarray:
    """A picture of a place where some parts are brighter than others."""
    random = np.random.default_rng(1)
    coarse = random.integers(40, 200, (height // 8, width // 8))
    return np.kron(coarse, np.ones((8, 8))).astype(np.float32)


def noisy(picture: np.ndarray, seed: int, strength: float = 6) -> np.ndarray:
    """What a camera makes of it."""
    noise = np.random.default_rng(seed).normal(0, strength, picture.shape)
    return np.clip(picture + noise, 0, 255).astype(np.uint8)


def paint(
    picture: np.ndarray, box: tuple[int, int, int, int], value: float
) -> np.ndarray:
    painted = picture.copy()
    painted[box[1] : box[3], box[0] : box[2]] = value
    return painted


class TestLife(unittest.TestCase):
    def setUp(self) -> None:
        self.life = LifeWatch("person", PLACE)
        self.wall = wall()
        self.frame = 0

    def look(self, picture=None, box=PLACE, others=(), seconds: float = 0.2) -> None:
        """Show it a picture for some time."""
        for _ in range(round(seconds * FPS)):
            self.life.look(
                noisy(self.wall if picture is None else picture, self.frame),
                self.frame / FPS,
                box,
                others,
            )
            self.frame += 1

    def test_a_coat_stays_a_coat(self) -> None:
        random = np.random.default_rng(2)

        for _ in range(60 * FPS):
            # what the model says about its place is never quite the same
            left, top, right, bottom = (
                int(value + shift)
                for value, shift in zip(PLACE, random.normal(0, 2, 4))
            )
            self.look(box=(left, top, right, bottom))

        self.assertFalse(self.life.is_alive)
        self.assertTrue(self.life.is_doubtful(0.8))

    def test_light_is_no_life(self) -> None:
        for light in (0, 25, 50, 10, 0):
            self.look(self.wall + light, seconds=3)

        self.assertFalse(self.life.is_alive)

    def test_somebody_who_goes_away_is_alive_at_once(self) -> None:
        self.look()
        self.look(box=(130, 60, 170, 160))

        self.assertTrue(self.life.is_alive)
        self.assertFalse(self.life.is_doubtful(0.5))

    def test_somebody_who_stays_moves_too(self) -> None:
        self.look(seconds=2)
        # an arm goes up
        self.look(paint(self.wall, (100, 60, 114, 110), 230), seconds=2)

        self.assertTrue(self.life.is_alive)

    def test_slow_movements_add_up(self) -> None:
        for down in range(70, 120, 5):
            self.look(paint(self.wall, (105, down, 130, 160), 20), seconds=1)

        self.assertTrue(self.life.is_alive)

    def test_something_in_front_for_a_moment_does_not_count(self) -> None:
        for _ in range(5):
            self.look(seconds=2)
            self.look(paint(self.wall, (100, 60, 125, 160), 230), seconds=0.4)

        self.look(seconds=1)
        self.assertFalse(self.life.is_alive)

    def test_others_who_walk_past_do_not_make_it_alive(self) -> None:
        self.look(seconds=1)

        for x in range(60, 180, 3):
            other = (x, 50, x + 45, 170)
            self.look(paint(self.wall, other, 230), others=[other])

        self.look(seconds=1)
        self.assertFalse(self.life.is_alive)

    def test_somebody_beside_others_can_be_alive(self) -> None:
        # two on a bench
        other = (130, 50, 180, 170)
        self.look(others=[other], seconds=2)
        self.look(paint(self.wall, (100, 60, 114, 110), 230), others=[other], seconds=2)

        self.assertTrue(self.life.is_alive)

    def test_what_is_hidden_is_not_compared(self) -> None:
        other = (90, 50, 150, 130)
        self.look(others=[other], seconds=2)
        self.look(paint(self.wall, PLACE, 230), others=[other], seconds=2)

        self.assertFalse(self.life.is_alive)

    def test_reaches_over_the_border(self) -> None:
        box = (300, 200, 340, 260)
        self.life = LifeWatch("person", box)
        self.look(box=box, seconds=2)
        self.look(paint(self.wall, (300, 200, 312, 240), 230), box=box, seconds=2)

        self.assertTrue(self.life.is_alive)

    def test_very_small_ones(self) -> None:
        box = (100, 60, 101, 63)
        self.life = LifeWatch("person", box)
        self.look(box=box, seconds=2)

        self.assertFalse(self.life.is_alive)

    def test_only_living_beings_have_to_move(self) -> None:
        for label in ("car", "package", "bicycle", "delivery_van"):
            self.assertFalse(LifeWatch(label, PLACE).is_doubtful(0.5))

        for label in LIVING:
            self.assertTrue(LifeWatch(label, PLACE).is_doubtful(0.8))

    def test_a_good_look_is_enough(self) -> None:
        self.assertFalse(self.life.is_doubtful(CERTAIN_SCORE))
        self.assertTrue(self.life.is_doubtful(CERTAIN_SCORE - 0.01))

    def test_when_a_thing_came_to_life(self) -> None:
        elsewhere = (130, 60, 170, 160)
        arm = paint(self.wall, (100, 60, 114, 110), 230)

        for seconds, picture, box, is_thing in (
            # somebody who stood there for a moment before they went on
            (THING_TIME - 1, None, elsewhere, False),
            (THING_TIME - 1, arm, PLACE, False),
            (THING_TIME + 1, None, elsewhere, True),
            (THING_TIME + 1, arm, PLACE, True),
        ):
            with self.subTest(seconds=seconds, box=box):
                self.setUp()
                self.look(seconds=seconds)
                now = self.frame / FPS
                self.look(picture, box, seconds=2)

                self.assertTrue(self.life.is_alive)

                if is_thing:
                    assert self.life.began_at is not None
                    self.assertAlmostEqual(self.life.began_at, now, delta=0.8)
                    self.assertLess(self.life.began_at, now)
                else:
                    self.assertIsNone(self.life.began_at)


class TestSaved(TrackingTest):
    """What the main process makes of things that look like people."""

    def setUp(self) -> None:
        super().setUp()
        self.wall = wall(*self.camera_config.frame_shape)
        self.picture = self.wall
        self.frames = MagicMock()
        self.state = CameraState(CAMERA, self.config, self.frames, MagicMock())
        self.activity: dict = {}

        for kind in ("start", "update", "end", "autotrack"):
            self.state.on(kind, MagicMock())

        self.state.on("snapshot", lambda _, obj: not obj.false_positive)
        self.state.on(
            "camera_activity", lambda _, activity: self.activity.update(activity)
        )

    def step(
        self, frames: int, detections: list[tuple], waiting: tuple[str, ...] = ()
    ) -> dict[str, dict]:
        super().step(frames, detections, waiting)
        frame = np.full(self.camera_config.frame_shape_yuv, 128, np.uint8)
        frame[: self.picture.shape[0]] = noisy(self.picture, round(self.now * FPS))
        self.frames.get.return_value = frame
        objects = copy.deepcopy(self.tracker.tracked_objects)

        for obj in objects.values():
            obj["attributes"] = []

        self.state.update("frame", self.now, objects, [], [])
        return objects

    def real(self) -> list[bool]:
        return [
            not obj.false_positive
            for _, obj in sorted(self.state.tracked_objects.items())
        ]

    def test_a_cone_is_never_saved(self) -> None:
        for _ in range(100):
            self.step(1, [person(300)])

        self.assertEqual(self.real(), [False])
        self.assertEqual(self.activity["objects"], [])
        self.assertEqual(self.state.best_objects, {})

    def test_somebody_who_walks_is_saved_as_quickly_as_before(self) -> None:
        self.walk(1, 6, speed=110)

        self.assertEqual(self.real(), [True])

    def test_somebody_who_stands_is_saved_once_they_move(self) -> None:
        for _ in range(10):
            self.step(1, [person(300)])

        self.assertEqual(self.real(), [False])
        self.picture = paint(self.wall, (300, 200, 314, 250), 230)

        for _ in range(8):
            self.step(1, [person(300)])

        self.assertEqual(self.real(), [True])
        self.assertEqual(list(self.state.best_objects), ["person"])

        # and stays a person, even if they don't move for a long time
        for _ in range(50):
            self.step(1, [person(300)])

        self.assertEqual(self.real(), [True])

    def test_a_good_look_is_enough(self) -> None:
        for _ in range(6):
            self.step(1, [person(300, score=0.9)])

        self.assertEqual(self.real(), [True])

    def test_somebody_who_walks_past_a_cone(self) -> None:
        for step in range(60):
            x = 100 + step * 10
            somebody = (x, 180, x + 45, 310)
            self.picture = paint(self.wall, somebody, 230)
            detection = (
                "person",
                0.8,
                somebody,
                45 * 130,
                0.35,
                (0, 0, 320, 320),
            )
            is_hidden = x < 350 and x + 45 > 290
            self.step(1, [detection] if is_hidden else [detection, person(300)])

        self.assertEqual(sorted(self.real()), [False, True])

    def test_somebody_who_takes_the_place_of_a_cone(self) -> None:
        """They came when they came, and not when somebody put the cone there."""
        zone = MagicMock(
            enabled=True,
            objects=[],
            filters={},
            distances=[],
            inertia=3,
            loitering_time=5,
            contour=np.array([[0, 0], [1280, 0], [1280, 720], [0, 720]]),
        )

        with patch.dict(self.camera_config.zones, {"yard": zone}, clear=True):
            for _ in range(15 * FPS):
                self.step(1, [person(300)])

            (thing,) = self.state.tracked_objects.values()
            self.assertEqual(thing.current_zones, ["yard"])
            left_at = self.now

            for step in range(1, 13):
                self.step(1, [person(300 + 12 * step)])

            # there's no telling them apart while they are in the same place
            self.assertEqual(thing.entered_zones, [])
            self.assertEqual(thing.current_zones, [])
            (somebody,) = self.state.tracked_objects.values()
            self.assertIs(somebody, thing)
            self.assertFalse(somebody.false_positive)
            told = somebody.to_dict()
            self.assertAlmostEqual(told["start_time"], left_at, delta=1)
            self.assertGreater(told["path_data"][0][1], left_at)
            self.assertEqual(
                self.activity["objects"][0]["start_time"], told["start_time"]
            )

            for _ in range(4 * FPS):
                self.step(1, [person(300 + 12 * 12)])

            self.assertEqual(somebody.entered_zones, ["yard"])

    def test_nothing_is_compared_without_a_picture(self) -> None:
        self.step(1, [person(300)])
        self.frames.get = MagicMock(return_value=None)

        for _ in range(10):
            self.tracker.match_and_update("frame", self.now, [person(300)], ())
            super().step(1, [person(300)])
            objects = copy.deepcopy(self.tracker.tracked_objects)

            for obj in objects.values():
                obj["attributes"] = []

            self.state.update("frame", self.now, objects, [], [])

        self.assertEqual(self.real(), [False])


if __name__ == "__main__":
    unittest.main()
