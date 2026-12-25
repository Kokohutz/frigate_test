"""Tests for handing pictures on to a detection process that has little time."""

import queue
import unittest
from collections.abc import Callable
from unittest.mock import MagicMock

from frigate.camera.handover import (
    KEPT_UP_FOR,
    MAX_SPARSE_FOR,
    RELAPSE_AFTER,
    SPARSE_FOR,
    Handover,
)
from frigate.camera.resting import RestNotes

CAMERA = "front_door"
FPS = 5
START = 1_700_000_000.0


class HandoverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.queue: queue.Queue = queue.Queue(maxsize=2)
        self.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        self.handover = self.make()
        self.now = START

    def make(self, frame_count: int = 6) -> Handover:
        return Handover(CAMERA, self.queue, FPS, frame_count, 0, self.notes)

    def put(self) -> int:
        """Hand on the next picture, and return how many were left out for it."""
        self.now += 1 / FPS
        return self.handover.put(self.now)

    def take(self) -> tuple[str, float] | None:
        """What detection gets, if there is anything."""
        try:
            return self.queue.get_nowait()
        except queue.Empty:
            return None


class TestPictures(HandoverTest):
    def test_places_go_round(self) -> None:
        names = []

        for _ in range(8):
            self.assertEqual(self.put(), 0)
            name, frame_time = self.take()
            self.assertEqual(frame_time, self.now)
            names.append(name)

        self.assertEqual(names, [f"{CAMERA}_frame{i % 6}" for i in range(8)])
        self.assertFalse(self.notes.is_short)

    def test_short_delays_are_evened_out(self) -> None:
        for _ in range(5):
            self.assertEqual((self.put(), self.put()), (0, 0))
            times = [self.take()[1], self.take()[1]]
            self.assertEqual(times, [self.now - 1 / FPS, self.now])

        self.assertFalse(self.notes.is_short)

    def test_only_the_newest_one_waits_if_there_is_too_little_time(self) -> None:
        self.put()
        self.put()

        self.assertEqual(self.put(), 2)
        self.assertTrue(self.notes.is_short)

        for _ in range(4):
            self.assertEqual(self.put(), 1)

        self.assertEqual(self.take()[1], self.now)
        self.assertIsNone(self.take())
        self.assertEqual(self.put(), 0)

    def test_pictures_in_use_are_never_overwritten(self) -> None:
        self.handover = self.make(frame_count=4)
        # the one that detection is at, and the one that is on its way from there
        in_use: list[str] = []

        for i in range(200):
            self.assertNotIn(self.handover.name, in_use)
            self.put()

            # it takes a while, and not always the same
            if i % 7 in (2, 3, 6):
                name, frame_time = self.take()
                self.assertEqual(frame_time, self.now)
                in_use = [*in_use[-1:], name]

    def test_pictures_from_before_a_restart_of_ffmpeg(self) -> None:
        self.put()
        self.put()
        # it begins with the same places again
        self.handover = self.make()
        name = self.handover.name

        self.assertEqual(self.put(), 2)

        self.assertEqual(self.take(), (name, self.now))
        self.assertNotEqual(self.handover.name, name)

        for _ in range(12):
            self.assertEqual(self.put(), 0)
            self.assertEqual(self.take()[1], self.now)

    def test_keeps_up_again(self) -> None:
        for _ in range(4):
            self.put()

        for _ in range(round(KEPT_UP_FOR * FPS)):
            self.assertTrue(self.notes.is_short)
            self.take()
            self.assertEqual(self.put(), 0)

        self.take()
        self.put()
        self.assertFalse(self.notes.is_short)
        # so there's room for two again
        self.assertEqual(self.put(), 0)


