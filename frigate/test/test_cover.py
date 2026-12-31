"""Tests for letting a camera rest while a device follows what moves there."""

import threading
import unittest
from collections.abc import Callable, Iterable
from functools import lru_cache
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.browser_detection import cover
from frigate.browser_detection.clock import TinyCopies
from frigate.browser_detection.cover import (
    CALL_TIME,
    MAX_CALLS,
    MAX_GAP,
    MAX_KINDS,
    MAX_LAG,
    MAX_RETURNS,
    MAX_SILENCE,
    MAX_UNFOUND,
    MEMORY,
    MIN_PAUSE,
    RELAPSE_AFTER,
    Cover,
)
from frigate.browser_detection.help import DeviceHelp
from frigate.browser_detection.looks import SeenObject, TrackedLooks
from frigate.camera.resting import MAX_COVERED_AGE, RestNotes
from frigate.config import CameraConfig, FrigateConfig
from frigate.detectors.detector_config import ModelConfig
from frigate.track import Sight
from frigate.util.matching import Box

START = 1_700_000_000.0
# what has to be added to times in the video of a device to get those of the server
OFFSET = START - 42.0
WIDTH, HEIGHT = 640, 360
# seconds until the server hears of a picture that a device shows
LAG = 0.4
STATIONARY = 50

# where everybody is, by their names, which are their IDs as well
People = dict[str, Box]
Scene = Callable[[float], People]


def person(x: float, y: float = 100, width: float = 40, height: float = 100) -> Box:
    return (round(x), round(y), round(x + width), round(y + height))


def detection(box: Box, label: str = "person", score: float = 0.8) -> tuple[Any, ...]:
    width, height = box[2] - box[0], box[3] - box[1]
    return (label, score, box, width * height, width / height, (0, 0, 320, 320))


def walk(time: float) -> People:
    return {"anna": person(50 + 30 * time)}


def stand(time: float) -> People:
    return {"anna": person(300)}


def nobody(time: float) -> People:
    return {}


def meet(time: float) -> People:
    """Two who walk towards each other, and go past each other at second 7."""
    return {
        "anna": person(100 + 40 * (time - 3), 100),
        "ben": person(420 - 40 * (time - 3), 104),
    }


@lru_cache
def camera_config() -> CameraConfig:
    config = FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "cameras": {
                "yard": {
                    "ffmpeg": {
                        "inputs": [{"path": "rtsp://10.0.0.1/", "roles": ["detect"]}]
                    },
                    "detect": {"width": WIDTH, "height": HEIGHT, "fps": 5},
                    "objects": {
                        "track": ["person", "car"],
                        "filters": {"person": {"min_area": 1000}},
                    },
                }
            },
        }
    )
    return config.cameras["yard"]


class KnownClock:
    """It's known from the start which moment a device shows."""

    def __init__(self) -> None:
        self.offset: float | None = OFFSET

    def note(self, time: float, copy: np.ndarray, now: float) -> None:
        pass

    def compare(self, seen: TinyCopies, now: float) -> None:
        pass


class CoverTest(unittest.TestCase):
    """A camera at 5 pictures per second, and devices that show it."""

    def setUp(self) -> None:
        clock = patch.object(cover, "PictureClock", KnownClock)
        clock.start()
        self.addCleanup(clock.stop)
        self.cover = Cover(camera_config())
        # seconds since the start
        self.now = 0.0
        # the numbers that devices have for people
        self.numbers: dict[str, int] = {}

    def seen(
        self,
        name: str,
        box: Box,
        label: str = "person",
        score: float = 0.8,
        has_moved: bool = True,
        is_sure: bool = True,
    ) -> SeenObject:
        number = self.numbers.setdefault(name, 100 + len(self.numbers))
        left, top, right, bottom = box
        shares = (left / WIDTH, top / HEIGHT, right / WIDTH, bottom / HEIGHT)
        return SeenObject(number, label, score, shares, has_moved, is_sure)

    def message(
        self,
        looks: dict[float, People],
        device: int = 1,
        make: str = "phone",
        stream: int = 1,
        is_over: bool = False,
        **options: Any,
    ) -> TrackedLooks:
        """What a device tells about who was where at some times."""
        return TrackedLooks(
            device,
            stream,
            START + self.now,
            [
                (
                    START + time - OFFSET,
                    [self.seen(*who, **options) for who in people.items()],
                )
                for time, people in looks.items()
            ],
            None,
            is_over,
            make,
        )

    def tell(self, looks: dict[float, People], **options: Any) -> None:
        self.cover.hear([self.message(looks, **options)])

    def tracked(self, people: People, motionless: int = 0) -> dict[str, dict[str, Any]]:
        """What the server tracks in the current picture."""
        return {
            name: {
                "label": "person",
                "box": box,
                "score": 0.8,
                "frame_time": START + self.now,
                "motionless_count": motionless,
            }
            for name, box in people.items()
        }

    def look(
        self,
        people: People,
        motionless: int = 0,
        strangers: Iterable[Box] = (),
        is_alone: bool = False,
    ) -> None:
        """Let the server look at a picture itself.

        Args:
            people: Whom it finds
            motionless: For how many pictures they have been standing there
            strangers: Whom it isn't sure of yet
            is_alone: Whether that's one of the few pictures of a camera that rests
        """
        others: list[tuple[str | None, Box]] = [(None, box) for box in strangers]
        others += people.items() if motionless < STATIONARY else []
        self.cover.note(
            START + self.now,
            self.tracked(people, motionless),
            [detection(box) for box in [*people.values(), *strangers]],
            others,
            is_alone,
        )

    def watch(
        self,
        seconds: float,
        scene: Scene,
        shown: Scene | None = None,
        motionless: int = 0,
        **options: Any,
    ) -> None:
        """Let time pass while the server looks at all pictures, and a device as well.

        Args:
            seconds: How long
            scene: Who is where at which time
            shown: What the device sees, if that's something else
            motionless: For how many pictures the server has seen them stand there
            options: Those of `tell`
        """
        for _ in range(round(seconds * 5)):
            self.now = round(self.now + 0.2, 1)
            self.look(scene(self.now), motionless)
            time = round(self.now - LAG, 1)

            if time > 0:
                self.tell({time: (shown or scene)(time)}, **options)

    def pass_by(self, seconds: float, scene: Scene, **options: Any) -> float:
        """Let time pass of which only a device tells.

        Returns:
            The current time of the server
        """
        first = round(self.now - LAG + 0.2, 1)
        self.now = round(self.now + seconds, 1)
        times = np.arange(first, self.now + 0.1, 0.2).round(1)
        self.tell({float(time): scene(time) for time in times}, **options)
        return START + self.now

    @property
    def is_on(self) -> bool:
        return self.cover.is_on(START + self.now)

    def number(self, name: str) -> int | None:
        """Whom of those that the device follows the server takes for one of its own."""
        return self.cover.viewers[1].links.get(name)


