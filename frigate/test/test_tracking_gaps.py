"""Tests for tracking objects when pictures are left out or not looked at everywhere."""

import copy
import json
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.camera import PTZMetrics
from frigate.camera.state import CameraState
from frigate.config import CameraConfig, FrigateConfig
from frigate.track import Claim, Sight, Step
from frigate.track.norfair_tracker import NorfairTracker
from frigate.track.tracked_object import TrackedObject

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
        self,
        frames: int,
        detections: list[tuple],
        waiting: tuple[str, ...] = (),
        claims: dict[tuple, Claim] | None = None,
        places: dict[str, Sight] | None = None,
    ) -> dict[str, dict]:
        """Track what was found in the picture after some frames."""
        self.now += frames / FPS
        self.tracker.frames_passed = frames
        self.tracker.carry(places or {}, self.now)
        self.tracker.match_and_update(
            "frame", self.now, detections, waiting, claims=claims
        )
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


class TestSeenInBetween(TrackingTest):
    """Somebody else has seen the pictures that were left out."""

    # two seconds, as from one complete picture to the next
    GAP = 10

    def appear(self, *places: float) -> list[str]:
        """Let people stand there for some seconds.

        Returns:
            Their IDs, in the same order
        """
        for _ in range(15):
            self.step(1, [person(x) for x in places])

        ids = {obj["box"][0]: id for id, obj in self.tracker.tracked_objects.items()}
        return [ids[x] for x in places]

    def where(self) -> dict[str, float]:
        return {id: o["box"][0] for id, o in self.tracker.tracked_objects.items()}

    def claim(
        self,
        detection: tuple,
        id: str | None = None,
        others: tuple[str, ...] = (),
        came_from: float | None = None,
        first_seen: float = 0.0,
        since: float | None = None,
    ) -> dict[tuple, Claim]:
        """What they say about somebody in the picture after the next gap.

        Args:
            detection: What the server finds there
            id: Who it is
            others: Who it can't be
            came_from: Where it was seen first, in the same place by default
            first_seen: How many seconds before the picture that was
            since: Since when it is there, also in seconds before the picture
        """
        time = self.now + self.GAP / FPS
        box = detection[2] if came_from is None else person(came_from)[2]
        return {
            detection[2]: Claim(
                id,
                frozenset(others),
                Sight(time - first_seen, box),
                None if since is None else time - since,
            )
        }

    def test_two_who_have_changed_places(self) -> None:
        for is_known in (False, True):
            with self.subTest(is_known=is_known):
                self.setUp()
                anna, ben = self.appear(200, 500)
                there, here = person(500), person(200)

                self.step(
                    self.GAP,
                    [there, here],
                    claims=self.claim(there, anna) | self.claim(here, ben)
                    if is_known
                    else None,
                )

                # who doesn't know it takes them for somebody who has stayed
                x = self.where()
                self.assertEqual(x[anna], 500 if is_known else 200)
                self.assertEqual(x[ben], 200 if is_known else 500)

    def test_somebody_else_in_the_same_place(self) -> None:
        (anna,) = self.appear(200)
        other = person(205)

        # one look alone isn't enough for somebody new
        for _ in range(2):
            self.step(self.GAP, [other], claims=self.claim(other, others=(anna,)))

        self.assertEqual(self.where()[anna], 200)
        self.assertEqual(sorted(self.where().values()), [200, 205])

    def test_nobody_knows_who_it_is(self) -> None:
        """Then it's found out as always."""
        (anna,) = self.appear(200)

        self.step(self.GAP, [person(230)], claims=self.claim(person(230)))

        self.assertEqual(self.where(), {anna: 230})

    def test_somebody_new_who_was_followed_for_long_enough(self) -> None:
        for since in (None, 1.4):
            with self.subTest(since=since):
                self.setUp()
                self.step(self.GAP, [])
                new = person(300)

                objects = self.step(
                    self.GAP, [new], claims=self.claim(new, since=since)
                )

                if since is None:
                    # one look alone isn't enough
                    self.assertEqual(objects, {})
                    continue

                (obj,) = objects.values()
                self.assertAlmostEqual(obj["start_time"], self.now - 1.4)
                self.assertEqual(obj["frame_time"], self.now)
                name = obj["id"]

                # and they are the same from then on
                self.step(1, [person(310)])
                self.assertEqual(self.where(), {name: 310})

    def test_nothing_begins_in_the_future(self) -> None:
        new = person(300)
        self.step(self.GAP, [])

        (obj,) = self.step(self.GAP, [new], claims=self.claim(new, since=-0.3)).values()

        self.assertEqual(obj["start_time"], self.now)

    def test_somebody_who_was_carried_along(self) -> None:
        """They're found where they were said to be, however far that is."""
        for is_known in (False, True):
            with self.subTest(is_known=is_known):
                self.setUp()
                (anna,) = self.appear(100)
                sight = Sight(self.now + self.GAP / FPS, person(900)[2])

                self.step(
                    self.GAP, [person(905)], places={anna: sight} if is_known else None
                )

                self.assertEqual(self.where()[anna], 905 if is_known else 100)

    def test_carried_objects_are_looked_for_in_their_new_place(self) -> None:
        (anna,) = self.appear(100)
        self.tracker.frames_passed = self.GAP

        self.tracker.carry(
            {anna: Sight(self.now + 2, (900.4, 210.6, 960.4, 330.6))}, self.now + 2
        )

        obj = self.tracker.tracked_objects[anna]
        self.assertEqual(obj["box"], (900, 211, 960, 331))
        self.assertEqual(obj["estimate"], obj["box"])
        self.assertEqual(obj["centroid"], (930, 271))
        self.assertEqual(obj["area"], 60 * 120)
        self.assertEqual(obj["ratio"], 0.5)
        json.dumps(obj["box"])

    def test_carried_objects_go_on_with_their_speed(self) -> None:
        (anna,) = self.appear(100)
        time = self.now + self.GAP / FPS

        # that's 60 pixels per frame
        self.step(self.GAP, [], places={anna: Sight(time, person(700)[2])})
        # so it's not where they were that counts, but where they are by now
        obj = self.step(1, [person(765)])[anna]

        self.assertEqual(obj["box"], person(765)[2])
        self.assertAlmostEqual(obj["estimate"][0], 765, delta=10)

    def test_last_seen_some_time_ago(self) -> None:
        """Only the time that nobody has seen them for says how far they can be."""
        for ago, is_same in ((1.8, True), (0.2, False)):
            with self.subTest(ago=ago):
                self.setUp()
                (anna,) = self.appear(100)
                last = Sight(self.now + self.GAP / FPS - ago, person(600)[2])

                self.step(self.GAP, [person(800)], places={anna: last})

                self.assertIs(self.where()[anna] == 800, is_same)

    def test_is_looked_for_where_it_was_last_seen(self) -> None:
        (anna,) = self.appear(100)
        last = Sight(self.now + 1.5, person(600)[2])

        self.tracker.carry({anna: last}, self.now + 2)

        obj = self.tracker.tracked_objects[anna]
        self.assertEqual(obj["estimate"], person(600)[2])
        # but nobody says that it's still there
        self.assertEqual(obj["box"], person(100)[2])

    def test_first_seen_some_time_ago(self) -> None:
        """They came from the other side, so it's not who was here before."""
        for came_from, is_same in ((130, True), (900, False)):
            with self.subTest(came_from=came_from):
                self.setUp()
                (anna,) = self.appear(100)
                found = person(160)

                self.step(
                    self.GAP,
                    [found],
                    claims=self.claim(found, came_from=came_from, first_seen=1.0),
                )

                self.assertIs(self.where()[anna] == 160, is_same)


