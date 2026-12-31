"""Tests for decoding a camera's stream within Frigate, and for letting it rest.

Made-up videos are played to the capture with a clock that only moves on from one
picture to the next. Every picture shows its own number, so it's known which ones
got to detection, and with which time.
"""

import os
import queue
import subprocess as sp
import unittest
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from fractions import Fraction
from functools import partial
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.camera import resting
from frigate.camera.resting import (
    COVERED_INTERVAL,
    REST_AFTER,
    WATCHED_FOR,
    RestNotes,
)
from frigate.config.camera.ffmpeg import FfmpegConfig
from frigate.ffmpeg_presets import COMPRESSED_OUTPUT_ARGS
from frigate.video import stream
from frigate.video.stream import (
    ANSWER_TIME,
    CATCH_UP_TIME,
    MAX_LAG,
    MIN_LAG,
    Decoder,
    Packet,
    PacketReader,
    StreamCapture,
    can_decode,
)

if can_decode():
    import av
    from av.video.frame import PictureType

HEIGHT, WIDTH = 192, 256
# half the size
SHAPE = (HEIGHT // 2, WIDTH // 2)
FPS, DETECT_FPS = 15, 5
STEP = FPS // DETECT_FPS
START = 1_700_000_000.0

NUMBER_BITS = 16
# something bright with a pattern, which moves by this many pixels per picture
FIGURE = np.random.default_rng(1).integers(190, 255, (12, 16)).repeat(4, 0).repeat(4, 1)
FIGURE_STEP = 4


def draw(number: int, figure: range, numbered: bool) -> np.ndarray:
    """A gray picture with its number in blocks, and with a figure if it's there."""
    luma = np.full((HEIGHT, WIDTH), 90, np.uint8)

    for bit in range(NUMBER_BITS if numbered else 0):
        if number >> bit & 1:
            y, x = 32 * (bit // 8), 32 * (bit % 8)
            luma[y : y + 32, x : x + 32] = 200

    if number in figure:
        x = 32 + FIGURE_STEP * (number - figure.start)
        luma[128:176, x : x + 64] = FIGURE

    return np.vstack([luma, np.full((HEIGHT // 2, WIDTH), 128, np.uint8)])


def read_number(frame: np.ndarray) -> int:
    """The number in a picture that detection got."""
    luma = frame[: SHAPE[0] * SHAPE[1]].reshape(SHAPE)
    return sum(
        int(luma[16 * (bit // 8) + 8, 16 * (bit % 8) + 8] > 145) << bit
        for bit in range(NUMBER_BITS)
    )


def encode(
    seconds: float,
    keys: Iterable[float] = (),
    figure: range = range(0),
    numbered: bool = True,
    b_frames: int = 0,
) -> list[Any]:
    """Make a video.

    Args:
        seconds: Its length
        keys: When there are complete pictures, once a second by default
        figure: The numbers of the pictures that a figure is in
        numbered: Whether the pictures show their number, or are all the same
        b_frames: How many pictures in a row may need a later one

    Returns:
        The compressed pictures
    """
    complete = {round(key * FPS) for key in keys or range(int(seconds) + 1)}
    context = av.CodecContext.create("libx264", "w")
    context.width, context.height = WIDTH, HEIGHT
    context.pix_fmt = "yuv420p"
    context.time_base = Fraction(1, FPS)
    context.framerate = Fraction(FPS)
    context.gop_size = 10_000
    context.max_b_frames = b_frames
    context.options = {
        "preset": "veryfast",
        "crf": "20",
        "forced-idr": "1",
        "x264-params": f"scenecut=0:b-adapt=0:threads=1:bframes={b_frames}",
    }
    packets = []

    for number in range(round(seconds * FPS)):
        picture = av.VideoFrame.from_ndarray(
            draw(number, figure, numbered), format="yuv420p"
        )
        picture.pts = number
        picture.time_base = context.time_base
        picture.pict_type = PictureType.I if number in complete else PictureType.NONE
        packets += context.encode(picture)

    return packets + context.encode(None)


class Clock:
    """The time module, as the capture sees it."""

    def __init__(self) -> None:
        self._now = START
        # share of a CPU core that the capture takes, and the seconds that makes
        self.load = 1.0
        self.worked = 0.0

    @property
    def now(self) -> float:
        return self._now

    @now.setter
    def now(self, now: float) -> None:
        self.worked += self.load * (now - self._now)
        self._now = now

    def time(self) -> float:
        return self.now

    monotonic = time

    def process_time(self) -> float:
        return self.worked


class Player:
    """Stands in for the thread that gets the compressed pictures from ffmpeg."""

    def __init__(self, clock: Clock, codec: str = "h264") -> None:
        self.clock = clock
        self.codec = codec
        self.header = None
        self.is_unreadable = False
        self.packets: list[Packet] = []
        self.on_packet: Callable[[int], None] = lambda index: None
        self.index = 0

    def start(self) -> None:
        pass

    def get(self, timeout: float) -> Packet | None:
        if self.is_done:
            return None

        packet = self.packets[self.index]

        if packet.arrived > self.clock.now + timeout:
            self.clock.now += timeout
            return None

        self.clock.now = max(self.clock.now, packet.arrived)
        self.on_packet(self.index)
        self.index += 1
        return packet

    @property
    def is_done(self) -> bool:
        return self.index == len(self.packets)


class Count:
    """Counts events, without a clock."""

    def __init__(self) -> None:
        self.count = 0

    def start(self) -> None:
        pass

    def update(self) -> None:
        self.count += 1

    def eps(self) -> float:
        return float(FPS)


class Frames:
    """Stands in for the shared memory."""

    def __init__(self, count: int) -> None:
        self.buffers = {
            f"front_frame{i}": bytearray(SHAPE[0] * SHAPE[1] * 3 // 2)
            for i in range(count)
        }
        self.times = np.zeros(count)

    def write(self, name: str) -> bytearray:
        return self.buffers[name]

    def frame_times(self, name: str) -> np.ndarray:
        return self.times


class Detection:
    """Stands in for the frame queue, and for the process at the other end of it."""

    def __init__(self, notes: RestNotes, frames: Frames) -> None:
        self.notes = notes
        self.frames = frames
        self.is_news: Callable[[int, np.ndarray], bool] = lambda number, frame: False
        # whether something moves that a device follows, so that it's no news
        self.is_followed: Callable[[int], bool] = lambda number: False
        self.is_answering = True
        # time and number of what it was asked about, and of what went through it
        self.asked: list[tuple[float, int]] = []
        self.seen: list[tuple[float, int]] = []

    def catch_up(self) -> None:
        """This one is always done at once."""

    def put(
        self, item: tuple[str, float], block: bool = True, timeout: float = 0.0
    ) -> None:
        name, frame_time = item
        index = int(name.removeprefix("front_frame"))
        assert self.frames.times[index] == frame_time
        frame = np.frombuffer(self.frames.buffers[name], np.uint8).copy()
        number = read_number(frame)
        notes = self.notes

        if frame_time == notes.looked_at:
            self.asked.append((frame_time, number))

            if not self.is_answering:
                return

            if self.is_news(number, frame):
                notes.busy_at = notes.news_at = frame_time
                return
        elif self.is_news(number, frame):
            notes.busy_at = frame_time

        if self.is_followed(number):
            notes.moving_at = frame_time

        self.seen.append((frame_time, number))
        notes.seen_at = frame_time

    @property
    def numbers(self) -> list[int]:
        return [number for _, number in self.seen]


class SlowDetection(Detection):
    """One that takes its time for each picture, so that others have to wait."""

    def __init__(self, notes: RestNotes, frames: Frames, clock: Clock) -> None:
        super().__init__(notes, frames)
        self.clock = clock
        self.seconds = 0.0
        self.waiting: deque[tuple[tuple[str, float], float]] = deque()
        self.free_at = 0.0
        # when it began with each picture, and how old that was by then
        self.began: list[float] = []
        self.delays: list[float] = []

    def catch_up(self) -> None:
        """Do what it would have done by now."""
        while self.waiting:
            item, since = self.waiting[0]
            begins = max(self.free_at, since)

            if begins > self.clock.now:
                return

            self.waiting.popleft()
            self.began.append(begins)
            self.delays.append(begins - item[1])
            self.free_at = begins + self.seconds
            super().put(item)

    def put(
        self, item: tuple[str, float], block: bool = True, timeout: float = 0.0
    ) -> None:
        self.catch_up()

        if len(self.waiting) == 2:
            until = self.clock.now + (timeout if block else 0.0)
            self.clock.now = min(until, max(self.free_at, self.waiting[0][1]))
            self.catch_up()

        if len(self.waiting) == 2:
            raise queue.Full

        self.waiting.append((item, self.clock.now))
        self.catch_up()

    def get_nowait(self) -> tuple[str, float]:
        self.catch_up()

        if not self.waiting:
            raise queue.Empty

        return self.waiting.popleft()[0]


class CaptureTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.enterContext(patch.object(stream, "time", self.clock))
        self.saver = SimpleNamespace(enabled=True, rest=True, max_delay=1.0)
        self.config = SimpleNamespace(
            name="front",
            enabled=True,
            frame_shape=SHAPE,
            detect=SimpleNamespace(fps=DETECT_FPS, cpu_saver=self.saver),
            ffmpeg=SimpleNamespace(retry_interval=10),
        )
        self.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        self.frames = Frames(8)
        self.detection = Detection(self.notes, self.frames)
        self.player = Player(self.clock)
        self.on_clock_jump = MagicMock()
        self.has_chip = False
        # whether the camera was resting by the time that a picture came in, and what
        # else happens then
        self.rested: dict[int, bool] = {}
        self.events: dict[int, Callable[[], None]] = {}

    def play(
        self,
        packets: list[Any],
        slots: Sequence[int] | None = None,
        clock: Callable[[int], float] = lambda slot: 0.0,
        expect_end: bool = True,
    ) -> StreamCapture:
        """Play a video to the capture until it ends.

        Args:
            packets: The compressed pictures
            slots: When they come in, in pictures since the start, if not one by one
            clock: How far the camera's clock is off by then
            expect_end: Whether the capture goes on until the end
        """
        slots = slots or range(len(packets))
        self.player.packets = [
            Packet(
                packet,
                START + slot / FPS,
                float(packet.pts * packet.time_base) + clock(slot),
                packet.is_keyframe,
            )
            for slot, packet in zip(slots, packets)
        ]

        def on_packet(index: int) -> None:
            self.detection.catch_up()
            self.rested[slots[index]] = bool(self.notes.resting)
            self.events.get(slots[index], lambda: None)()

        self.player.on_packet = on_packet
        capture = StreamCapture(
            SimpleNamespace(stdout=None),
            self.config,
            len(self.frames.buffers),
            0,
            self.frames,
            self.detection,
            *(SimpleNamespace(value=0.0) for _ in range(3)),
            MagicMock(is_set=lambda: False),
            self.notes,
            self.on_clock_jump,
            self.has_chip,
        )
        capture.reader = self.player

        with self.assertLogs("frigate.video.stream") as logs:
            capture.run()

        self.assertEqual("ffmpeg process is not running" in logs.output[-1], expect_end)
        self.assertEqual(self.notes.resting, 0)
        return capture

    def rests(self, start: float, end: float | None = None) -> bool | None:
        """Whether the camera rests in this time, None if it's not the same all along."""
        first, last = (round((start if t is None else t) * FPS) for t in (start, end))
        states = {state for slot, state in self.rested.items() if first <= slot <= last}
        return states.pop() if len(states) == 1 else None

    def assert_complete(self, first: int, last: int) -> None:
        """Detection got all pictures that it should from this stretch, in order."""
        times, numbers = zip(*self.detection.seen)
        self.assertTrue((np.diff(times) > 0).all())
        stretch = [n for n in numbers if first <= n <= last]
        self.assertLess(stretch[0] - first, STEP)
        self.assertLess(last - stretch[-1], STEP)
        steps = np.diff(stretch)
        # when it starts anew, the first step may be shorter
        self.assertTrue(((steps == STEP) | (steps == STEP - 1)).all(), stretch)
        self.assertLessEqual((steps != STEP).sum(), 1, stretch)

    def assert_right_times(self) -> None:
        """Every picture has the time at which it came in."""
        for time, number in self.detection.seen + self.detection.asked:
            self.assertAlmostEqual(time, START + number / FPS, delta=0.0015)


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestStreamCapture(CaptureTest):
    def test_detection_gets_pictures_at_its_frame_rate(self) -> None:
        self.saver.rest = False

        self.play(encode(10))

        self.assert_complete(0, 10 * FPS - 1)
        self.assert_right_times()
        self.assertIs(self.rests(0, 10), False)
        self.assertEqual(self.detection.asked, [])

    def test_pictures_that_need_a_later_one(self) -> None:
        self.saver.rest = False

        self.play(encode(6, b_frames=2))

        # the last ones would only come with the next
        self.assert_complete(0, 6 * FPS - 4)

    def test_only_looks_at_complete_pictures_while_nothing_moves(self) -> None:
        self.play(encode(30))

        self.assertIs(self.rests(0, REST_AFTER), False)
        self.assertIs(self.rests(6, 30), True)
        asked = [number for _, number in self.detection.asked]
        self.assertEqual(asked, list(range(asked[0], 30 * FPS, FPS)))
        # until then it got all that it should, and nothing else since
        self.assert_complete(0, asked[0] - 1)
        self.assertEqual([n for n in self.detection.numbers if n >= asked[0]], asked)
        self.assert_right_times()

    def test_goes_through_everything_that_led_to_something_new(self) -> None:
        # shortly after the look at 15 s
        appears = 15 * FPS + 4
        self.detection.is_news = lambda number, frame: number >= appears

        self.play(encode(22))

        self.assertIs(self.rests(15, 16), True)
        self.assertIs(self.rests(16.2, 22), False)
        self.assertEqual(self.detection.asked[-1][1], 16 * FPS)
        self.assert_complete(15 * FPS, 22 * FPS - 1)
        self.assert_right_times()

    def test_rests_again_afterwards(self) -> None:
        first, last = 13 * FPS + 5, 15 * FPS + 5
        self.detection.is_news = lambda number, frame: first <= number <= last

        self.play(encode(30))

        self.assertIs(self.rests(14.2, 15 + REST_AFTER), False)
        self.assertIs(self.rests(21, 30), True)
        self.assert_complete(13 * FPS, 19 * FPS)
        self.assert_right_times()
        # it's known of how much of the video detection only got a few pictures
        seen = {number for _, number in self.detection.seen}
        asked = {number for _, number in self.detection.asked}
        self.assertAlmostEqual(
            self.notes.left_out, 30 - len(seen - asked) / DETECT_FPS, delta=1
        )

    def appear_briefly(self) -> int:
        """In how many pictures detection sees something that is gone again soon."""
        # it's gone before the next complete picture
        figure = range(20 * FPS + 3, 20 * FPS + 11)
        found = []

        def is_news(number: int, frame: np.ndarray) -> bool:
            is_there = bool(frame.reshape(-1, SHAPE[1])[76, 32:48].mean() > 180)
            found.append(is_there)
            return is_there

        self.detection.is_news = is_news
        self.play(encode(24, figure=figure, numbered=False))
        self.assertIs(self.rests(8, 20), True)
        return sum(found)

    def test_size_of_the_stream_gives_away_what_is_gone_soon(self) -> None:
        self.assertGreaterEqual(self.appear_briefly(), 2)
        self.assertIs(self.rests(21, 24), False)

    def test_that_is_missed_without_the_alarm(self) -> None:
        with patch.object(resting, "MIN_ALARM_MEMORY", 1000):
            self.assertEqual(self.appear_briefly(), 0)

    def test_wakes_up_when_a_complete_picture_is_late(self) -> None:
        self.play(encode(22, keys=[*range(16), 20]))

        self.assertIs(self.rests(15, 16), True)
        self.assertIs(self.rests(16.5, 22), False)
        self.assert_complete(15 * FPS, 22 * FPS - 1)
        self.assert_right_times()

    def test_wakes_up_when_nothing_comes_at_all(self) -> None:
        packets = encode(24)
        slots = [i for i in range(24 * FPS) if not 15 * FPS + 5 <= i < 18 * FPS]

        self.play([packets[slot] for slot in slots], slots)

        self.assertIs(self.rests(15), True)
        self.assertIs(self.rests(18, 20), False)
        # what came in before that isn't lost
        self.assert_complete(15 * FPS, 15 * FPS + 4)
        self.assert_complete(18 * FPS, 20 * FPS)

    def test_stays_awake_while_somebody_watches(self) -> None:
        def watch() -> None:
            self.notes.watched_at = self.clock.now

        for second in (15.3, 16.3, 17.3):
            self.events[round(second * FPS)] = watch

        self.play(encode(28))

        self.assertIs(self.rests(14, 15.3), True)
        self.assertIs(self.rests(15.5, 17.3 + WATCHED_FOR), False)
        self.assertIs(self.rests(27, 28), True)
        self.assert_complete(15 * FPS, 20 * FPS)
        self.assert_right_times()

    def test_only_rests_if_complete_pictures_come_often_enough(self) -> None:
        packets = encode(24, keys=range(0, 24, 2))

        for max_delay, rests in ((1.0, False), (2.0, True)):
            with self.subTest(max_delay=max_delay):
                self.setUp()
                self.saver.max_delay = max_delay

                self.play(packets)

                self.assertIs(self.rests(14.2, 24), rests)

    def test_can_be_switched_off(self) -> None:
        self.events[15 * FPS + 5] = partial(setattr, self.saver, "rest", False)

        self.play(encode(20))

        self.assertIs(self.rests(14, 15.3), True)
        self.assertIs(self.rests(15.5, 20), False)
        self.assert_complete(15 * FPS, 20 * FPS - 1)

    def test_detection_that_does_not_answer(self) -> None:
        self.events[15 * FPS - 5] = partial(
            setattr, self.detection, "is_answering", False
        )

        self.play(encode(24.5))

        until = 15 + ANSWER_TIME
        self.assertIs(self.rests(14, until), True)
        self.assertIs(self.rests(until + 0.2, until + REST_AFTER), False)
        self.assertEqual(self.detection.asked[-1][1], 15 * FPS)
        # it's too busy to go through what came in by then, so on with the latest
        self.assert_complete(round(until * FPS), 24 * FPS)
        self.assert_right_times()

    def damaged(self, packet: Any) -> Any:
        other = av.Packet(bytes(200))
        other.pts, other.dts = packet.pts, packet.dts
        other.time_base = packet.time_base
        other.is_keyframe = packet.is_keyframe
        return other

    def test_goes_on_after_damaged_pictures(self) -> None:
        packets = encode(24)

        # one while the camera is awake, and one that it looks at while it rests
        for index in (2 * FPS + 4, 15 * FPS):
            packets[index] = self.damaged(packets[index])

        self.play(packets)

        self.assert_complete(3 * FPS, 4 * FPS)
        self.assertIs(self.rests(14, 15), True)
        self.assertIs(self.rests(15.2, 15 + REST_AFTER), False)
        self.assert_complete(16 * FPS, 19 * FPS)
        self.assertIs(self.rests(21, 24), True)

    def test_leaves_a_stream_that_it_cannot_decode_to_ffmpeg(self) -> None:
        self.player.codec = "prores"
        self.assertTrue(self.play(encode(1), expect_end=False).gave_up)

        self.setUp()
        packets = [self.damaged(packet) for packet in encode(30)]
        self.assertTrue(self.play(packets, expect_end=False).gave_up)
        self.assertLess(self.player.index, 22 * FPS)

    def test_clock_that_is_set_anew(self) -> None:
        packets = encode(10)

        for jump in (7200.0, -7200.0):
            with self.subTest(jump=jump):
                self.setUp()
                self.saver.rest = False

                self.play(packets, clock=lambda slot, by=jump: by * (slot >= 77))

                self.on_clock_jump.assert_called_once()
                self.assertAlmostEqual(self.on_clock_jump.call_args.args[0], jump, 3)
                self.assertAlmostEqual(
                    len(self.detection.seen), 10 * DETECT_FPS, delta=1
                )
                self.assert_right_times()

    def test_tells_how_much_it_rests(self) -> None:
        self.play(encode(60))

        self.assertEqual(self.notes.interval, 1)
        self.assertGreater(self.notes.rested, 0.85)
        # with this clock the CPU is busy all the time
        self.assertAlmostEqual(self.notes.awake_cost, 100)
        self.assertAlmostEqual(self.notes.resting_cost, 100)

    def test_leaves_to_a_graphics_chip_what_is_too_much(self) -> None:
        packets = encode(20)

        for load, seconds in ((1.0, 3), (0.5, 6), (0.2, None)):
            with self.subTest(load=load):
                self.setUp()
                self.has_chip = True
                self.saver.rest = False
                self.clock.load = load

                capture = self.play(packets, expect_end=seconds is None)

                self.assertIs(capture.is_too_much, seconds is not None)
                self.assertIs(capture.gave_up, seconds is not None)

                if seconds is not None:
                    passed = self.clock.now - START
                    self.assertAlmostEqual(passed, seconds, delta=0.5)

    def test_goes_on_if_there_is_no_graphics_chip(self) -> None:
        capture = self.play(encode(20))

        self.assertFalse(capture.gave_up)

    def test_a_graphics_chip_only_gets_what_is_too_much_on_average(self) -> None:
        packets = encode(40)

        for rests in (True, False):
            with (
                self.subTest(rests=rests),
                patch.object(resting, "COST_TIME", 30.0),
            ):
                self.setUp()
                self.has_chip = True
                self.saver.rest = rests
                # fewer pictures take less time
                self.detection.catch_up = lambda: setattr(
                    self.clock, "load", 0.01 if self.notes.resting else 0.2
                )

                capture = self.play(packets, expect_end=rests)

                self.assertIs(capture.is_too_much, not rests)


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestCovered(CaptureTest):
    """A device shows the camera live, and follows somebody who walks there."""

    # seconds until the server hears of what the device has seen
    LAG = 0.4

    def setUp(self) -> None:
        super().setUp()
        self.notes.covered_by = 1
        # until when somebody walks there, and until when the device follows them
        self.walks_until = self.follows_until = 1000.0
        self.detection.is_followed = lambda number: number / FPS <= self.walks_until
        self.detection.catch_up = self.hear

    def hear(self) -> None:
        """What the detection process does about the messages of the device."""
        seen_until = min(self.clock.now - START - self.LAG, self.walks_until)

        if self.notes.is_covered and seen_until <= self.follows_until:
            self.notes.followed_at = START + seen_until

    def leave(self) -> None:
        """The device is gone, which matters if somebody still walks there."""
        self.notes.covered_by = self.notes.followed_at = 0
        self.detection.is_news = lambda number, _: number / FPS <= self.walks_until

        if self.clock.now - START <= self.walks_until:
            self.notes.busy_at = self.clock.now

    def asked(self) -> list[int]:
        return [number for _, number in self.detection.asked]

    def test_rests_although_somebody_walks_there(self) -> None:
        for step in (1, 2):
            with self.subTest(step=step):
                self.setUp()

                self.play(encode(30, keys=range(0, 30, step)))

                self.assertIs(self.rests(6 * step, 30), True)
                # one picture every two seconds is enough either way
                asked = self.asked()
                self.assertEqual(
                    asked,
                    list(range(asked[0], 30 * FPS, round(COVERED_INTERVAL * FPS))),
                )
                self.assert_right_times()

    def test_complete_pictures_may_come_as_seldom_as_that(self) -> None:
        packets = encode(40, keys=range(0, 40, 4))

        self.play(packets)

        self.assertIs(self.rests(24, 40), True)
        self.assertEqual(np.unique(np.diff(self.asked())).tolist(), [4 * FPS])

        # which would be too seldom otherwise, even if nothing moves
        self.setUp()
        self.walks_until = 10.0
        self.events[30 * FPS + 5] = self.leave

        self.play(packets)

        self.assertIs(self.rests(24, 30), True)
        self.assertIs(self.rests(30.6, 40), False)
        self.assert_complete(28 * FPS, 40 * FPS - 1)

    def test_goes_through_everything_when_the_device_leaves(self) -> None:
        self.events[20 * FPS + 8] = self.leave

        self.play(encode(26))

        looked_at = max(n for n in self.asked() if n <= 20 * FPS + 8)
        self.assertIs(self.rests(10, 20.5), True)
        self.assertIs(self.rests(20.8, 24), False)
        self.assert_complete(looked_at, 26 * FPS - 1)
        self.assert_right_times()

    def test_rests_soon_after_somebody_new_has_come(self) -> None:
        """The device goes on with them from then on."""
        self.play(encode(18))
        looked_at = self.asked()[-1] / FPS
        self.setUp()
        # shortly after the server has looked, and told a little later
        self.events[round((looked_at + 0.6) * FPS)] = lambda: setattr(
            self.notes, "busy_at", self.clock.now - self.LAG
        )

        self.play(encode(24))

        self.assertIs(self.rests(8, looked_at + 0.6), True)
        self.assertIs(self.rests(looked_at + 0.8, looked_at + 1), False)
        self.assertIs(self.rests(looked_at + 1.1, 24), True)
        # with the next complete picture it rests again
        first = round(looked_at * FPS)
        self.assert_complete(first, first + FPS - 1)

    def appear_briefly(self, is_followed: bool) -> bool:
        """Whether something wakes the camera that is gone before the next look."""
        self.setUp()
        figure = range(20 * FPS + 3, 20 * FPS + 11)
        self.walks_until = 21.0 if is_followed else 0.0
        self.follows_until = self.walks_until
        alarmed: list[float] = []
        hear = self.hear

        def note_alarm() -> None:
            hear()

            if self.notes.is_alarmed:
                alarmed.append(self.clock.now - START)

        self.detection.catch_up = note_alarm

        self.play(encode(26, figure=figure, numbered=False))

        self.assertIs(self.rests(12, 20), True)
        self.assertIs(bool(alarmed), not is_followed)
        return not self.rests(20, 23)

    def test_only_what_the_device_does_not_follow_raises_the_alarm(self) -> None:
        self.assertIs(self.appear_briefly(is_followed=False), True)
        self.assertIs(self.appear_briefly(is_followed=True), False)

    def test_other_reasons_to_be_awake_count_as_always(self) -> None:
        def watch() -> None:
            self.notes.watched_at = self.clock.now

        self.events[15 * FPS + 5] = watch
        self.events[24 * FPS + 5] = partial(setattr, self.saver, "rest", False)

        self.play(encode(28))

        self.assertIs(self.rests(8, 15.3), True)
        self.assertIs(self.rests(15.5, 15.3 + WATCHED_FOR), False)
        self.assertIs(self.rests(22, 24), True)
        self.assertIs(self.rests(24.6, 28), False)


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestTooLittleTime(CaptureTest):
    """On a server with less time than detection or decoding takes."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(patch.object(stream, "EventsPerSecond", Count))
        self.saver.rest = False
        self.detection = SlowDetection(self.notes, self.frames, self.clock)

    def numbers(self, start: float, end: float) -> list[int]:
        """The pictures from this time that detection got."""
        return [n for n in self.detection.numbers if start * FPS <= n < end * FPS]

    def assert_all_counted(self, capture: StreamCapture) -> None:
        """Every picture that detection should have got, it got or it's left out."""
        total = len(self.detection.seen) + capture.skipped.count
        self.assertAlmostEqual(total, capture.rate.count, delta=4)

    def test_detection_gets_the_latest_picture(self) -> None:
        self.detection.seconds = 0.45

        capture = self.play(encode(20))

        self.assertTrue(self.notes.is_short)
        self.assertFalse(capture.handover.is_sparse)
        self.assert_right_times()
        # but at first two of them wait
        after = CATCH_UP_TIME * DETECT_FPS
        self.assertLessEqual(
            max(self.detection.delays[round(after) :]), 1 / DETECT_FPS + 0.001
        )
        # and it never has to wait for one
        waits = np.diff(self.detection.began) - self.detection.seconds
        self.assertLess(waits[round(after) :].max(), 0.001)

    def test_those_left_out_are_counted(self) -> None:
        self.detection.seconds = 0.5

        capture = self.play(encode(20))

        self.assertAlmostEqual(len(self.detection.seen), 20 * 2, delta=2)
        self.assert_all_counted(capture)

    def test_only_complete_pictures_if_there_is_no_time_for_more(self) -> None:
        self.detection.seconds = 1.05
        self.events[30 * FPS] = partial(setattr, self.detection, "seconds", 0.05)

        capture = self.play(encode(75))

        self.assertEqual({n % FPS for n in self.numbers(6, 9)}, {0})
        self.assert_right_times()
        # as soon as there's time again, it gets all of them
        self.assertFalse(self.notes.is_short)
        self.assert_complete(65 * FPS, 75 * FPS - 1)
        self.assert_all_counted(capture)

    def test_complete_pictures_that_need_no_other_order(self) -> None:
        self.detection.seconds = 1.05

        self.play(encode(9, b_frames=2))

        self.assertEqual({n % FPS for n in self.numbers(6, 9)}, {0})

    def slow_decoder(self, seconds: float) -> None:
        """Let every picture take this long to decode."""
        decode = Decoder.decode

        def slow(decoder: Decoder, packet: Packet) -> list[Any]:
            self.clock.now += seconds
            return decode(decoder, packet)

        self.enterContext(patch.object(Decoder, "decode", slow))

    def test_decoding_takes_too_long(self) -> None:
        self.slow_decoder(1.5 / FPS)

        capture = self.play(encode(40))

        self.assertTrue(self.notes.is_short)
        self.assert_right_times()
        delays = np.array(self.detection.delays)
        self.assertLess(delays.max(), MAX_LAG)
        self.assert_all_counted(capture)
        # mostly it's only the complete ones, and those are on time
        seconds = np.array(self.detection.numbers) // FPS
        has_one = np.bincount(seconds) == 1
        self.assertGreater(has_one[15:].mean(), 0.7)
        self.assertLess(np.median(delays[has_one[seconds]]), MIN_LAG)

    def test_goes_on_with_the_next_complete_picture_if_they_are_rare(self) -> None:
        self.slow_decoder(1.5 / FPS)

        self.play(encode(40, keys=range(0, 40, 10)))

        self.assertLess(max(self.detection.delays), MAX_LAG)

        # what comes after that isn't left out
        for start in (10, 20, 30):
            self.assert_complete(start * FPS, (start + 3) * FPS)

    def test_a_short_delay_costs_no_picture(self) -> None:
        def stall() -> None:
            self.clock.now += MAX_LAG - 0.5

        self.events[10 * FPS + 4] = stall

        self.play(encode(20))

        self.assert_complete(0, 20 * FPS - 1)

    def wake_up(self) -> StreamCapture:
        """Something comes into the picture while the camera rests."""
        self.saver.rest = True
        self.detection.is_news = lambda number, frame: number >= 16 * FPS
        capture = self.play(encode(25))
        self.assertIs(self.rests(15, 16), True)
        self.assertIs(self.rests(17, 25), False)
        return capture

    def test_catches_up_after_a_rest(self) -> None:
        self.detection.seconds = 0.12

        capture = self.wake_up()

        # it also gets those that came in while it went through the older ones
        self.assert_complete(15 * FPS, 25 * FPS - 1)
        self.assert_right_times()
        self.assertEqual(capture.skipped.count, 0)
        self.assertFalse(self.notes.is_short)

    def test_does_not_try_that_for_long(self) -> None:
        self.detection.seconds = 0.19

        capture = self.wake_up()

        self.assertGreater(capture.skipped.count, 0)
        self.assertFalse(capture.handover.is_sparse)
        self.assertLess(max(self.detection.delays), CATCH_UP_TIME + 0.001)
        self.assertLess(max(self.detection.delays[-20:]), 2 / DETECT_FPS)

    def test_can_rest_anyway(self) -> None:
        self.saver.rest = True
        self.detection.seconds = 1.05

        self.play(encode(30))

        self.assertIs(self.rests(12, 30), True)


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestDecoder(unittest.TestCase):
    def write(self, picture: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        height, width = SHAPE
        target = np.zeros(height * width * 3 // 2, np.uint8)
        Decoder("h264", None, SHAPE).write(picture, target)
        luma = target[: height * width].reshape(height, width)
        chroma = target[height * width :].reshape(2, height // 2, width // 2)
        return luma, chroma[0], chroma[1]

    def test_layout_is_what_detection_expects(self) -> None:
        luma = np.full((HEIGHT, WIDTH), 50, np.uint8)
        luma[:, WIDTH // 2 :] = 180
        chroma = np.vstack(
            [np.full((HEIGHT // 4, WIDTH), v, np.uint8) for v in (90, 160)]
        )
        picture = av.VideoFrame.from_ndarray(
            np.vstack([luma, chroma]), format="yuv420p"
        )

        y, u, v = self.write(picture)

        self.assertTrue((np.abs(y[:, :60].astype(int) - 50) <= 1).all())
        self.assertTrue((np.abs(y[:, 68:].astype(int) - 180) <= 1).all())
        self.assertTrue((np.abs(u.astype(int) - 90) <= 1).all())
        self.assertTrue((np.abs(v.astype(int) - 160) <= 1).all())

    def test_brightness_does_not_depend_on_the_format(self) -> None:
        for name, value, expected in (
            ("yuv420p", 188, 188),
            # it uses all values from 0 to 255
            ("yuvj420p", 200, 188),
            ("yuvj420p", 0, 16),
        ):
            with self.subTest(format=name, value=value):
                array = np.full((HEIGHT * 3 // 2, WIDTH), 128, np.uint8)
                array[:HEIGHT] = value

                y, _, _ = self.write(av.VideoFrame.from_ndarray(array, format=name))

                self.assertAlmostEqual(float(y.mean()), expected, delta=1)


@unittest.skipUnless(
    can_decode() and os.path.exists(FfmpegConfig().ffmpeg_path),
    "needs PyAV and the bundled ffmpeg",
)
class TestPacketReader(unittest.TestCase):
    """What ffmpeg passes on, with the arguments that cameras use for that."""

    def read(self, packets: list[Any], jump: float = 0.0) -> list[Packet]:
        """Send a video through ffmpeg that has no time stamps of its own.

        Args:
            packets: The compressed pictures
            jump: By how many seconds the clock jumps after two seconds
        """
        args = COMPRESSED_OUTPUT_ARGS.copy()

        if jump:
            index = args.index("-bsf:v") + 1
            jumps = f"setts=pts='DTS+gte(N,{2 * FPS})*({jump})/TB'"
            args[index] = f"{jumps},{args[index]}"

        process = sp.Popen(
            [FfmpegConfig().ffmpeg_path, "-loglevel", "error", "-r", str(FPS)]
            + ["-f", "h264", "-i", "pipe:0", *args, "pipe:1"],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            bufsize=0,
        )
        self.addCleanup(process.wait)
        reader = PacketReader(process, "front")
        reader.start()
        process.stdin.write(b"".join(bytes(packet) for packet in packets))
        process.stdin.close()
        reader.join(30)

        self.assertTrue(reader.ended)
        self.assertFalse(reader.is_unreadable)
        self.assertEqual(reader.codec, "h264")
        return list(reader.packets)

    def test_everything_arrives(self) -> None:
        for b_frames in (0, 2):
            with self.subTest(b_frames=b_frames):
                packets = encode(4, b_frames=b_frames)

                got = self.read(packets)

                self.assertEqual(len(got), len(packets))
                self.assertEqual(
                    [i for i, packet in enumerate(got) if packet.complete],
                    [i for i, packet in enumerate(packets) if packet.is_keyframe],
                )
                decoder = Decoder("h264", None, SHAPE)
                pictures = [p for packet in got for p in decoder.decode(packet)]
                self.assertGreater(len(pictures), len(packets) - 4)

    def test_clock_jumps_are_passed_on(self) -> None:
        for jump in (7200, -7200):
            with self.subTest(jump=jump):
                got = self.read(encode(4), jump)

                self.assertEqual(len(got), 4 * FPS)
                steps = np.diff([packet.time for packet in got])
                at = 2 * FPS - 1
                self.assertAlmostEqual(steps[at], jump + 1 / FPS, delta=0.01)
                np.testing.assert_allclose(np.delete(steps, at), 1 / FPS, atol=0.01)


if __name__ == "__main__":
    unittest.main()