class TestTrust(CoverTest):
    def test_a_device_has_to_show_that_it_sees_the_same(self) -> None:
        self.watch(2, walk)
        self.assertFalse(self.is_on)

        self.watch(4, walk)
        self.assertTrue(self.is_on)

    def test_not_if_it_sees_something_else(self) -> None:
        for shown in (nobody, lambda time: {"ben": person(550)}):
            with self.subTest(shown=shown):
                self.setUp()
                self.watch(12, walk, shown)

                self.assertFalse(self.is_on)

    def test_what_stands_around_says_nothing(self) -> None:
        self.watch(12, stand, motionless=STATIONARY)

        self.assertFalse(self.is_on)

    def test_trust_can_be_lost(self) -> None:
        self.watch(6, walk)
        self.assertTrue(self.is_on)

        self.watch(1.2, stand, nobody)
        self.assertTrue(self.is_on)

        self.watch(8, stand, nobody)
        self.assertFalse(self.is_on)

        # and it has to show all of it again to get it back
        self.watch(2, stand)
        self.assertFalse(self.is_on)
        self.watch(18, stand)
        self.assertTrue(self.is_on)

    def test_the_next_one_of_its_kind_is_trusted_at_once(self) -> None:
        self.watch(6, walk)
        self.tell({}, is_over=True)
        self.assertFalse(self.is_on)

        for make, is_trusted in (("computer", False), ("phone", True)):
            with self.subTest(make=make):
                for device in self.cover.viewers:
                    self.tell({}, device=device, is_over=True)

                self.watch(2, nobody, device=len(self.cover.viewers) + 1, make=make)

                self.assertIs(self.is_on, is_trusted)

    def test_a_kind_that_does_worse_is_not_trusted_any_more(self) -> None:
        self.watch(6, walk)
        self.watch(12, stand, nobody)

        self.watch(2, nobody, device=2)

        self.assertFalse(self.is_on)
        self.assertEqual(self.cover.records, {})

    def test_only_so_many_kinds_are_remembered(self) -> None:
        self.watch(6, walk)

        for i in range(2 * MAX_KINDS):
            self.cover.viewers[1].make = str(i)
            self.cover._remember(self.cover.viewers[1])

        self.assertEqual(len(self.cover.records), MAX_KINDS)
        self.assertIn(str(2 * MAX_KINDS - 1), self.cover.records)


class TestWord(CoverTest):
    """When the word of a device is worth something."""

    def setUp(self) -> None:
        super().setUp()
        self.watch(6, walk)

    def test_silence(self) -> None:
        self.now += MAX_SILENCE - 0.1
        self.assertTrue(self.is_on)

        self.now += 0.2
        self.assertFalse(self.is_on)

        self.watch(1, walk)
        self.assertTrue(self.is_on)

    def test_goodbye(self) -> None:
        self.tell({}, is_over=True)
        self.assertFalse(self.is_on)

        # as when somebody opens another page, and comes back
        self.watch(1, walk)
        self.assertTrue(self.is_on)

    def test_left(self) -> None:
        self.cover.hear([TrackedLooks(1, None, START + self.now, [], None, True)])

        self.assertFalse(self.is_on)
        self.assertEqual(self.cover.viewers, {})

    def test_too_far_behind(self) -> None:
        self.now += 2.5
        self.tell({})

        self.assertFalse(self.is_on)

    def test_too_few_looks(self) -> None:
        for _ in range(4):
            self.now += 1
            self.tell({self.now - LAG: walk(self.now)})

        self.assertFalse(self.is_on)

    def test_nobody_knows_which_moment_it_shows(self) -> None:
        self.cover.viewers[1].clock.offset = None

        self.assertFalse(self.is_on)
        self.assertFalse(self.cover.reaches(START))
        self.assertFalse(self.cover.has_told(START + 5))
        self.assertEqual(self.cover.followed_at, 0)

    def test_another_video(self) -> None:
        self.tell({}, stream=2)

        self.assertEqual(self.cover.viewers[1].looks, [])
        self.assertFalse(self.is_on)

        self.watch(1, walk, stream=2)
        self.assertTrue(self.is_on)

    def test_keeps_to_one_device(self) -> None:
        def let_both_tell(seconds: float) -> None:
            for _ in range(round(seconds * 5)):
                self.watch(0.2, walk)
                self.tell({self.now - LAG: walk(self.now - LAG)}, device=2)

        let_both_tell(3)
        self.assertTrue(self.is_on)
        self.assertEqual(self.cover.chosen, 1)

        self.tell({}, is_over=True)
        self.assertTrue(self.is_on)
        self.assertEqual(self.cover.chosen, 2)

        # other numbers for everybody again would only cause mistakes
        let_both_tell(3)
        self.assertTrue(self.is_on)
        self.assertEqual(self.cover.chosen, 2)

    def test_pauses_get_longer(self) -> None:
        for pause in (MIN_PAUSE, 2 * MIN_PAUSE, 4 * MIN_PAUSE):
            with self.subTest(pause=pause):
                self.cover.fail(START + self.now)
                self.assertFalse(self.is_on)

                self.watch(pause - 0.4, stand)
                self.assertFalse(self.is_on)

                self.watch(0.6, stand)
                self.assertTrue(self.is_on)

        self.watch(RELAPSE_AFTER + 1, stand)
        self.cover.fail(START + self.now)
        self.watch(MIN_PAUSE + 0.2, stand)
        self.assertTrue(self.is_on)


