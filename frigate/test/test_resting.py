"""Tests for when a camera rests."""

import os
import random
import threading
import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.camera import CameraMetrics
from frigate.camera.resting import (
    ALARM_WINDOW,
    AWAKE_TIME,
    COST_TIME,
    COVERED_INTERVAL,
    LOG_MEMORY,
    MAX_AWAKE_COST,
    MAX_COST,
    MAX_COVERED_INTERVAL,
    MAX_PLACE_MEMORY,
    MAX_PLACES,
    MIN_ALARM_MEMORY,
    MIN_PLACE_MEMORY,
    STEADY_INTERVALS,
    WATCHING_INTERVAL,
    PicturePicker,
    RestLog,
    RestNotes,
    Rhythm,
    SizeAlarm,
    StandingThings,
    look_limit,
    rest_limit,
)
from frigate.config.browser_detection import BrowserDetectionConfig
from frigate.output.output import check_disabled_camera_update
from frigate.stats.util import get_rest_stats, stats_snapshot
from frigate.track.object_processing import TrackedObjectProcessor
from frigate.util.image import SharedMemoryFrameManager

CAMERA = f"rest_test_{os.getpid()}"


class TestRestNotes(unittest.TestCase):
    def setUp(self) -> None:
        self.manager = SharedMemoryFrameManager()
        self.addCleanup(self.manager.delete, RestNotes.name(CAMERA))

    def test_processes_share_them(self) -> None:
        RestNotes.create(self.manager, CAMERA)
        capture = RestNotes.open(SharedMemoryFrameManager(), CAMERA)
        detection = RestNotes.open(SharedMemoryFrameManager(), CAMERA)

        capture.looked_at = 1_700_000_000.123
        detection.seen_at = capture.looked_at
        detection.busy_at = 5

        self.assertEqual(capture.seen_at, 1_700_000_000.123)
        self.assertEqual(capture.busy_at, 5)
        self.assertEqual(capture.news_at, 0)

    def test_they_start_blank(self) -> None:
        RestNotes.create(self.manager, CAMERA)
        left_behind = RestNotes.open(SharedMemoryFrameManager(), CAMERA)
        left_behind.resting = left_behind.resting_cost = 1

        RestNotes.create(self.manager, CAMERA)
        notes = RestNotes.open(SharedMemoryFrameManager(), CAMERA)

        self.assertEqual(bytes(notes.buffer[: RestNotes.SIZE]), bytes(RestNotes.SIZE))

    def test_who_has_them_open_can_go_on(self) -> None:
        # the live view asks for pictures while the camera is being started again
        RestNotes.create(self.manager, CAMERA)
        asking = RestNotes.open(SharedMemoryFrameManager(), CAMERA)

        RestNotes.create(self.manager, CAMERA)
        asking.watched_at = 5

        capture = RestNotes.open(SharedMemoryFrameManager(), CAMERA)
        self.assertEqual(capture.watched_at, 5)

    def test_shorter_ones_of_another_version_are_replaced(self) -> None:
        self.manager.create(RestNotes.name(CAMERA), 8)

        RestNotes.create(self.manager, CAMERA)

        notes = RestNotes.open(SharedMemoryFrameManager(), CAMERA)
        self.assertGreaterEqual(len(notes.buffer), RestNotes.SIZE)

    def test_there_may_be_none(self) -> None:
        self.assertIsNone(RestNotes.open(SharedMemoryFrameManager(), CAMERA))

    def test_a_camera_that_goes_away_takes_them_along(self) -> None:
        RestNotes.create(self.manager, CAMERA)

        self.manager.close_camera(CAMERA)

        self.assertNotIn(RestNotes.name(CAMERA), self.manager.shm_store)


def make_config(enabled=True, rest=True, max_delay=1.0, retry_interval=10) -> Any:
    saver = SimpleNamespace(enabled=enabled, rest=rest, max_delay=max_delay)
    return SimpleNamespace(
        detect=SimpleNamespace(cpu_saver=saver),
        ffmpeg=SimpleNamespace(retry_interval=retry_interval),
    )


