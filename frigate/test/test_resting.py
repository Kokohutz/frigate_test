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

from frigate.camera.resting import (
    ALARM_WINDOW,
    LOG_MEMORY,
    MIN_ALARM_MEMORY,
    STEADY_INTERVALS,
    WATCHING_INTERVAL,
    PicturePicker,
    RestLog,
    RestNotes,
    Rhythm,
    SizeAlarm,
    is_anything_active,
    rest_limit,
)
from frigate.output.output import check_disabled_camera_update
from frigate.stats.util import get_rest_stats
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


class TestRestLimit(unittest.TestCase):
    def limit(self, enabled=True, rest=True, max_delay=1.0, retry_interval=10):
        saver = SimpleNamespace(enabled=enabled, rest=rest, max_delay=max_delay)
        return rest_limit(
            SimpleNamespace(
                detect=SimpleNamespace(cpu_saver=saver),
                ffmpeg=SimpleNamespace(retry_interval=retry_interval),
            )
        )

    def test_follows_the_cpu_saver(self) -> None:
        self.assertEqual(self.limit(), 1)
        self.assertEqual(self.limit(max_delay=2), 2)
        self.assertEqual(self.limit(rest=False), 0)
        self.assertEqual(self.limit(enabled=False), 0)

    def test_camera_does_not_look_offline(self) -> None:
        self.assertEqual(self.limit(max_delay=10), 5)


class TestActivity(unittest.TestCase):
    def is_active(self, *objects, lost=(), untracked=()):
        tracker = SimpleNamespace(
            tracked_objects={
                str(i): {"motionless_count": count} for i, count in enumerate(objects)
            },
            disappeared={str(i): 1 for i in lost},
            untracked_object_boxes=list(untracked),
        )
        return is_anything_active(tracker, 50)

    def test_parked_cars_are_none(self) -> None:
        self.assertFalse(self.is_active())
        self.assertFalse(self.is_active(50, 1000))

    def test_anything_else_is(self) -> None:
        self.assertTrue(self.is_active(1000, 49))
        self.assertTrue(self.is_active(1000, 1000, lost=[1]))
        self.assertTrue(self.is_active(1000, untracked=[(0, 0, 10, 10)]))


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

    def get(self, obstacle: str | None = None, **options) -> dict[str, Any] | None:
        saver = {"enabled": True, "rest": True, "max_delay": 1.0, **options}
        return get_rest_stats(
            SimpleNamespace(
                name=CAMERA,
                enabled=True,
                rest_obstacle=obstacle,
                detect=SimpleNamespace(cpu_saver=SimpleNamespace(**saver)),
                ffmpeg=SimpleNamespace(retry_interval=10),
            )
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
                "resting": True,
                "rested_pct": 81.3,
                "keyframe_interval": 1,
                "awake_cpu": 4.69,
                "resting_cpu": 1.83,
            },
        )

    def test_tell_why_it_never_does(self) -> None:
        notes = RestNotes.open(self.manager, CAMERA)
        self.assertEqual(self.get("hardware")["obstacle"], "hardware")

        notes.interval = 2.05
        self.assertEqual(self.get()["obstacle"], "keyframes")
        self.assertIsNone(self.get(max_delay=2.0)["obstacle"])

        notes.unfit = 1
        self.assertEqual(self.get()["obstacle"], "decoder")

    def test_none_if_it_is_not_meant_to(self) -> None:
        self.assertIsNone(self.get(rest=False))
        self.assertIsNone(self.get(enabled=False))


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