class TestLooks(CoverTest):
    """What a device was following at a time."""

    def at(self, time: float) -> dict[str, tuple[float, ...]] | None:
        there = self.cover.viewers[1].at(START + time)
        return there and {
            name: tuple(round(side, 1) for side in there[i + 1].box)
            for i, name in enumerate(self.numbers)
            if i + 1 in there
        }

    def test_between_two_looks(self) -> None:
        self.tell({1.0: {"anna": person(100)}, 1.4: {"anna": person(140, height=120)}})

        self.assertEqual(self.at(1.0), {"anna": person(100)})
        self.assertEqual(self.at(1.1), {"anna": (110, 100, 150, 205)})
        self.assertEqual(self.at(1.4), {"anna": person(140, height=120)})

    def test_close_to_a_look(self) -> None:
        self.tell({1.0: {"anna": person(100)}})

        self.assertEqual(self.at(0.95), {"anna": person(100)})
        self.assertEqual(self.at(1.05), {"anna": person(100)})
        self.assertIsNone(self.at(0.8))
        self.assertIsNone(self.at(1.2))

    def test_nobody_was_there(self) -> None:
        self.tell({1.0: {}, 1.4: {}})

        self.assertEqual(self.at(1.2), {})

    def test_somebody_comes(self) -> None:
        self.tell({1.0: {}, 1.4: {"anna": person(140)}})

        self.assertEqual(self.at(1.1), {})
        self.assertEqual(self.at(1.3), {"anna": person(140)})

    def test_too_long_without_a_look(self) -> None:
        self.tell({1.0: walk(1), 1.0 + MAX_GAP + 0.2: walk(2.2)})

        self.assertIsNone(self.at(1.5))

    def test_has_told_everything(self) -> None:
        for looks, until, has_told in (
            ({3.0: {}, 3.6: {}, 4.4: {}, 5.0: {}}, 5.0, True),
            ({3.0: {}, 3.6: {}, 4.4: {}, 5.0: {}}, 5.3, False),
            ({3.0: {}, 3.6: {}, 4.8: {}, 5.0: {}}, 5.0, False),
        ):
            with self.subTest(looks=looks, until=until):
                self.setUp()
                self.watch(3, walk)
                self.cover.chosen = 1
                self.tell(looks)

                self.assertIs(self.cover.has_told(START + until), has_told)

    def test_how_far_it_has_told(self) -> None:
        self.watch(6, walk)
        self.assertTrue(self.is_on)

        self.assertTrue(self.cover.reaches(START + 6 - LAG))
        self.assertFalse(self.cover.reaches(START + 6))

    def test_going_back_in_the_video(self) -> None:
        self.tell({20.0: walk(1), 20.4: walk(1)})
        # one that was on its way for too long
        self.tell({20.2: {}})
        self.assertEqual(len(self.cover.viewers[1].looks), 2)

        self.tell({5.0: {}})
        self.assertEqual(len(self.cover.viewers[1].looks), 1)

    def test_only_the_last_looks_are_kept(self) -> None:
        self.watch(3 * MEMORY, walk)
        viewer = self.cover.viewers[1]

        self.assertLessEqual(len(viewer.looks), MEMORY * 5 + 1)
        self.assertLessEqual(len(self.cover.found), MEMORY / 0.4 + 1)


class TestNumbers(CoverTest):
    """A device that loses somebody may find them again under another number."""

    def follow(self, *looks: People) -> list[list[int]]:
        """Let a device tell about looks that are half a second apart.

        Returns:
            For whom it takes everybody in each look
        """
        first = 1.0
        self.tell({first + i / 2: people for i, people in enumerate(looks)})
        return [list(look.objects) for look in self.cover.viewers[1].looks]

    def test_somebody_who_got_another_number(self) -> None:
        self.assertEqual(
            self.follow({"a": person(100)}, {}, {"b": person(110)}, {"b": person(120)}),
            [[1], [], [1], [1]],
        )

    def test_somebody_else(self) -> None:
        for name, looks in {
            "too far away": [{"a": person(100)}, {"b": person(130)}],
            "too long ago": [{"a": person(100)}, {}, {}, {}, {"b": person(100)}],
            "too tall": [{"a": person(100)}, {"b": person(100, 80, height=140)}],
            "beside them": [
                {"a": person(100)},
                {"a": person(100), "b": person(106)},
                {"b": person(106)},
            ],
        }.items():
            with self.subTest(name):
                self.setUp()
                self.assertEqual(self.follow(*looks)[-1], [2])

    def test_two_at_once(self) -> None:
        looks = self.follow(
            {"a": person(100), "b": person(108)},
            {"c": person(106), "d": person(102)},
        )

        self.assertEqual(looks, [[1, 2], [2, 1]])

    def test_only_one_can_be_the_same(self) -> None:
        looks = self.follow({"a": person(100)}, {"b": person(108), "c": person(102)})

        self.assertEqual(looks, [[1], [2, 1]])

    def test_the_device_finds_them_itself(self) -> None:
        self.assertEqual(
            self.follow({"a": person(100)}, {}, {}, {}, {"a": person(400)}),
            [[1], [], [], [], [1]],
        )

    def test_somebody_was_taken_for_them_meanwhile(self) -> None:
        looks = self.follow(
            {"a": person(100)},
            {"b": person(106)},
            {"b": person(120), "a": person(60)},
            {"a": person(60), "b": person(120)},
        )

        self.assertEqual(looks, [[1], [1], [1, 2], [2, 1]])

    def test_numbers_are_forgotten(self) -> None:
        for i in range(200):
            self.tell({1.0 + i / 5: {str(i): person(100 + 300 * (i % 2))}})

        viewer = self.cover.viewers[1]
        self.assertLessEqual(len(viewer.numbers), len(viewer.looks))
        self.assertEqual(len(viewer.last), 2)


class TestMovement(CoverTest):
    """Whether a device follows whatever moves."""

    def setUp(self) -> None:
        super().setUp()
        self.watch(6, walk)
        self.assertTrue(self.is_on)

    def test_somebody_walks(self) -> None:
        self.assertAlmostEqual(
            self.cover.followed_at, START + self.now - LAG, delta=0.41
        )
        self.assertTrue(self.cover.is_following)

    def test_nobody_moves(self) -> None:
        before = self.now
        self.watch(4, lambda _: walk(before))

        self.assertAlmostEqual(self.cover.followed_at, START + before, delta=0.5)
        self.assertFalse(self.cover.is_following)

    def test_a_guess_does_not_count(self) -> None:
        before = self.now
        self.watch(4, walk, is_sure=False)

        self.assertLess(self.cover.followed_at, START + before + 0.1)

    def test_its_last_word_counts(self) -> None:
        """It can't have told about the time of the current picture yet."""
        self.watch(1, walk)
        self.now += 1.5
        self.look(walk(self.now))

        self.assertTrue(self.cover.is_following)