class TestDecoding(HandoverTest):
    """Whether it's worth it to decode every picture."""

    def run_for(
        self,
        seconds: float,
        gets: float,
        interval: float | None = 1.0,
        is_late: Callable[[float], bool] = lambda now: False,
    ) -> list[float]:
        """Let time pass.

        Args:
            seconds: How long
            gets: How many pictures per second detection has time for
            interval: Seconds between complete pictures
            is_late: Whether decoding is behind by a time

        Returns:
            For how many seconds each it was only the complete ones, and how long all
            of them in between, beginning with all of them
        """
        states = []
        taken_at = self.now
        step = 1 / FPS

        for i in range(round(seconds * FPS)):
            now = self.now + step
            is_sparse = self.handover.weigh(now, is_late(now), interval)
            states.append(is_sparse)

            if now - taken_at >= 1 / gets - 0.01:
                self.take()
                taken_at = now

            if not is_sparse or (interval and i % round(interval * FPS) == 0):
                self.put()
            else:
                self.now = now

        lengths = [0.0]
        last = False

        for state in states:
            if state != last:
                lengths.append(0.0)
                last = state

            lengths[-1] = round(lengths[-1] + step, 1)

        return lengths

    def test_not_if_detection_gets_no_more_than_the_complete_ones(self) -> None:
        full, sparse = self.run_for(8, gets=0.9)

        self.assertAlmostEqual(full, KEPT_UP_FOR, delta=0.5)
        self.assertTrue(self.notes.is_short)

    def test_it_is_if_detection_gets_more(self) -> None:
        self.assertEqual(self.run_for(30, gets=2), [30])
        self.assertTrue(self.notes.is_short)

    def test_it_is_if_there_is_time_for_all(self) -> None:
        self.assertEqual(self.run_for(30, gets=5), [30])
        self.assertFalse(self.notes.is_short)

    def test_depends_on_how_often_there_is_a_complete_one(self) -> None:
        for interval, is_worth_it in ((0.2, False), (2.0, True), (None, True)):
            with self.subTest(interval=interval):
                self.setUp()
                lengths = self.run_for(9, gets=1.4, interval=interval)
                self.assertEqual(len(lengths) == 1, is_worth_it)

    def test_tries_again_later_each_time(self) -> None:
        lengths = self.run_for(200, gets=0.9)

        sparse, full = lengths[1:-1:2], lengths[2:-1:2]

        # not before detection kept up with the complete ones for a moment
        for length, least in zip(sparse[:5], (5, 10, 20, 30, 30), strict=True):
            self.assertAlmostEqual(length, least + 1.5, delta=1.5)

        self.assertLess(max(full), KEPT_UP_FOR + 1)

    def test_starts_anew_after_a_good_time(self) -> None:
        self.run_for(60, gets=0.9)
        # until it's over, and then long enough
        self.run_for(MAX_SPARSE_FOR + RELAPSE_AFTER + 5, gets=5)
        self.assertFalse(self.notes.is_short)

        lengths = self.run_for(15, gets=0.9)

        self.assertAlmostEqual(lengths[1], SPARSE_FOR, delta=1)

    def test_too_late_to_decode_everything(self) -> None:
        late_until = START + 12

        lengths = self.run_for(25, gets=5, is_late=lambda now: now < late_until)

        self.assertEqual(len(lengths), 3)
        self.assertAlmostEqual(lengths[1], 12, delta=0.3)
        self.assertFalse(self.notes.is_short)

    def test_only_catches_up_if_complete_ones_are_rare(self) -> None:
        for interval in (10.0, None):
            with self.subTest(interval=interval):
                self.setUp()
                late_until = self.now + 1

                lengths = self.run_for(
                    10,
                    gets=0.05,
                    interval=interval,
                    is_late=lambda now, until=late_until: now < until,
                )

                self.assertEqual(len(lengths), 3)
                self.assertAlmostEqual(lengths[1], 1, delta=0.3)

    def test_clock_that_is_set_back(self) -> None:
        self.run_for(8, gets=0.9)
        self.assertTrue(self.handover.is_sparse)

        self.now -= 7200

        self.assertEqual(self.run_for(20, gets=5), [20])
        self.assertFalse(self.notes.is_short)


if __name__ == "__main__":
    unittest.main()