class TestRestLimit(unittest.TestCase):
    def limit(self, **options) -> float:
        return rest_limit(make_config(**options))

    def test_follows_the_cpu_saver(self) -> None:
        self.assertEqual(self.limit(), 1)
        self.assertEqual(self.limit(max_delay=2), 2)
        self.assertEqual(self.limit(rest=False), 0)
        # the rest of it doesn't matter
        self.assertEqual(self.limit(enabled=False), 1)

    def test_camera_does_not_look_offline(self) -> None:
        self.assertEqual(self.limit(max_delay=10), 5)


class TestLookLimit(unittest.TestCase):
    """How seldom a camera may be looked at while a device follows what moves there."""

    def setUp(self) -> None:
        self.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        self.notes.covered_by = 1
        self.notes.looked_at = self.notes.moving_at = 1_700_000_000.0

    def limit(self, interval: float | None = 1.0, **options) -> float:
        return look_limit(make_config(**options), self.notes, interval)

    def test_without_a_device(self) -> None:
        self.notes.covered_by = 0

        for max_delay in (0.5, 1.0, 3.0):
            self.assertEqual(self.limit(max_delay=max_delay), max_delay)

    def test_follows_the_complete_pictures(self) -> None:
        for interval, expected in (
            (None, COVERED_INTERVAL),
            (1.0, COVERED_INTERVAL),
            (3.0, 3.0),
            (10.0, MAX_COVERED_INTERVAL),
        ):
            with self.subTest(interval=interval):
                self.assertEqual(self.limit(interval), expected)

    def test_a_longer_delay_is_for_when_nothing_moves(self) -> None:
        self.assertEqual(self.limit(max_delay=5.0), COVERED_INTERVAL)

        self.notes.moving_at -= 1
        self.assertEqual(self.limit(max_delay=5.0), 5)
        self.assertEqual(self.limit(max_delay=1.0), COVERED_INTERVAL)

    def test_camera_does_not_look_offline(self) -> None:
        self.assertEqual(self.limit(4.0, retry_interval=6), 3)

    def test_can_be_switched_off(self) -> None:
        self.assertEqual(self.limit(rest=False), 0)