class TestNewcomers(CoverTest):
    """Somebody comes while the camera rests."""

    def setUp(self) -> None:
        super().setUp()
        self.watch(6, walk)
        self.watch(1, nobody)
        self.assertTrue(self.is_on)

    def call(self) -> float | None:
        came_at = self.cover.call(START + self.now)
        return None if came_at is None else round(came_at - START, 1)

    def come(self, seconds: float, name: str = "ben", **options: Any) -> None:
        """Let somebody walk through the picture, of whom only a device knows."""
        since = self.now
        self.pass_by(
            seconds,
            lambda time: (
                {name: person(300 + 30 * (time - since))} if time > since else {}
            ),
            **options,
        )

    def test_wakes_the_camera(self) -> None:
        self.assertIsNone(self.call())

        self.come(1)
        self.assertEqual(self.call(), 7.2)

        # but only once for the same person
        self.come(0.6)
        self.assertIsNone(self.call())

    def test_not_for_everything(self) -> None:
        for options in (
            {"is_sure": False},
            {"has_moved": False},
            {"label": "dog"},
        ):
            with self.subTest(options=options):
                self.setUp()
                self.come(1, **options)
                self.assertIsNone(self.call())

        self.setUp()
        # too small, by the settings
        self.pass_by(1, lambda _: {"ben": person(300, width=10, height=30)})
        self.assertIsNone(self.call())

    def test_not_for_somebody_the_server_knows(self) -> None:
        self.watch(2, stand)
        self.pass_by(1, stand)

        self.assertIsNone(self.call())

    def test_not_for_somebody_the_server_could_not_find(self) -> None:
        """It has looked for them in every picture already."""
        self.watch(2, nobody, stand)
        self.pass_by(1, stand)

        self.assertIsNone(self.call())

    def test_not_for_another_number(self) -> None:
        self.watch(2, stand)

        self.pass_by(1, lambda _: {"somebody": person(305)})

        self.assertIsNone(self.call())

    def test_not_for_who_may_be_somebody_else(self) -> None:
        """The device has just lost somebody there. It isn't sure that they're the same,
        so the server has to find that out when it looks the next time."""
        for name, box, found, is_called in (
            ("close", person(330), stand, False),
            ("taller", person(300, 75, height=150), stand, False),
            ("too far away", person(400), stand, True),
            # the server has looked for them in every picture already
            ("close to somebody it couldn't find", person(330), nobody, False),
        ):
            with self.subTest(name):
                self.setUp()
                self.watch(2, found, stand)
                self.pass_by(0.2, stand)
                anna = self.number("anna")

                self.pass_by(1, lambda _, box=box: {"somebody": box})

                self.assertNotIn(anna, self.cover.viewers[1].looks[-1].objects)
                self.assertIs(self.call() is not None, is_called)

    def test_for_who_may_be_somebody_the_server_does_not_know(self) -> None:
        # nobody was sure about them until then
        self.come(0.4, is_sure=False)
        self.pass_by(1, lambda _: {"somebody": person(340)})

        self.assertIsNotNone(self.call())

    def test_for_somebody_who_was_missed_in_a_single_picture(self) -> None:
        self.come(2)
        self.look({}, is_alone=True)
        self.come(1)

        self.assertIsNotNone(self.call())

    def test_not_too_often(self) -> None:
        def come_and_go(times: int) -> int:
            calls = 0

            for i in range(times):
                self.come(1, f"{self.now}")
                calls += self.call() is not None
                self.pass_by(2, nobody)

            return calls

        self.assertEqual(come_and_go(MAX_CALLS + 3), MAX_CALLS)

        self.pass_by(CALL_TIME, nobody)
        self.assertEqual(come_and_go(1), 1)

    def test_gone_again(self) -> None:
        self.come(1)
        time = self.pass_by(1, nobody)

        self.assertTrue(self.cover.is_anyone_missing(time))
        # and that's all that there is to them
        self.assertFalse(self.cover.is_anyone_missing(time))

    def test_still_there(self) -> None:
        self.come(2)

        self.assertFalse(self.cover.is_anyone_missing(START + self.now))

    def test_only_a_glimpse(self) -> None:
        self.come(0.4)
        time = self.pass_by(1.6, nobody)

        self.assertFalse(self.cover.is_anyone_missing(time))

    def test_not_too_often_for_those_who_are_gone(self) -> None:
        wakes = 0

        for i in range(MAX_RETURNS + 3):
            self.come(1, f"{i}")
            wakes += self.cover.is_anyone_missing(self.pass_by(2, nobody))
            self.look({}, is_alone=True)

        self.assertEqual(wakes, MAX_RETURNS)

    def test_without_a_device(self) -> None:
        self.tell({}, is_over=True)
        self.assertFalse(self.is_on)

        self.assertIsNone(self.call())
        self.assertFalse(self.cover.is_anyone_missing(START + self.now))


class TestSomebodyAlone(CoverTest):
    """The server has found somebody who the device doesn't follow."""

    def setUp(self) -> None:
        super().setUp()
        self.watch(6, walk)
        self.watch(1, nobody)
        self.assertTrue(self.is_on)
        self.before = START + self.now

    def test_who_is_followed(self) -> None:
        self.watch(3, stand)

        self.assertLess(self.cover.alone_at, self.before)

    def test_who_is_not(self) -> None:
        self.watch(1, stand, nobody)

        self.assertAlmostEqual(self.cover.alone_at, START + self.now - LAG, delta=0.41)

    def test_who_is_not_sure_yet(self) -> None:
        for score, is_alone in ((0.8, True), (0.6, False)):
            with self.subTest(score=score):
                self.setUp()
                box = person(300)
                self.cover.note(
                    START + self.now + 0.4,
                    {},
                    [detection(box, score=score)],
                    [(None, box)],
                    False,
                )
                self.pass_by(1, nobody)

                self.assertIs(self.cover.alone_at > self.before, is_alone)

    def test_who_only_stands_there(self) -> None:
        self.watch(2, stand, nobody, motionless=STATIONARY)

        self.assertLess(self.cover.alone_at, self.before)

    def test_who_is_out_of_sight_for_a_moment(self) -> None:
        self.watch(3, stand)
        blink = self.now

        self.watch(
            2, stand, lambda time: {} if 0 <= time - blink < 0.4 else stand(time)
        )

        self.assertLess(self.cover.alone_at, self.before)

    def test_without_a_device(self) -> None:
        self.tell({}, is_over=True)
        self.cover.viewers.clear()

        self.look(stand(0))

        self.assertEqual(self.cover.alone_at, START + self.now)