class TestFollowed(TrackingTest):
    """Somebody tells where objects were in the frames that were left out."""

    # where somebody is after each frame: they walk, stop for long, and walk on
    WAY = [*range(100, 400, 12), *[400] * 90, *range(400, 700, 12)]

    def go(self, gap: int) -> None:
        """Let them go their way, with a look at every nth frame."""
        for i, x in enumerate(self.WAY):
            # it takes a while until the tracker knows them
            if i < 10 or i % gap == 0:
                self.step(1 if i <= 10 else gap, [person(x)])
            else:
                left_out = i % gap
                self.tracker.follow(
                    self.now + left_out / FPS,
                    {id: person(x)[2] for id in self.tracker.tracked_objects},
                )

    def test_everything_counts_as_if_the_server_had_looked(self) -> None:
        counts = []

        for gap in (1, 5, 10):
            self.setUp()
            self.go(gap)
            (obj,) = self.tracker.tracked_objects.values()
            counts.append((obj["position_changes"], obj["motionless_count"]))

        # they moved, stood for long enough to be stationary, and moved again
        self.assertEqual(counts[0][0], 2)
        self.assertEqual(counts, [counts[0]] * 3)

    def test_steps_are_handed_on_once(self) -> None:
        self.walk(1, 10)
        (anna,) = self.tracker.tracked_objects
        boxes = [person(x)[2] for x in (216, 228, 228, 228)]

        for i, box in enumerate(boxes):
            self.tracker.follow(self.now + (i + 1) / FPS, {anna: box, "gone": box})

        steps = self.tracker.take_steps()

        self.assertEqual([step.box for step in steps], boxes)
        self.assertEqual({step.id for step in steps}, {anna})
        self.assertEqual({step.position_changes for step in steps}, {1})
        self.assertEqual(
            [round((step.time - self.now) * FPS) for step in steps], [1, 2, 3, 4]
        )
        self.assertEqual(self.tracker.take_steps(), [])

    def test_frames_that_come_after_all_do_not_count_twice(self) -> None:
        """A camera that wakes up goes through those it had left out."""
        for _ in range(20):
            self.step(1, [person(100)])

        ((anna, obj),) = self.tracker.tracked_objects.items()
        before = obj["motionless_count"]

        for i in range(6):
            self.tracker.follow(self.now + (i + 1) / FPS, {anna: person(100)[2]})

        self.assertEqual(obj["motionless_count"], before + 6)

        for count in (6, 6, 6, 6, 6, 6, 7, 8):
            self.step(1, [person(100)])
            obj = self.tracker.tracked_objects[anna]
            self.assertEqual(obj["motionless_count"], before + count)

    def test_somebody_who_leaves_is_forgotten(self) -> None:
        self.walk(1, 10)
        (anna,) = self.tracker.tracked_objects

        for i in range(60):
            self.tracker.follow(self.now + (i + 1) / FPS, {anna: person(800)[2]})

        for _ in range(60):
            self.step(1, [])

        self.assertEqual(self.tracker.tracked_objects, {})
        self.assertEqual(self.tracker.steps_ahead, {})
        self.tracker.follow(self.now, {anna: person(100)[2]})

    def test_how_somebody_new_has_got_there(self) -> None:
        gap = 10

        for speed, changes in ((12, 1), (0, 0)):
            with self.subTest(speed=speed):
                self.setUp()
                self.step(gap, [])
                xs = [300 + speed * i for i in range(7)]
                last = self.now
                way = tuple(
                    (last + (4 + i) / FPS, person(x)[2]) for i, x in enumerate(xs[:-1])
                )
                new = person(xs[-1])
                claim = Claim(None, frozenset(), Sight(*way[0]), way[0][0], way)

                ((id, obj),) = self.step(gap, [new], claims={new[2]: claim}).items()

                self.assertAlmostEqual(obj["start_time"], way[0][0])
                self.assertEqual(obj["position_changes"], changes)
                steps = self.tracker.take_steps()
                self.assertEqual([(step.time, step.box) for step in steps], [*way])
                self.assertEqual({step.id for step in steps}, {id})

                if not speed:
                    self.assertEqual(obj["motionless_count"], len(way))


