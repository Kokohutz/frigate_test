"""Tests for finding out which picture of the server a device shows."""

import unittest
from collections.abc import Callable

import numpy as np

from frigate.browser_detection.clock import (
    HEIGHT,
    WIDTH,
    PictureClock,
    TinyCopies,
    center,
    shrink,
)

# when it all begins, on the clock of the server and in the video of the device
START = 1_700_000_000.0
MEDIA_START = 42.0

Scene = Callable[[float], np.ndarray]


class SceneTest(unittest.TestCase):
    """A camera whose picture the server and a device see."""

    def setUp(self) -> None:
        self.background = np.random.default_rng(1).uniform(40, 200, (HEIGHT, WIDTH))
        self.clock = PictureClock()
        self.seen = TinyCopies()
        self.now = 0.0

    def still(self, time: float) -> np.ndarray:
        return self.background

    def with_blob(self, column: float, row: float = 9.0) -> np.ndarray:
        """The scene with something dark in it."""
        rows, columns = np.mgrid[:HEIGHT, :WIDTH]
        near = np.exp(-(((columns - column) / 1.5) ** 2) - ((rows - row) / 3) ** 2)
        return self.background * (1 - near) + 20 * near

    def walker(self, time: float) -> np.ndarray:
        """Somebody who walks through, and slows down every now and then."""
        return self.with_blob(3 * time + 2 * np.sin(time) - 2)

    def watch(
        self,
        scene: Scene,
        seconds: float,
        delay: float = 1.5,
        interval: float = 0.2,
        shown: Scene | None = None,
        speed: float = 1.0,
        jump: float = 0.0,
    ) -> None:
        """Let some time pass, in which the device tells twice a second what it shows.

        Args:
            scene: What the camera sees at a time
            seconds: For how long
            delay: How far the device is behind
            interval: Seconds between two pictures of the server
            shown: What the device makes of the scene, if it's something else
            speed: How fast the clock of its video goes
            jump: What was added to the time in its video since it began
        """
        shown = shown or scene
        end = self.now + seconds
        next_picture = self.now

        while self.now < end:
            now = START + self.now

            if self.now >= next_picture:
                next_picture += interval
                self.seen.add(now, center(scene(self.now)))

            if round(self.now * 10) % 5 == 0 and self.now >= delay:
                showed = self.now - delay
                time = MEDIA_START + showed * speed + jump
                self.clock.note(time, center(shown(showed)), now)

            self.clock.compare(self.seen, now)
            self.now = round(self.now + 0.1, 1)

    def assert_knows(self, offset: float = START - MEDIA_START) -> None:
        self.assertIsNotNone(self.clock.offset)
        self.assertAlmostEqual(self.clock.offset - offset, 0, delta=0.12)


class TestPictureClock(SceneTest):
    def test_somebody_who_walks_by_tells_the_time(self) -> None:
        for delay in (0.0, 1.5, 6.0):
            with self.subTest(delay=delay):
                self.setUp()
                self.watch(self.walker, delay + 2.5, delay)
                self.assert_knows()

    def test_a_device_may_be_ahead(self) -> None:
        self.watch(self.walker, 5, delay=-0.6)
        self.assert_knows()

    def test_a_screen_may_be_brighter_and_the_picture_noisy(self) -> None:
        rng = np.random.default_rng(2)

        def on_screen(time: float) -> np.ndarray:
            picture = 255 * (self.walker(time) / 255) ** 0.7
            return picture + rng.normal(0, 2, picture.shape)

        self.watch(self.walker, 6, shown=on_screen)
        self.assert_knows()

    def test_nothing_is_known_while_nothing_moves(self) -> None:
        rng = np.random.default_rng(3)

        def noisy(time: float) -> np.ndarray:
            return self.background + rng.normal(0, 0.5, self.background.shape)

        self.watch(noisy, 20)
        self.assertIsNone(self.clock.offset)

    def test_what_happens_again_and_again_tells_nothing(self) -> None:
        def swinging(time: float) -> np.ndarray:
            return self.with_blob(16 + 4 * np.sin(2 * np.pi * time))

        self.watch(swinging, 20)
        self.assertIsNone(self.clock.offset)

    def test_another_camera_never_fits(self) -> None:
        other = np.random.default_rng(4).uniform(40, 200, (HEIGHT, WIDTH))

        def elsewhere(time: float) -> np.ndarray:
            blob = self.with_blob(30 - 4 * time, 4) - self.background
            return other + blob

        self.watch(self.walker, 10, shown=elsewhere)
        self.assertIsNone(self.clock.offset)

    def test_it_stays_known_when_everybody_has_left(self) -> None:
        self.watch(self.walker, 6)
        self.watch(self.still, 60)
        self.assert_knows()

    def test_a_video_whose_clock_is_a_little_fast(self) -> None:
        def busy(time: float) -> np.ndarray:
            return self.walker(time % 11)

        # as wrong as it gets, that's more than a minute a day
        speed = 1.001
        self.watch(busy, 600, speed=speed)
        self.assert_knows(START - MEDIA_START - 600 * (speed - 1))

    def test_a_video_whose_time_jumps(self) -> None:
        def busy(time: float) -> np.ndarray:
            return self.walker(time % 11)

        self.watch(busy, 30)
        self.assert_knows()
        self.watch(busy, 40, jump=3)
        self.assert_knows(START - MEDIA_START - 3)

    def test_the_server_may_have_only_few_pictures(self) -> None:
        def busy(time: float) -> np.ndarray:
            return self.walker(time % 11)

        self.watch(busy, 30, interval=2)
        self.assert_knows()


class TestTinyCopies(unittest.TestCase):
    def test_a_picture_becomes_a_tiny_copy(self) -> None:
        luma = np.zeros((360, 640), np.uint8)
        luma[:, 320:] = 200
        copy = shrink(luma).reshape(HEIGHT, WIDTH)
        self.assertEqual(-100, copy[0, 0])
        self.assertEqual(100, copy[-1, -1])

    def test_only_the_last_seconds_are_kept(self) -> None:
        copies = TinyCopies()

        for time in range(100):
            copies.add(time, np.full(4, time, np.float32))

        self.assertEqual(16, len(copies))
        times, last = copies.last(3)
        self.assertEqual([96, 97, 98, 99], times.tolist())
        self.assertEqual([96, 97, 98, 99], last[:, 0].tolist())

    def test_a_video_that_starts_anew(self) -> None:
        copies = TinyCopies()

        for time in (50.0, 50.5, 50.4, 51.0, 3.0, 3.5):
            copies.add(time, np.zeros(4, np.float32))

        self.assertEqual([3.0, 3.5], list(copies.times))


if __name__ == "__main__":
    unittest.main(verbosity=2)