class TestGap(CoverTest):
    """Two seconds of which the server only gets the last picture."""

    def setUp(self) -> None:
        super().setUp()
        self.watch(6, meet)
        self.assertTrue(self.is_on)
        self.people = meet(self.now)

    def claims(self, *boxes: Box, score: float = 0.8) -> dict[Box, Any]:
        return self.cover.claims(
            START + self.now, [detection(box, score=score) for box in boxes]
        )

    def test_who_is_who(self) -> None:
        self.pass_by(2, meet)
        anna, ben = meet(self.now).values()

        claims = self.claims(ben, anna)

        self.assertEqual(claims[anna].id, "anna")
        self.assertEqual(claims[ben].id, "ben")
        self.assertIsNone(claims[anna].since)

    def test_somebody_new(self) -> None:
        def come(time: float) -> People:
            return meet(time) | (
                {"cleo": person(600 - 30 * (time - 6))} if time > 6.7 else {}
            )

        self.pass_by(2, come)
        new = come(self.now)["cleo"]

        claim = self.claims(new)[new]

        self.assertIsNone(claim.id)
        # they were seen beside each other
        self.assertEqual(claim.others, {"anna", "ben"})
        self.assertAlmostEqual(claim.first.time, START + 6.8)
        np.testing.assert_allclose(claim.first.box, come(6.8)["cleo"], atol=0.1)
        self.assertAlmostEqual(claim.since, START + 6.8)

    def test_somebody_new_who_is_not_sure(self) -> None:
        for seconds, score, is_sure, is_enough in (
            (1.2, 0.6, True, True),
            (1.2, 0.6, False, False),
            # one of them is enough
            (1.2, 0.8, False, True),
            (0.2, 0.6, True, False),
        ):
            with self.subTest(seconds=seconds, score=score, is_sure=is_sure):
                self.setUp()
                new = person(560)
                self.pass_by(
                    2,
                    lambda time: (
                        meet(time) | ({"cleo": new} if time > 8 - seconds else {})
                    ),
                    is_sure=is_sure,
                )

                claim = self.claims(new, score=score)[new]

                self.assertIs(claim.since is not None, is_enough)

    def test_somebody_who_was_there_before(self) -> None:
        """The server hasn't found them in the last picture, so they begin after it."""
        self.watch(2, meet, lambda time: meet(time) | {"cleo": person(560)})
        last = self.now
        self.pass_by(2, lambda time: meet(time) | {"cleo": person(560)})

        claim = self.claims(person(560))[person(560)]

        self.assertAlmostEqual(claim.since, START + last)

    def test_nothing_that_it_does_not_see(self) -> None:
        self.pass_by(2, meet)

        self.assertEqual(self.claims(person(580)), {})
        self.assertEqual(self.claims(), {})

    def test_somebody_who_has_left(self) -> None:
        """They were gone before the other one came, so they may be the same."""

        def change(time: float) -> People:
            if time <= 6.6:
                return {"anna": meet(time)["anna"]}

            return {"cleo": person(560)} if time > 7.2 else {}

        self.pass_by(2, change)

        self.assertEqual(self.claims(person(560))[person(560)].others, set())

    def places(self, motionless: int = 0) -> dict[str, Sight]:
        tracked = self.tracked(self.people, motionless)

        for obj in tracked.values():
            obj["frame_time"] = START + 6

        return self.cover.places(START + self.now, tracked)

    def test_where_they_have_got_to(self) -> None:
        self.pass_by(2, meet)

        self.assertEqual(
            self.places(),
            {name: Sight(START + 8, box) for name, box in meet(self.now).items()},
        )

    def test_the_boxes_of_the_server_are_kept(self) -> None:
        """Those of the device are larger, so they only tell which way it went."""

        def larger(time: float) -> People:
            return {
                name: (box[0] - 5, box[1] - 10, box[2] + 5, box[3] + 10)
                for name, box in meet(time).items()
            }

        self.setUp()
        self.watch(3, meet, larger)
        self.people = meet(self.now)
        self.pass_by(2, larger)
        tracked = self.tracked(self.people)

        for obj in tracked.values():
            obj["frame_time"] = START + 9

        places = self.cover.places(START + self.now, tracked)

        for name, box in meet(self.now).items():
            np.testing.assert_allclose(places[name].box, box, atol=2)

    def test_somebody_who_comes_closer(self) -> None:
        def grow(time: float) -> People:
            size = 1 + 0.25 * max(0.0, time - 6)
            x, y = 260 - 20 * size, 150 - 50 * size
            return {"anna": person(x, y, 40 * size, 100 * size)}

        self.watch(2, lambda _: grow(6))
        self.people = grow(6)
        self.now = 8.0
        self.pass_by(2, lambda time: grow(time - 2))
        tracked = self.tracked(self.people)

        for obj in tracked.values():
            obj["frame_time"] = START + 8

        places = self.cover.places(START + self.now, tracked)

        np.testing.assert_allclose(places["anna"].box, grow(8)["anna"], atol=1)

    def test_somebody_who_was_gone_in_between(self) -> None:
        self.pass_by(2, lambda time: meet(time) if time <= 7 else {})

        places = self.places()

        self.assertAlmostEqual(places["anna"].time, START + 7)
        self.assertEqual(places["anna"].box, meet(7)["anna"])

    def test_who_only_stands_there_does_not_tremble(self) -> None:
        self.pass_by(
            2,
            lambda time: {
                name: (box[0] + round(5 * time) % 3, *box[1:])
                for name, box in self.people.items()
            },
        )

        self.assertEqual(self.places(motionless=STATIONARY), {})

    def test_who_stood_there_and_leaves(self) -> None:
        self.pass_by(2, meet)

        places = self.places(motionless=STATIONARY)

        self.assertEqual(set(places), {"anna", "ben"})

    def test_boxes_stay_within_the_picture(self) -> None:
        self.pass_by(
            2, lambda time: {"anna": person(180 + 230 * (time - 6), 300, 60, 200)}
        )

        for sight in self.places().values():
            left, top, right, bottom = sight.box
            self.assertTrue(0 <= left < right < WIDTH and 0 <= top < bottom < HEIGHT)

    def test_without_a_device(self) -> None:
        self.tell({}, is_over=True)
        self.assertFalse(self.is_on)

        self.assertEqual(self.places(), {})
        self.assertEqual(self.claims(self.people["anna"]), {})
        self.assertEqual(self.vouch(), [])

    def vouch(self, *found: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        """What the server has missed, if it has only found some of it."""
        people = meet(self.now)
        return self.cover.vouch(START + self.now, found, self.tracked(people))

    def test_somebody_who_the_server_does_not_find(self) -> None:
        self.pass_by(2, meet)
        anna, ben = meet(self.now).values()

        (missed,) = self.vouch(detection(ben))

        label, score, box, area, ratio, region = missed
        self.assertEqual((label, score, box), ("person", 0.8, anna))
        self.assertEqual((area, ratio), (4000, 0.4))
        self.assertGreaterEqual(region[2] - region[0], 320)

    def test_somebody_found_close_to_them(self) -> None:
        """It can't be known whether that's them."""
        self.pass_by(2, meet)
        anna, ben = meet(self.now).values()
        close = (anna[0] + 10, *anna[1:3], anna[3] + 5)

        for label, is_missed in (("person", False), ("car", False), ("cat", False)):
            with self.subTest(label=label):
                self.assertEqual(
                    bool(self.vouch(detection(ben), detection(close, label))),
                    is_missed,
                )

        # half of them hides somebody
        behind = (anna[0], anna[1] + 50, anna[2], anna[3])
        self.assertTrue(self.vouch(detection(ben), detection(behind, "car")))

    def test_only_who_it_is_sure_of(self) -> None:
        self.pass_by(2, meet, is_sure=False)

        self.assertEqual(self.vouch(), [])

    def test_not_for_long_if_they_stay(self) -> None:
        """Then it's rather a thing that looks like somebody."""
        self.watch(2, stand)
        since = self.now

        while self.now < since + MAX_UNFOUND + 4:
            self.pass_by(2, stand)
            missed = self.cover.vouch(
                START + self.now, [], self.tracked(stand(self.now))
            )

            with self.subTest(now=self.now):
                self.assertIs(bool(missed), self.now - since <= MAX_UNFOUND)

            self.cover.note(
                START + self.now, self.tracked(stand(self.now)), [], [], True
            )

    def test_what_nobody_looks_at_twice(self) -> None:
        """Whatever the device has seen counts once, at the time it was there."""
        with patch.object(self.cover.seen, "note") as note:
            self.cover.catch_up(START + self.now)
            note.reset_mock()
            self.pass_by(2, meet)
            self.cover.catch_up(START + self.now)
            self.cover.catch_up(START + self.now)

        times = [round(call.args[1] - START, 1) for call in note.call_args_list]
        self.assertEqual(times, [round(6.2 + i / 5, 1) for i in range(10)])
        (report,) = note.call_args.args[0]
        self.assertTrue(report.is_proven)
        np.testing.assert_allclose(
            report.objects[0].box,
            self.seen("anna", meet(8)["anna"]).box,
        )


class TestSteps(CoverTest):
    """Where they were in the pictures that the server has left out."""

    def setUp(self) -> None:
        super().setUp()
        self.watch(6, meet)
        self.assertTrue(self.is_on)

    def steps(
        self, people: People, motionless: int = 0, is_current: bool = False
    ) -> dict[float, People]:
        """What there is to tell.

        Args:
            people: Whom the server has found in the last picture, at second 6
            motionless: For how many pictures they have been standing there
            is_current: Whether there's a new picture right now
        """
        tracked = self.tracked(people, motionless)

        for obj in tracked.values():
            obj["frame_time"] = START + 6

        time = START + self.now if is_current else None
        steps = self.cover.steps(time, tracked)
        return {round(moment - START, 1): boxes for moment, boxes in steps}

    def test_each_once_and_as_soon_as_possible(self) -> None:
        self.assertEqual(self.steps(meet(6)), {})

        for times in ([6.2, 6.4, 6.6], [6.8, 7.0], [7.2, 7.4, 7.6, 7.8, 8.0, 8.2, 8.4]):
            self.pass_by(0.2 * len(times), meet)

            steps = self.steps(meet(6))

            self.assertEqual(steps, {time: meet(time) for time in times})
            self.assertEqual(self.steps(meet(6)), {})

        for boxes in steps.values():
            self.assertTrue(all(type(side) is int for side in boxes["anna"]))

    def test_up_to_the_current_picture(self) -> None:
        """In that one the server looks for itself."""
        self.pass_by(2, meet)

        steps = self.steps(meet(6), is_current=True)

        self.assertEqual(list(steps), [round(6.2 + i / 5, 1) for i in range(9)])

        self.look(meet(8))
        self.pass_by(0.4, meet)
        self.assertEqual(list(self.steps(meet(6))), [8.2, 8.4])

    def test_nothing_was_left_out(self) -> None:
        self.pass_by(0.2, meet)

        self.assertEqual(self.steps(meet(6), is_current=True), {})

    def test_only_who_was_there(self) -> None:
        self.pass_by(
            1,
            lambda time: {
                name: box
                for name, box in meet(time).items()
                # in the last looks before it's awake again, the device only sees one
                if name == "ben" or time < 6.5
            },
        )

        steps = self.steps(meet(6))

        self.assertEqual(
            [list(boxes) for boxes in steps.values()],
            [["anna", "ben"]] * 2 + [["ben"]] * 3,
        )

    def test_who_stands_there(self) -> None:
        """Their box may tremble a bit, but that's nothing."""
        people = meet(6)
        self.pass_by(
            1,
            lambda time: {
                name: (box[0] + round(5 * time) % 3, *box[1:])
                for name, box in people.items()
            },
        )

        self.assertEqual(self.steps(people, motionless=STATIONARY), {})

    def test_who_stood_there_and_leaves(self) -> None:
        self.pass_by(1.4, meet)

        steps = self.steps(meet(6), motionless=STATIONARY)

        # once they are really on their way
        self.assertEqual(list(steps)[-3:], [7.0, 7.2, 7.4])
        self.assertGreater(min(steps), 6.2)
        self.assertEqual(steps[7.4], meet(7.4))

    def test_too_long_ago(self) -> None:
        self.pass_by(MEMORY + 1, stand)

        self.assertEqual(self.steps(meet(6)), {})

    def test_before_the_first_picture(self) -> None:
        self.cover.last_time = float("-inf")
        self.pass_by(1, meet)

        self.assertEqual(self.steps(meet(6)), {})

    def test_without_a_device(self) -> None:
        self.tell({}, is_over=True)
        self.assertFalse(self.is_on)

        self.assertEqual(self.steps(meet(6)), {})

    def test_the_way_of_somebody_new(self) -> None:
        def come(time: float) -> People:
            return meet(time) | (
                {"cleo": person(600 - 30 * (time - 6))} if time > 6.7 else {}
            )

        self.pass_by(2, come)
        # the server's box is a bit larger than the device's
        left, top, right, bottom = come(8)["cleo"]
        box = (left - 4, top - 10, right + 4, bottom + 10)
        (claim,) = self.cover.claims(START + self.now, [detection(box)]).values()

        self.assertAlmostEqual(claim.since, START + 6.8)
        way = {round(time - START, 1): there for time, there in claim.way}
        self.assertEqual(list(way), [6.8, 7.0, 7.2, 7.4, 7.6, 7.8])

        for time, (left, top, right, bottom) in way.items():
            np.testing.assert_allclose(
                (left + 4, top + 10, right - 4, bottom - 10),
                come(time)["cleo"],
                atol=1,
            )

    def test_the_way_of_somebody_known(self) -> None:
        self.pass_by(2, meet)
        claims = self.cover.claims(
            START + self.now, [detection(box) for box in meet(8).values()]
        )

        self.assertEqual({claim.id for claim in claims.values()}, {"anna", "ben"})
        self.assertFalse(any(claim.way for claim in claims.values()))


class TestHelp(CoverTest):
    """What the process that detects for a camera does with it."""

    FRAME = np.zeros((HEIGHT * 3 // 2, WIDTH), np.uint8)

    def setUp(self) -> None:
        super().setUp()
        self.config = camera_config().model_copy(deep=True)
        self.config.detect.enabled = True

        with patch("frigate.browser_detection.help.DeviceLooks") as looks:
            self.help = DeviceHelp("yard", self.config, ModelConfig(), {})

        self.looks = looks.return_value
        self.looks.take_tracked = self.take_tracked
        self.cover = self.help.cover
        self.enterContext(
            patch(
                "frigate.browser_detection.help.time",
                MagicMock(time=lambda: START + self.now),
            )
        )
        self.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        self.notes.decodes = 1
        # what the device sees, and up to when it has told or will ever tell
        self.scene: Scene = walk
        self.told = 0.0
        self.tells_until = 1000.0
        self.messages: list[TrackedLooks] = []
        self.watch(6, walk)
        self.told = self.now - LAG
        self.on_wait: Callable[[], None] = lambda: None

    def take_tracked(self, wait: float = 0.0) -> list[TrackedLooks]:
        """Wait for a message, while the device goes on to tell what it sees."""
        if wait:
            self.now = round(self.now + wait, 1)
            self.on_wait()

        until = min(round(self.now - LAG, 1), self.tells_until)
        looks = {}

        while (time := round(self.told + 0.2, 1)) <= until:
            looks[time] = self.scene(time)
            self.told = time

        messages, self.messages = self.messages, []
        return messages + ([self.message(looks)] if looks else [])

    def leave(self) -> None:
        self.messages.append(self.message({}, is_over=True))
        self.tells_until = 0.0

    def settle(self, has_news: bool = False, after: float = 2.0) -> bool:
        """Let a camera that rests get a picture, some seconds after the last one."""
        self.now = round(self.now + after, 1)
        self.notes.resting = 1
        self.asked_at = self.now
        self.notes.looked_at = START + self.now
        return self.help.settle(
            has_news,
            self.FRAME,
            START + self.now,
            self.notes,
            threading.Event(),
        )

    @property
    def waited(self) -> float:
        """Seconds that it took to settle whether the camera needs all pictures."""
        return round(self.now - self.asked_at, 1)

    def test_waits_for_the_device(self) -> None:
        self.assertFalse(self.settle(has_news=True))

        self.assertEqual(self.waited, LAG)
        self.assertTrue(self.help.is_covered and self.help.fills_gap)
        self.assertEqual(self.notes.is_covered, 1)
        self.assertAlmostEqual(self.notes.followed_at, START + 8, delta=0.41)

    def test_does_not_wait_while_the_camera_is_awake(self) -> None:
        self.notes.looked_at = 0
        self.now = round(self.now + 0.2, 1)
        self.asked_at = self.now

        needs_all = self.help.settle(
            True, self.FRAME, START + self.now, self.notes, threading.Event()
        )

        self.assertFalse(needs_all)
        self.assertEqual(self.waited, 0)
        # it may rest from now on, but there's no gap to fill
        self.assertTrue(self.help.is_covered)
        self.assertFalse(self.help.fills_gap)

    def test_does_not_wait_for_who_follows_nothing(self) -> None:
        self.scene = nobody
        self.watch(2, nobody)
        self.told = self.now - LAG

        self.assertTrue(self.settle(has_news=True))
        self.assertEqual(self.waited, 0)
        self.assertFalse(self.help.fills_gap)

        # if there's nothing new, it's no hurry
        self.assertFalse(self.settle())
        self.assertEqual(self.waited, LAG)
        self.assertTrue(self.help.fills_gap)

    def test_a_device_that_does_not_go_on(self) -> None:
        """It still sends something, but nothing about the time of the picture."""
        for max_lag, waited in ((MAX_LAG, MAX_LAG - 0.4), (60.0, MAX_COVERED_AGE)):
            with self.subTest(max_lag=max_lag), patch.object(cover, "MAX_LAG", max_lag):
                self.setUp()
                self.tells_until = self.now + 1.6
                self.on_wait = lambda: self.messages.append(self.message({}))

                self.assertTrue(self.settle(has_news=True))

                self.assertAlmostEqual(self.waited, waited, delta=0.25)
                self.assertFalse(self.help.is_covered)
                self.assertEqual(self.notes.is_covered, 0)

    def test_nobody_is_waited_for_again_and_again(self) -> None:
        self.cover.fail(START + self.now)

        self.assertTrue(self.settle(has_news=True))
        self.assertEqual(self.waited, 0)

        self.watch(MIN_PAUSE, walk)
        self.told = self.now - LAG
        self.assertFalse(self.settle(has_news=True))
        self.assertEqual(self.waited, LAG)

    def test_a_device_that_leaves_meanwhile(self) -> None:
        self.on_wait = self.leave

        self.assertTrue(self.settle(has_news=True))

        self.assertEqual(self.waited, 0.1)
        self.assertFalse(self.help.fills_gap)

    def test_does_not_wait_when_everything_stops(self) -> None:
        stop = threading.Event()
        stop.set()
        self.now += 2
        self.asked_at = self.now
        self.notes.looked_at = START + self.now

        self.help.settle(True, self.FRAME, START + self.now, self.notes, stop)

        self.assertEqual(self.waited, 0)

    def test_something_begins_to_move_meanwhile(self) -> None:
        """The stream says so, but the device follows nothing."""
        self.scene = nobody
        self.watch(2, nobody)
        self.told = self.now - LAG
        self.on_wait = lambda: setattr(self.notes, "is_alarmed", 1)

        self.assertTrue(self.settle())

        self.assertEqual(self.waited, 0.1)

    def test_where_they_were_in_between(self) -> None:
        """As soon as it's known while the camera rests, the rest with the picture."""
        tracker = MagicMock(tracked_objects=self.tracked(walk(self.now)))

        def told() -> list[float]:
            calls = tracker.follow.call_args_list
            tracker.follow.reset_mock()
            return [round(call.args[0] - START, 1) for call in calls]

        self.settle()
        self.now = self.asked_at
        self.help.start_frame(START + self.now)
        self.help.follow(tracker)
        self.assertEqual(told(), [round(6.2 + i / 5, 1) for i in range(9)])
        self.help.note(START + self.now, self.tracked(walk(self.now)), [], self.notes)

        self.now = round(self.now + 1, 1)
        self.help.listen(self.notes)
        self.notes.resting = 0
        self.help.follow(tracker, self.notes)
        # the camera goes through all of them itself
        self.assertEqual(told(), [])

        self.notes.resting = 1
        self.help.follow(tracker, self.notes)
        self.assertEqual(told(), [8.2, 8.4, 8.6])

        self.leave()
        self.help.listen(self.notes)
        self.help.follow(tracker, self.notes)
        self.assertEqual(told(), [])

    def test_somebody_who_is_gone_again(self) -> None:
        self.watch(1, nobody)
        self.told = self.now - LAG
        since = self.now
        self.scene = lambda time: (
            {"ben": person(300 + 30 * (time - since))}
            if 0.3 < time - since < 1.7
            else {}
        )

        self.assertTrue(self.settle())
        self.assertTrue(self.help.fills_gap)

    def test_somebody_new_wakes_a_camera(self) -> None:
        self.assertFalse(self.settle())
        self.notes.moving_at = START + self.asked_at
        came_at = round(self.now + 0.4, 1)
        self.scene = lambda time: (
            walk(time)
            | ({"ben": person(560 - 30 * (time - came_at))} if time >= came_at else {})
        )

        for _ in range(12):
            self.now = round(self.now + 0.1, 1)
            self.help.listen(self.notes)

        self.assertAlmostEqual(self.notes.busy_at, START + came_at, delta=0.21)

    def test_a_device_that_leaves_wakes_a_camera(self) -> None:
        for moves in (True, False):
            with self.subTest(moves=moves):
                self.setUp()
                self.settle()
                self.notes.moving_at = START + self.asked_at - (0 if moves else 2)
                self.help.listen(self.notes)
                self.assertEqual(self.notes.busy_at, 0)

                self.leave()
                self.now += 0.1
                self.help.listen(self.notes)

                self.assertEqual(self.notes.is_covered, 0)
                self.assertEqual(self.notes.busy_at, START + self.now if moves else 0)

                # once is enough
                self.notes.busy_at = 0
                self.help.listen(self.notes)
                self.assertEqual(self.notes.busy_at, 0)

    def test_a_silent_device_wakes_a_camera(self) -> None:
        self.settle()
        self.notes.moving_at = START + self.asked_at
        self.tells_until = 0.0
        since = self.now

        while not self.notes.busy_at and self.now < since + 10:
            self.now += 0.1
            self.help.listen(self.notes)

        self.assertAlmostEqual(self.now - since, MAX_SILENCE, delta=0.3)

    def test_who_is_awake_need_not_wake_up(self) -> None:
        self.settle()
        self.notes.resting = 0
        self.notes.moving_at = START + self.asked_at
        self.leave()

        self.help.listen(self.notes)

        self.assertEqual(self.notes.busy_at, 0)

    def test_only_where_it_helps(self) -> None:
        def is_wanted() -> bool:
            self.looks.want_tracks.reset_mock()
            self.settle()
            (is_wanted,) = self.looks.want_tracks.call_args.args
            self.assertEqual(self.notes.is_covered, is_wanted)
            return bool(is_wanted)

        config = self.config
        self.assertTrue(is_wanted())

        for thing, name, value in (
            # ffmpeg decodes everything anyway
            (self.notes, "decodes", 0),
            (config.detect.cpu_saver, "rest", False),
            (config.detect.cpu_saver, "rest_while_watched", False),
            (config.detect, "enabled", False),
            # each picture may be the one where these can be read
            (config.face_recognition, "enabled", True),
            (config.lpr, "enabled", True),
        ):
            with self.subTest(name=name):
                before = getattr(thing, name)
                setattr(thing, name, value)
                self.assertFalse(is_wanted())

                setattr(thing, name, before)
                self.assertTrue(is_wanted())

    def test_what_happens_after_the_picture(self) -> None:
        """Who the device doesn't follow needs all pictures, the others don't."""
        for others, is_busy in ((("anna",), False), (("anna", "ben"), True)):
            with self.subTest(others=others):
                self.setUp()
                self.settle()
                self.now = self.asked_at
                people = walk(self.now) | {"ben": person(560)}
                frame_time = START + self.now
                self.help.start_frame(frame_time)
                tracked = self.tracked({name: people[name] for name in others})
                self.help.mark(
                    tracked.values(), [detection(people[name]) for name in others], []
                )

                self.help.note(
                    frame_time,
                    tracked,
                    [(name, people[name]) for name in others],
                    self.notes,
                )

                self.assertEqual(self.notes.busy_at, frame_time if is_busy else 0)

    def test_without_a_device_everything_that_moves_counts(self) -> None:
        self.leave()
        self.settle()
        frame_time = START + self.asked_at

        self.help.note(frame_time, {}, [(None, person(300))], self.notes)

        self.assertEqual(self.notes.busy_at, frame_time)


if __name__ == "__main__":
    unittest.main()
