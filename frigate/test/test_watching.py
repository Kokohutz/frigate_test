"""Tests for telling who watches a camera, and what the server saves when it rests."""

import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from frigate.camera.resting import RestNotes
from frigate.config import FrigateConfig
from frigate.stats import watching
from frigate.stats.watching import describe_watching

NOW = 1_700_000_000.0


def make_config(**options: Any) -> FrigateConfig:
    """A config with a camera called yard, and settings for its CPU saver."""
    return FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "cameras": {
                "yard": {
                    "ffmpeg": {
                        "hwaccel_args": [],
                        "inputs": [{"path": "rtsp://a/b", "roles": ["detect"]}],
                    },
                    "detect": {
                        "width": 640,
                        "height": 360,
                        "cpu_saver": {"max_delay": 1.0, **options},
                    },
                }
            },
        }
    )


def snapshot(
    ago: float = 0.0,
    cost: float | None = 20.0,
    left_out: float | None = 0.0,
    awake_cost: float | None = 20.0,
    is_followed: bool = False,
) -> dict[str, Any]:
    """Statistics from some seconds ago, in which the camera has taken that much."""
    return {
        "service": {"last_updated": NOW - ago},
        "server_load": {"cores": 2},
        "cameras": {
            "yard": {
                "cost": None
                if cost is None
                else {"video": cost / 2, "look": cost / 4, "follow": cost / 4},
                "left_out_pct": left_out,
                "awake_cost": awake_cost,
                "stream": {"is_followed": is_followed},
            }
        },
    }


class WatchingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        self.notes.decodes = 1
        self.notes.interval = 1.0
        self.notes.seen_at = self.notes.busy_at = NOW - 60
        self.config = make_config()
        self.history: list[dict[str, Any]] = []
        self.enterContext(patch.object(RestNotes, "open", return_value=self.notes))
        self.enterContext(patch.object(watching.time, "time", lambda: NOW))

    def describe(self) -> dict[str, Any]:
        return describe_watching(self.config, self.history)["yard"]


class TestWho(WatchingTest):
    def who(self) -> tuple[str, int | None, float | None, str | None]:
        yard = self.describe()
        return tuple(yard[name] for name in ("state", "device", "interval", "reason"))

    def test_nothing_moves(self) -> None:
        self.notes.resting = 1

        self.assertEqual(self.who(), ("resting", None, 1, None))

    def test_a_device_follows_what_moves(self) -> None:
        self.notes.covered_by = 7

        for resting in (1, 0):
            # it wakes up for a moment now and then
            with self.subTest(resting=resting):
                self.notes.resting = resting
                self.assertEqual(self.who(), ("followed", 7, 2, None))

    def test_looks_are_at_complete_pictures(self) -> None:
        self.notes.resting = 1

        for interval, delay, expected in (
            (0.5, 1.0, 1.0),
            (0.4, 1.0, 0.8),
            (1.0, 1.9, 1.0),
            (1.01, 1.0, 1.0),
            (2.0, 5.0, 4.0),
            (0.0, 1.0, None),
        ):
            with self.subTest(interval=interval, delay=delay):
                self.config = make_config(max_delay=delay)
                self.notes.interval = interval
                self.assertEqual(self.who(), ("resting", None, expected, None))

    def test_a_camera_that_is_off(self) -> None:
        self.notes.resting = self.notes.covered_by = 1
        self.config.cameras["yard"].enabled = False

        self.assertEqual(self.who(), ("off", None, None, None))

    def test_why_the_server_looks_at_every_picture(self) -> None:
        def why() -> str | None:
            state, device, interval, reason = self.who()
            self.assertEqual((state, device, interval), ("awake", None, None))
            return reason

        # it's about to rest
        self.assertIsNone(why())

        for name in ("busy_at", "news_at", "moving_at"):
            setattr(self.notes, name, NOW - 4)
            self.assertEqual(why(), "movement")
            setattr(self.notes, name, NOW - 6)
            self.assertIsNone(why())

        self.notes.watched_at = NOW - 1
        self.notes.busy_at = NOW
        self.assertEqual(why(), "viewer")

        # as long as that is so, it doesn't matter what moves
        self.notes.interval = 4.0
        self.assertEqual(why(), "keyframes")

        self.config = make_config(rest=False)
        self.assertEqual(why(), "setting")

    def test_a_camera_that_is_just_starting(self) -> None:
        with patch.object(RestNotes, "open", return_value=None):
            self.assertEqual(self.who(), ("awake", None, None, None))


class TestCosts(WatchingTest):
    def costs(self, *history: dict[str, Any]) -> tuple[float | None, ...]:
        self.history = list(history)
        yard = self.describe()
        return tuple(yard[name] for name in ("cost", "awake_cost", "saves"))

    def test_what_a_rest_saves(self) -> None:
        self.assertEqual(
            self.costs(snapshot(cost=5.1, left_out=90.0, awake_cost=20)),
            (5.1, 20, 14.9),
        )

    def test_is_that_of_the_last_minute(self) -> None:
        self.assertEqual(
            self.costs(
                snapshot(60, cost=100, awake_cost=50),
                snapshot(45, cost=20, awake_cost=30),
                snapshot(30, cost=12, left_out=60),
                snapshot(cost=4, left_out=100, awake_cost=22),
            ),
            (12, 22, 10),
        )

    def test_nothing_is_saved_without_a_rest(self) -> None:
        # it just wasn't as much to do as usual
        self.assertEqual(self.costs(snapshot(cost=15, awake_cost=20)), (15, 20, 0))

    def test_a_rest_never_costs_anything(self) -> None:
        self.assertEqual(
            self.costs(snapshot(cost=25, left_out=50, awake_cost=20)), (25, 20, 0)
        )

    def test_goes_by_the_times_when_it_was_watched_like_now(self) -> None:
        history = [
            snapshot(45, cost=20),
            snapshot(30, cost=12, left_out=50, is_followed=True),
            snapshot(15, cost=5, left_out=90, is_followed=True),
            snapshot(cost=3, left_out=100, is_followed=True),
        ]
        self.notes.covered_by = 1
        # a part of the first one with the device was before it came
        self.assertEqual(self.costs(*history), (4, 20, 16))
        self.assertEqual(self.costs(*history[:2]), (None, None, None))

        self.notes.covered_by = 0
        self.assertEqual(self.costs(*history), (20, 20, 0))
        self.assertEqual(self.costs(*history[-2:]), (None, None, None))
        self.assertEqual(self.costs(*history[-2:], snapshot(cost=9)), (None,) * 3)

    def test_what_is_not_known_yet(self) -> None:
        self.assertEqual(self.costs(), (None, None, None))
        self.assertEqual(
            self.costs(snapshot(cost=5, left_out=100, awake_cost=None)), (5, None, None)
        )
        # the first statistics after a start have no costs
        self.assertEqual(
            self.costs(snapshot(cost=None, left_out=None, awake_cost=None)),
            (None, None, None),
        )
        # a camera that was just added
        self.assertEqual(self.costs({**snapshot(), "cameras": {}}), (None, None, None))


if __name__ == "__main__":
    unittest.main()