class TestStandingThings(unittest.TestCase):
    """At 5 pictures per second, where something stands after 50 of them."""

    COAT = (4, 160, 40, 250)

    def setUp(self) -> None:
        self.standing = StandingThings()
        self.now = 1_700_000_000.0
        self.tracker = SimpleNamespace(
            tracked_objects={}, disappeared={}, untracked_object_boxes=[]
        )
        self.config = MagicMock()
        self.config.detect.fps = 5
        self.config.detect.stationary.threshold = 50
        self.config.objects.filters = {"person": SimpleNamespace(threshold=0.7)}

    def follow(self, obj_id: str, box: Any, motionless=0, score=0.6, lost=0) -> None:
        self.tracker.tracked_objects[obj_id] = {
            "label": "person",
            "box": box,
            "score": score,
            "motionless_count": motionless,
        }
        self.tracker.disappeared[obj_id] = lost

    def is_active(self, seconds: float = 0.2) -> bool:
        """Whether anything is, some seconds later."""
        self.now += seconds
        return bool(self.standing.what_else(self.tracker, self.now, self.config))

    def flicker(self, seconds: int) -> list[bool]:
        """A coat that is found now and then, never quite the same, as something new."""
        answers = []

        for second in range(seconds):
            box = (4 - second % 3, 160, 40, 240 + 15 * (second % 3))
            self.tracker.tracked_objects.clear()
            self.tracker.untracked_object_boxes = []

            if second % 9 < 2:
                self.tracker.untracked_object_boxes = [box]
            elif second % 9 < 7:
                self.follow(f"coat {second // 9}", box, lost=second % 9 // 5)

            answers += [self.is_active() for _ in range(5)]

        return answers

    def test_nothing_is_none(self) -> None:
        self.assertFalse(self.is_active())

    def test_something_new_is_active_until_it_stood_for_a_while(self) -> None:
        for count in range(50):
            self.follow("person", self.COAT, count)
            self.assertTrue(self.is_active())

        self.follow("person", self.COAT, 50)
        self.assertFalse(self.is_active())

    def test_whoever_walks_is_active(self) -> None:
        for step in range(20 * 5):
            self.follow("person", (6 * step, 160, 6 * step + 40, 250))
            self.assertTrue(self.is_active())

    def test_whoever_walks_where_others_did_is_active(self) -> None:
        for step in range(40):
            self.follow("first", (12 * step, 160, 12 * step + 40, 250))
            self.is_active()

        self.tracker.tracked_objects.clear()
        self.assertFalse(self.is_active(12))

        active = []

        for step in range(40):
            self.follow("second", (12 * step, 160, 12 * step + 40, 250))
            active.append(self.is_active())

        # they might be a coat until they have gone as far as they are wide
        self.assertEqual(active, [step >= 4 for step in range(40)])

    def test_whoever_stops_where_others_did_is_none_after_a_while(self) -> None:
        for step in range(10):
            self.follow("person", (12 * step, 160, 12 * step + 40, 250))
            self.is_active()

        for count in range(50):
            self.follow("person", (108, 160, 148, 250), count)
            self.assertTrue(self.is_active())

        self.follow("person", (108, 160, 148, 250), 50)
        self.assertFalse(self.is_active())

    def test_a_coat_that_is_not_always_found_is_none(self) -> None:
        answers = self.flicker(60)

        # it isn't there at all for two out of nine seconds
        self.assertTrue(all(answers[: 7 * 5]))
        self.assertFalse(any(answers[50:]))

    def test_something_else_next_to_it_is_active(self) -> None:
        self.flicker(60)

        self.tracker.untracked_object_boxes = [(50, 160, 90, 250)]
        self.assertTrue(self.is_active())

    def test_somebody_who_cannot_be_found_any_more_is_active(self) -> None:
        for has_moved, score, is_active in (
            (True, 0.8, True),
            # far away, so that nobody will ever hear about them
            (True, 0.6, False),
            # a coat that looks a lot like somebody
            (False, 0.8, False),
        ):
            with self.subTest(has_moved=has_moved, score=score):
                self.setUp()
                self.follow("a", (300, 160, 340, 250) if has_moved else self.COAT)
                self.is_active()

                for count in range(60):
                    self.follow("a", self.COAT, count, score)
                    self.is_active()

                self.assertFalse(self.is_active())
                self.follow("a", self.COAT, 60, score, lost=1)
                self.assertIs(self.is_active(), is_active)

                # that ends when the tracker gives up on them
                self.tracker.tracked_objects.clear()
                self.assertFalse(self.is_active())
                self.assertEqual(self.standing.objects, {})

    def test_places_are_remembered_for_as_long_as_something_was_there(self) -> None:
        for stood_for, away_for, is_active in (
            (20, MIN_PLACE_MEMORY - 5, False),
            (20, MIN_PLACE_MEMORY + 5, True),
            (300, 290, False),
            (300, 310, True),
            (900, MAX_PLACE_MEMORY - 5, False),
            (900, MAX_PLACE_MEMORY + 5, True),
        ):
            with self.subTest(stood_for=stood_for, away_for=away_for):
                self.setUp()
                self.tracker.untracked_object_boxes = [self.COAT]
                self.is_active(0)
                # as rarely as while the camera rests
                [self.is_active(2) for _ in range(stood_for // 2)]
                self.assertFalse(self.is_active(0))

                self.tracker.untracked_object_boxes = []
                [self.is_active(1) for _ in range(int(away_for) - 1)]

                self.tracker.untracked_object_boxes = [self.COAT]
                self.assertIs(self.is_active(1), is_active)

    def test_only_so_many_places_are_remembered(self) -> None:
        self.tracker.untracked_object_boxes = [self.COAT]
        self.is_active()

        for i in range(3 * MAX_PLACES):
            x, y = 50 * (i % 30), 60 * (i // 30)
            self.tracker.untracked_object_boxes = [self.COAT, (x, y, x + 40, y + 50)]
            self.is_active()

        self.assertLessEqual(len(self.standing.places), MAX_PLACES + 1)
        # but not at the expense of one where something is all the time
        self.tracker.untracked_object_boxes = [self.COAT]
        self.assertFalse(self.is_active())

    def test_clock_that_is_set_back(self) -> None:
        self.flicker(60)

        self.assertFalse(self.is_active())
        self.tracker.untracked_object_boxes = [self.COAT]
        self.assertTrue(self.is_active(-3600))
        self.assertFalse(self.is_active(11))


class TestPicturePicker(unittest.TestCase):
    def picks(self, picker, times):
        return [time for time in times if picker.pick(time)]

    def assert_even(self, picks, fps):
        gaps = [b - a for a, b in zip(picks, picks[1:])]
        self.assertAlmostEqual(sum(gaps) / len(gaps), 1 / fps, delta=0.01 / fps)
        return max(gaps)

    def test_picks_evenly(self) -> None:
        for stream_fps, fps in ((15, 5), (25, 5), (12.5, 5), (30, 10), (20, 7)):
            with self.subTest(stream=stream_fps, detect=fps):
                times = [i / stream_fps for i in range(int(60 * stream_fps))]
                picks = self.picks(PicturePicker(fps), times)

                largest = self.assert_even(picks, fps)
                self.assertLessEqual(largest, 1 / fps + 1 / stream_fps + 1e-6)

    def test_takes_everything_from_a_slow_stream(self) -> None:
        for stream_fps in (2, 5):
            times = [i / stream_fps for i in range(100)]
            self.assertEqual(self.picks(PicturePicker(5), times), times)

    def test_copes_with_a_stream_that_is_not_quite_even(self) -> None:
        rng = random.Random(1)
        times = [i / 5 + rng.uniform(-0.03, 0.03) for i in range(500)]

        self.assertGreater(len(self.picks(PicturePicker(5), times)), 480)

    def test_one_picture_counts_once(self) -> None:
        self.assertEqual(self.picks(PicturePicker(5), [3.0, 3.0, 3.0]), [3.0])

    def test_goes_on_when_the_clock_is_set_anew(self) -> None:
        for start in (0, 5000):
            with self.subTest(start=start):
                picker = PicturePicker(5)
                self.picks(picker, [1000 + i / 15 for i in range(150)])

                times = [start + i / 15 for i in range(150)]
                self.assertAlmostEqual(len(self.picks(picker, times)), 50, delta=2)

    def test_pictures_out_of_order_are_no_new_clock(self) -> None:
        order = [0, 3, 1, 2, 6, 4, 5]
        times = [(i * 7 + j) / 15 for i in range(40) for j in order]

        self.assertLessEqual(len(self.picks(PicturePicker(5), times)), len(times) / 3)

    def test_goes_on_after_a_rest(self) -> None:
        picker = PicturePicker(5)
        picker.pick(10)

        picker.continue_after(20)

        times = [20 + i / 15 for i in range(1, 16)]
        self.assertEqual(len(self.picks(picker, times)), 5)
        self.assertGreater(self.picks(picker, [22, 22.01])[0], 21)


class TestRhythm(unittest.TestCase):
    def test_takes_a_few_to_know(self) -> None:
        rhythm = Rhythm()

        for i in range(STEADY_INTERVALS):
            rhythm.add(i)
            self.assertIsNone(rhythm.interval)
            self.assertFalse(rhythm.keeps_up(1))

        rhythm.add(STEADY_INTERVALS)
        self.assertEqual(rhythm.interval, 1)

    def test_keeps_up_unless_one_is_late(self) -> None:
        rhythm = Rhythm()

        for i in range(20):
            rhythm.add(i * 1.03)

        self.assertTrue(rhythm.keeps_up(1))
        self.assertFalse(rhythm.keeps_up(0.5))

        rhythm.add(25)
        self.assertFalse(rhythm.keeps_up(1))

    def test_a_long_wait_counts_before_it_is_over(self) -> None:
        rhythm = Rhythm()
        self.assertEqual(rhythm.longest(100), 0)

        for i in range(3):
            rhythm.add(100 + i)

        self.assertEqual(rhythm.longest(102.5), 1)
        self.assertEqual(rhythm.longest(140), 38)


class TestSizeAlarm(unittest.TestCase):
    FPS = 15

    def feed(self, alarm, sizes, start=0.0):
        """Returns after how many pictures the alarm went off, None if it didn't."""
        for i, size in enumerate(sizes):
            if alarm.add(start + i / self.FPS, size):
                return i + 1

        return None

    def test_notices_something_that_moves(self) -> None:
        rng = random.Random(1)
        alarm = SizeAlarm()
        still = [int(rng.uniform(300, 500)) for _ in range(60 * self.FPS)]
        self.assertIsNone(self.feed(alarm, still))

        pictures = self.feed(alarm, [2000] * 10, start=60)

        self.assertIsNotNone(pictures)
        self.assertLessEqual(pictures, ALARM_WINDOW * self.FPS)

    def test_stays_silent_for_cameras_that_use_up_their_data_rate(self) -> None:
        rng = random.Random(1)
        alarm = SizeAlarm()
        sizes = [int(rng.gauss(4000, 700)) for _ in range(120 * self.FPS)]

        self.assertIsNone(self.feed(alarm, sizes))

    def test_has_to_know_first_what_is_usual(self) -> None:
        alarm = SizeAlarm()
        few = int(MIN_ALARM_MEMORY * ALARM_WINDOW * self.FPS) - 10

        self.assertIsNone(self.feed(alarm, [100] * few))
        self.assertIsNone(self.feed(alarm, [100000] * 3, start=few / self.FPS))

    def test_learns_from_a_false_alarm(self) -> None:
        alarm = SizeAlarm()
        self.feed(alarm, [100] * 20 * self.FPS)
        rain = [int(size) for size in np.linspace(300, 900, 4 * self.FPS)]
        self.assertIsNotNone(self.feed(alarm, rain[:1] * 10, start=20))

        # it goes on listening until the camera rests again
        for i, size in enumerate(rain):
            self.assertTrue(alarm.add(21 + i / self.FPS, size))

        alarm.dismiss()
        alarm.restart()

        self.assertIsNone(self.feed(alarm, rain[-1:] * 60 * self.FPS, start=25))

    def test_stays_as_attentive_if_something_was_behind_it(self) -> None:
        alarm = SizeAlarm()
        self.feed(alarm, [100] * 20 * self.FPS)
        self.assertIsNotNone(self.feed(alarm, [900] * 60, start=20))

        alarm.restart()

        self.assertIsNone(self.feed(alarm, [100] * 5 * self.FPS, start=30))
        self.assertIsNotNone(self.feed(alarm, [900] * 10, start=35))


class TestRestLog(unittest.TestCase):
    def test_shares_and_costs(self) -> None:
        log = RestLog()
        self.assertEqual((log.rested, log.cost(True), log.cost(False)), (0, 0, 0))

        for i in range(100):
            log.add(i % 4 != 0, 1, 0.002 if i % 4 else 0.02)

        self.assertAlmostEqual(log.rested, 0.75, delta=0.01)
        self.assertAlmostEqual(log.cost(True), 0.2)
        self.assertAlmostEqual(log.cost(False), 2)

    def test_forgets(self) -> None:
        log = RestLog()

        for resting in (True, False):
            for _ in range(int(LOG_MEMORY)):
                log.add(resting, 1, 0)

        self.assertAlmostEqual(log.rested, 1 / 3, delta=0.01)

    def seconds_until_too_much(
        self, awake: float, resting: float = 0.0, share: float = 0.0
    ) -> int | None:
        """Tell when it's noticed that a stream takes too much, if ever.

        Args:
            awake: Percent of a core that it takes while the camera is awake
            resting: Percent of a core that it takes otherwise
            share: Share of the time that the camera rests
        """
        log = RestLog()

        for second in range(1, 3601):
            is_resting = second % 10 < 10 * share
            log.add(is_resting, 1, (resting if is_resting else awake) / 100)

            if excess := log.excess():
                self.assertGreater(excess, MAX_COST)
                return second

        return None

    def test_far_too_much_is_noticed_at_once(self) -> None:
        spent = MAX_AWAKE_COST * AWAKE_TIME
        self.assertEqual(self.seconds_until_too_much(100), spent // 100 + 1)
        self.assertEqual(self.seconds_until_too_much(50), spent // 50 + 1)
        self.assertEqual(
            self.seconds_until_too_much(MAX_AWAKE_COST + 1), int(AWAKE_TIME)
        )
        # also if the camera rests most of the time
        self.assertIsNotNone(self.seconds_until_too_much(50, 1, share=0.8))

    def test_what_matters_otherwise_is_the_average(self) -> None:
        for awake, resting, share, is_too_much in (
            (MAX_COST - 1, 0, 0, False),
            (MAX_COST + 1, 0, 0, True),
            # it's a lot while the camera is awake, but that's rare
            (MAX_AWAKE_COST - 1, 1, 0.7, False),
            (MAX_AWAKE_COST - 1, 1, 0.3, True),
            # complete pictures of a large stream are a lot, too
            (MAX_AWAKE_COST - 1, MAX_COST - 1, 0.7, True),
        ):
            with self.subTest(awake=awake, resting=resting, share=share):
                since = self.seconds_until_too_much(awake, resting, share)
                self.assertEqual(since, COST_TIME if is_too_much else None)


class TestWatching(unittest.TestCase):
    """Whoever asks the API for one picture after the other keeps a camera awake."""

    def setUp(self) -> None:
        self.processor = TrackedObjectProcessor.__new__(TrackedObjectProcessor)
        self.processor.camera_states = {CAMERA: MagicMock()}
        self.processor.camera_states_lock = threading.Lock()
        self.processor.frame_manager = SharedMemoryFrameManager()
        self.processor.last_requested = {}
        manager = self.processor.frame_manager
        RestNotes.create(manager, CAMERA)
        self.addCleanup(manager.delete, RestNotes.name(CAMERA))
        self.notes = RestNotes.open(manager, CAMERA)

    def ask_at(self, now: float) -> None:
        with patch("frigate.track.object_processing.time.time", return_value=now):
            self.processor.get_current_frame(CAMERA)

    def test_single_pictures_do_not_count(self) -> None:
        for i in range(5):
            self.ask_at(1000 + i * (WATCHING_INTERVAL + 1))

        self.assertEqual(self.notes.watched_at, 0)

    def test_one_after_the_other_does(self) -> None:
        for now in (1000, 1000.2):
            self.ask_at(now)

        self.assertEqual(self.notes.watched_at, 1000.2)


class TestStats(unittest.TestCase):
    def setUp(self) -> None:
        self.manager = SharedMemoryFrameManager()
        RestNotes.create(self.manager, CAMERA)
        self.addCleanup(self.manager.delete, RestNotes.name(CAMERA))

    def get(
        self, obstacle: str | None = None, do_devices_help: bool = True, **options
    ) -> dict[str, Any] | None:
        saver = {
            "enabled": True,
            "rest": True,
            "rest_while_watched": True,
            "max_delay": 1.0,
            **options,
        }
        return get_rest_stats(
            SimpleNamespace(
                name=CAMERA,
                enabled=True,
                rest_obstacle=obstacle,
                detect=SimpleNamespace(
                    enabled=True, cpu_saver=SimpleNamespace(**saver)
                ),
                ffmpeg=SimpleNamespace(retry_interval=10),
                face_recognition=SimpleNamespace(enabled=False),
                lpr=SimpleNamespace(enabled=False),
            ),
            do_devices_help,
        )

    def test_tell_how_much_a_camera_rests(self) -> None:
        notes = RestNotes.open(self.manager, CAMERA)
        notes.resting = 1
        notes.interval, notes.rested = 1.0004, 0.8127
        notes.awake_cost, notes.resting_cost = 4.691, 1.833

        self.assertEqual(
            self.get(),
            {
                "obstacle": None,
                "only_watched": False,
                "resting": True,
                "rested_pct": 81.3,
                "keyframe_interval": 1,
                "awake_cpu": 4.69,
                "resting_cpu": 1.83,
            },
        )

    def test_tell_why_it_never_does(self) -> None:
        notes = RestNotes.open(self.manager, CAMERA)
        self.assertEqual(self.get("arguments")["obstacle"], "arguments")

        notes.interval = 2.05
        self.assertEqual(self.get()["obstacle"], "keyframes")
        self.assertIsNone(self.get(max_delay=2.0)["obstacle"])

        notes.unfit = 1
        self.assertEqual(self.get()["obstacle"], "decoder")

        # what a graphics chip decodes doesn't
        notes.unfit, notes.on_chip = 0, 1
        self.assertEqual(self.get()["obstacle"], "hardware")

    def test_tell_that_it_only_does_while_a_device_watches(self) -> None:
        notes = RestNotes.open(self.manager, CAMERA)
        notes.decodes = 1

        def is_only_watched(*args, **options) -> bool:
            return self.get(*args, **options)["only_watched"]

        # it rests at any time
        self.assertFalse(is_only_watched())

        for interval, expected in ((2.05, True), (4.1, True), (5.0, False)):
            with self.subTest(interval=interval):
                notes.interval = interval
                self.assertEqual(self.get()["obstacle"], "keyframes")
                self.assertIs(is_only_watched(), expected)

        notes.interval = 2.05
        self.assertFalse(is_only_watched(max_delay=2.0))
        self.assertFalse(is_only_watched(do_devices_help=False))
        self.assertFalse(is_only_watched(rest_while_watched=False))
        # it doesn't rest for other reasons
        self.assertFalse(is_only_watched("autotracking"))
        notes.unfit, notes.decodes = 1, 0
        self.assertFalse(is_only_watched())

    def test_none_if_it_is_not_meant_to(self) -> None:
        self.assertIsNone(self.get(rest=False))
        self.assertIsNotNone(self.get(enabled=False))

    def test_only_count_on_devices_that_may_help(self) -> None:
        manager = SimpleNamespace(Value=lambda _, value: SimpleNamespace(value=value))
        camera = SimpleNamespace(
            enabled=True, detect=SimpleNamespace(enabled=True, fps=5)
        )
        tracking = {
            "camera_metrics": {CAMERA: CameraMetrics(manager)},
            "detectors": {},
            "started": 0,
            "latest_frigate_version": "",
            "processes": {},
            "is_mqtt_connected": lambda: None,
        }

        for devices, expected in (
            ({}, True),
            ({"enabled": False}, False),
            ({"save": False}, False),
        ):
            config = SimpleNamespace(
                cameras={CAMERA: camera},
                browser_detection=BrowserDetectionConfig(**devices),
                telemetry=SimpleNamespace(
                    stats=SimpleNamespace(network_bandwidth=False)
                ),
            )

            with (
                self.subTest(**devices),
                patch("frigate.stats.util.get_detector_stats", return_value={}),
                patch("frigate.stats.util.embeddings_stats", return_value={}),
                patch("frigate.stats.util.calculate_shm_requirements"),
                patch("frigate.stats.util.get_rest_stats") as get_rest_stats,
            ):
                stats = stats_snapshot(config, tracking, MagicMock())
                get_rest_stats.assert_called_once_with(camera, expected)
                self.assertIs(
                    stats["cameras"][CAMERA]["rest"], get_rest_stats.return_value
                )


class TestBirdseye(unittest.TestCase):
    """Cameras without new pictures turn blank there, but not while they rest."""

    def setUp(self) -> None:
        self.manager = SharedMemoryFrameManager()
        RestNotes.create(self.manager, CAMERA)
        self.addCleanup(self.manager.delete, RestNotes.name(CAMERA))

    def check(self) -> MagicMock:
        detect = SimpleNamespace(width=32, height=32)
        config = SimpleNamespace(
            cameras={CAMERA: SimpleNamespace(enabled=True, detect=detect)}
        )
        birdseye = MagicMock()
        last_pictures = {CAMERA: time.time() - 3}
        check_disabled_camera_update(config, birdseye, {}, last_pictures, self.manager)
        return birdseye.write_data

    def test_picture_stays_while_the_camera_rests(self) -> None:
        RestNotes.open(self.manager, CAMERA).resting = 1
        self.check().assert_not_called()

    def test_camera_that_is_gone_turns_blank(self) -> None:
        self.check().assert_called_once()


if __name__ == "__main__":
    unittest.main()