class MainProcessTest(TrackingTest):
    """With the part of the main process that knows about the objects of a camera."""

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

    def pass_on(self) -> dict[str, dict]:
        """Give the main process a copy, as the queue between them does."""
        objects = copy.deepcopy(self.tracker.tracked_objects)

        for obj in objects.values():
            obj["attributes"] = []

        steps = self.tracker.take_steps()
        self.state.update("frame", self.now, objects, [], [], steps)
        return objects


class TestWaitingObjectsInReviews(MainProcessTest):
    """What the main process makes of objects that there was no time to look at."""

    def step(self, *args: Any, **options: Any) -> dict[str, dict]:
        super().step(*args, **options)
        return self.pass_on()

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


class TestFollowedInMainProcess(MainProcessTest):
    """What the main process makes of frames that it only hears about."""

    # from one complete picture to the next
    GAP = 10

    def setUp(self) -> None:
        super().setUp()
        self.updates: list[tuple[str, float]] = []
        self.state.on(
            "update", lambda _, obj, name, time: self.updates.append((name, time))
        )

    def look(self, frames: int, x: float, **options: Any) -> None:
        """Let the server look at a picture itself."""
        super().step(frames, [person(x, score=self.score)], **options)
        self.pass_on()

    score = 0.8

    def stand(self, x: float) -> TrackedObject:
        """Let somebody stand there for some seconds."""
        for _ in range(15):
            self.look(1, x)

        (obj,) = self.state.tracked_objects.values()
        self.events.clear()
        self.updates.clear()
        return obj

    def tell(self, *places: float) -> None:
        """Let somebody tell where they are in the next frames."""
        for i, x in enumerate(places):
            self.tracker.follow(
                self.now + (i + 1) / FPS,
                {id: person(x)[2] for id in self.tracker.tracked_objects},
            )

        self.state.follow(self.tracker.take_steps())

    def test_is_told_at_once_and_again_with_the_next_picture(self) -> None:
        obj = self.stand(100)
        places = [100 + 60 * i for i in range(1, self.GAP)]

        self.tell(*places)

        self.assertTrue(self.updates)
        self.assertEqual({name for name, _ in self.updates}, {""})
        self.assertTrue(all(time > self.now for _, time in self.updates))
        self.assertEqual(obj.obj_data["box"], person(places[-1])[2])
        self.assertEqual(self.activity["objects"][0]["box"], person(places[-1])[2])
        self.assertFalse(obj.obj_data["motionless_count"])
        self.updates.clear()

        # some of those who hear about it need a picture of it
        self.look(self.GAP, places[-1])
        self.assertEqual(self.updates, [("frame", self.now)])

        # but once is enough
        for _ in range(3):
            self.look(1, places[-1])

        self.assertEqual(len(self.updates), 1)

    def test_where_they_are_in_the_newest_picture(self) -> None:
        """That's not where they are by now."""
        obj = self.stand(100)
        seen = (self.now, person(100)[2])

        self.tell(*range(130, 400, 30))

        self.assertEqual(self.state.newest_places, {obj.obj_data["id"]: seen})

        with patch(f"{CameraState.__module__}.draw_box_with_label") as draw:
            self.state.get_current_frame({"bounding_boxes": True})

        self.assertEqual(draw.call_args.args[1:5], seen[1])
        # as somebody who was found in it
        self.assertEqual(draw.call_args.kwargs["thickness"], 2)

        self.look(self.GAP, 400)
        self.assertEqual(
            self.state.newest_places,
            {obj.obj_data["id"]: (self.now, person(400)[2])},
        )

    def test_nothing_new_if_they_stay(self) -> None:
        obj = self.stand(100)
        before = obj.obj_data["motionless_count"]

        self.tell(*[100] * 9)
        self.look(self.GAP, 100)

        self.assertEqual(self.updates, [])
        self.assertEqual(obj.obj_data["motionless_count"], before + 10)

    def test_says_nothing_about_what_it_is(self) -> None:
        obj = self.stand(100)
        scores, picture = list(obj.score_history), obj.thumbnail_data

        self.tell(*range(130, 400, 30))

        self.assertEqual(obj.score_history, scores)
        self.assertIs(obj.thumbnail_data, picture)

    def test_somebody_new_brings_their_way_along(self) -> None:
        self.look(1, 1000)
        self.stand(1000)
        last = self.now
        places = [200 + 40 * i for i in range(8)]
        way = tuple(
            (last + (i + 3) / FPS, person(x)[2]) for i, x in enumerate(places[:-1])
        )
        new = person(places[-1])
        claim = Claim(None, frozenset(), Sight(*way[0]), way[0][0], way)

        super().step(self.GAP, [person(1000), new], claims={new[2]: claim})
        self.pass_on()

        obj = next(
            o
            for o in self.state.tracked_objects.values()
            if o.obj_data["box"] == new[2]
        )
        self.assertEqual(self.events.count("start"), 1)
        # one look is enough, as they've been seen walking
        self.assertFalse(obj.false_positive)
        self.assertEqual(obj.max_severity, "alert")
        self.assertAlmostEqual(obj.obj_data["start_time"], way[0][0])
        self.assertAlmostEqual(obj.path_data[0][1], way[0][0])
        self.assertGreater(len(obj.path_data), 1)
        # there's only a picture of where they are now
        self.assertEqual(obj.thumbnail_data["frame_time"], self.now)
        self.assertEqual(obj.thumbnail_data["box"], new[2])
        self.assertIn(("frame", self.now), self.updates)

    def test_a_picture_is_sent_once_they_are_known_to_be_alive(self) -> None:
        self.score = 0.75
        obj = self.stand(100)
        self.assertTrue(obj.false_positive)

        self.tell(*range(130, 400, 30))
        self.assertFalse(obj.false_positive)
        # they were nobody until then
        self.assertNotIn("snapshot", self.events)

        self.look(self.GAP, 400)
        self.assertEqual(self.events.count("snapshot"), 1)

        self.look(1, 410)
        self.assertEqual(self.events.count("snapshot"), 1)

    def test_nobody_goes_on_after_the_end(self) -> None:
        obj = self.stand(100)
        ((name, tracked),) = self.tracker.tracked_objects.items()

        while "end_time" not in obj.obj_data:
            self.step(1, [])
            self.pass_on()

        box = obj.obj_data["box"]
        self.state.follow([Step(name, self.now + 1, person(500)[2], 0, 2)])
        self.assertEqual(obj.obj_data["box"], box)


if __name__ == "__main__":
    unittest.main()
