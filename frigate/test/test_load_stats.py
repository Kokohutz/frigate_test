"""Tests for adding costs and facts about streams to the statistics."""

import os
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from frigate.camera.resting import RestNotes
from frigate.config import FrigateConfig
from frigate.stats import load
from frigate.stats.costs import Costs
from frigate.stats.load import COST_MEMORY, AwakeCost, LoadStats

CAMERA: dict[str, Any] = {
    "camera_fps": 5.0,
    "detection_fps": 0.0,
    "device_detection_fps": 0.0,
    "detection_work": None,
    "pid": None,
    "capture_pid": None,
}


def stats(cameras: dict[str, dict[str, Any]], **options: Any) -> dict[str, Any]:
    return {
        "cameras": {name: {**CAMERA, **camera} for name, camera in cameras.items()},
        "detectors": options.get("detectors", {"cpu": {"pid": 30}}),
        "processes": options.get("processes", {}),
    }


def config(*cameras: str, **options: Any) -> FrigateConfig:
    return FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "cameras": {
                name: {
                    "ffmpeg": {
                        "hwaccel_args": [],
                        "inputs": [{"path": "rtsp://a/b", "roles": ["detect"]}],
                    },
                    "detect": {"width": 640, "height": 360},
                }
                for name in cameras
            },
            **options,
        }
    )


class TestCosts(unittest.TestCase):
    def add(self, snapshot: dict[str, Any], **parts: float) -> None:
        """Add costs to a snapshot, whose parts have __ instead of a colon."""
        costs = Costs(
            cores=2,
            limit=2,
            held_back=0.0,
            total=60.04,
            frigate=sum(parts.values()),
            parts={name.replace("__", ":"): cost for name, cost in parts.items()},
        )
        load_stats = LoadStats()
        load_stats.meter = MagicMock()
        load_stats.meter.measure.return_value = costs

        with patch.object(load.RestNotes, "open", return_value=None):
            load_stats.update_stats(snapshot, config(*snapshot["cameras"]))

        self.owners = load_stats.meter.measure.call_args[0][0]

    def test_everything_has_an_owner(self) -> None:
        self.add(
            stats(
                {"yard": {"pid": 11, "capture_pid": 12}, "gate": {}},
                detectors={"cpu": {"pid": 30}, "cpu#2": {"pid": None}},
                processes={"recording": {"pid": 40}, "go2rtc": {"pid": 0}},
            )
        )

        self.assertEqual(
            self.owners,
            {
                os.getpid(): "main",
                11: "follow:yard",
                12: "video:yard",
                30: "detector:cpu",
                40: "recording",
            },
        )

    def test_cameras_share_the_detector_by_what_it_does_for_them(self) -> None:
        snapshot = stats(
            {
                # small looks, most of which are left to a phone
                "yard": {
                    "detection_fps": 2.0,
                    "device_detection_fps": 6.0,
                    "detection_work": 4.0,
                },
                # looks at full size
                "gate": {"detection_fps": 3.0},
                "shed": {"detection_work": 0.0},
            }
        )
        self.add(snapshot, detector__cpu=20.0, video__yard=3.0, follow__yard=1.5)

        self.assertEqual(
            {name: camera["cost"] for name, camera in snapshot["cameras"].items()},
            {
                "yard": {"video": 3.0, "look": 5.0, "follow": 1.5},
                "gate": {"video": 0.0, "look": 15.0, "follow": 0.0},
                "shed": {"video": 0.0, "look": 0.0, "follow": 0.0},
            },
        )
        self.assertEqual(
            snapshot["server_load"],
            {
                "cores": 2,
                "limit": 2,
                "held_back": 0.0,
                "total": 60.0,
                "frigate": 24.5,
                "parts": {},
            },
        )

    def test_a_detector_with_nothing_to_do(self) -> None:
        snapshot = stats({"yard": {}})
        self.add(snapshot, detector__cpu=0.3, recording=0.2)

        self.assertEqual(
            snapshot["server_load"]["parts"], {"detector": 0.3, "recording": 0.2}
        )
        self.assertEqual(snapshot["cameras"]["yard"]["cost"]["look"], 0.0)

    def test_each_model_has_its_own_cameras(self) -> None:
        both = config("yard", "gate")
        both.models = [MagicMock(scene="day"), MagicMock(scene="night")]
        devices = {"day": ["cpu", "cpu"], "night": ["edgetpu:usb"]}

        with (
            patch.object(
                FrigateConfig,
                "devices_for_model",
                lambda self, model: [MagicMock(raw=r) for r in devices[model.scene]],
            ),
            patch.object(
                FrigateConfig,
                "model_for_camera",
                lambda self, name: MagicMock(
                    scene="night" if name == "gate" else "day"
                ),
            ),
        ):
            self.assertEqual(
                load._cameras_by_detector(both),
                {"cpu": ["yard"], "cpu#2": ["yard"], "edgetpu:usb": ["gate"]},
            )

    def test_too_soon_to_tell(self) -> None:
        snapshot = stats({"yard": {}})
        load_stats = LoadStats()

        with patch.object(load.RestNotes, "open", return_value=None):
            load_stats.update_stats(snapshot, config("yard"))

        self.assertNotIn("server_load", snapshot)
        self.assertNotIn("cost", snapshot["cameras"]["yard"])


class TestAwakeCost(unittest.TestCase):
    """What a camera takes when the server looks at every picture."""

    # percent of a core while it does so, and while it rests
    AWAKE, RESTED = 20.0, 4.0

    def setUp(self) -> None:
        self.awake = AwakeCost()

    def add(self, *shares: float, cost: float = AWAKE) -> None:
        """Take in stretches of time in which these shares of the pictures are left out."""
        for share in shares:
            total = (1 - share) * cost + share * self.RESTED
            self.awake.add(total, share, 15)

    def test_without_any_rest(self) -> None:
        self.assertIsNone(self.awake.value)

        self.add(0)

        self.assertEqual(self.awake.value, self.AWAKE)

    def test_a_moment_says_little(self) -> None:
        self.awake.add(self.AWAKE, 0, 4)
        self.assertIsNone(self.awake.value)

        self.awake.add(self.AWAKE, 0, 8)

        self.assertAlmostEqual(self.awake.value, self.AWAKE)

    def test_nobody_knows_after_nothing_but_rest(self) -> None:
        self.add(1, 0.95, 1)

        self.assertIsNone(self.awake.value)

    def test_after_a_rest_for_a_part_of_the_time(self) -> None:
        self.add(0.4)
        # that might be any part of it
        self.assertIsNone(self.awake.value)

        self.add(1, 0.4, 0.5)

        self.assertAlmostEqual(self.awake.value, self.AWAKE)

    def test_too_few_pictures_say_little(self) -> None:
        self.add(1, *[0.6, 0.8] * 10)

        self.assertIsNone(self.awake.value)

    def test_what_is_long_ago_counts_less(self) -> None:
        self.add(*[0] * 200, cost=30)
        self.add(*[1] * 200)
        # what it takes to rest says nothing about it
        self.assertAlmostEqual(self.awake.value, 30)

        self.add(*[0] * round(COST_MEMORY / 15), cost=10)

        self.assertAlmostEqual(self.awake.value, 20, delta=1)


class TestLeftOut(unittest.TestCase):
    """How many of its pictures the server didn't look at, and what that saves."""

    def setUp(self) -> None:
        self.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        self.load_stats = LoadStats()
        self.load_stats.meter = MagicMock()
        self.config = config("yard")
        self.config.cameras["yard"].detect.enabled = True
        self.enterContext(patch.object(load.RestNotes, "open", return_value=self.notes))

    def look(
        self, rested: float = 0.0, cost: float = 20.0, fps: float = 5.0
    ) -> tuple[float | None, float | None]:
        """Get what a snapshot says 15 seconds after the last one.

        Args:
            rested: How many seconds of video were left out since then
            cost: What the camera took
            fps: Pictures per second that come from it
        """
        self.notes.left_out += rested
        self.load_stats.meter.measure.return_value = Costs(
            2, 2, 0.0, cost, cost, {"follow:yard": cost}, 15.0
        )
        snapshot = stats({"yard": {"camera_fps": fps}})
        self.load_stats.update_stats(snapshot, self.config)
        camera = snapshot["cameras"]["yard"]
        return camera["left_out_pct"], camera["awake_cost"]

    def test_a_camera_that_rests_now_and_then(self) -> None:
        # nobody knows how long ago that was
        self.assertEqual(self.look(rested=100), (None, None))
        self.assertEqual(self.look(), (0, 20))
        self.assertEqual(self.look(rested=15, cost=4), (100, 20))
        self.assertEqual(self.look(rested=6, cost=13.6), (40, 20))
        # the last stretch may have begun before
        self.assertEqual(self.look(rested=16, cost=4), (100, 20))

    def test_a_camera_that_was_started_again(self) -> None:
        self.look()
        self.look(rested=30)
        self.notes.left_out = 0

        self.assertEqual(self.look(rested=1), (None, None))
        self.assertEqual(self.look(), (0, 20))

    def test_a_camera_without_pictures_takes_nothing(self) -> None:
        self.look()
        self.look()

        self.assertEqual(self.look(cost=1, fps=0), (0, 20))

        self.config.cameras["yard"].enabled = False
        self.assertEqual(self.look(cost=0), (None, 20))

    def test_detection_makes_a_difference(self) -> None:
        self.look()
        self.look()
        self.config.cameras["yard"].detect.enabled = False

        self.assertEqual(self.look(cost=6), (0, 6))

        self.config.cameras["yard"].detect.enabled = True
        self.assertEqual(self.look(cost=20), (0, 20))

    def test_a_stream_that_ffmpeg_decodes(self) -> None:
        with patch.object(load.RestNotes, "open", return_value=None):
            self.look()

            self.assertEqual(self.look(cost=30), (0, 30))


class TestStream(unittest.TestCase):
    def setUp(self) -> None:
        self.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        self.load_stats = LoadStats()
        self.load_stats.meter = MagicMock()
        self.load_stats.meter.measure.return_value = None
        self.now = 1000.0
        self.enterContext(patch.object(load.RestNotes, "open", return_value=self.notes))
        clock = self.enterContext(patch.object(load, "time"))
        clock.time.side_effect = lambda: self.now
        clock.monotonic.side_effect = lambda: self.now

    def look(self, seconds: float = 15.0, **camera: Any) -> dict[str, Any] | None:
        """Get what a snapshot says about the stream after some seconds."""
        self.now += seconds
        snapshot = stats({"yard": camera})
        self.load_stats.update_stats(snapshot, config("yard"))
        stream: dict[str, Any] | None = snapshot["cameras"]["yard"]["stream"]
        return stream

    def test_what_a_camera_sends(self) -> None:
        self.notes.width, self.notes.height, self.notes.fps = 1920, 1080, 24.96
        self.notes.interval = 2.004
        self.notes.awake_cost = 9.713
        self.notes.is_short = 1
        self.look()

        self.assertEqual(
            self.look(),
            {
                "width": 1920,
                "height": 1080,
                "fps": 25.0,
                "keyframe_interval": 2.0,
                "awake_cpu": 9.71,
                "quiet_pct": 100.0,
                "is_short": True,
                "is_followed": False,
            },
        )

    def test_a_stream_that_is_left_to_a_graphics_chip(self) -> None:
        self.notes.width, self.notes.height = 3840, 2160
        self.notes.awake_cost = 48.0
        self.notes.on_chip = 1

        stream = self.look()

        # that's what it took before
        self.assertIsNone(stream["awake_cpu"])
        self.assertEqual((stream["width"], stream["height"]), (3840, 2160))

    def test_what_isnt_known(self) -> None:
        self.assertEqual(
            self.look(),
            {
                "width": None,
                "height": None,
                "fps": None,
                "keyframe_interval": None,
                "awake_cpu": None,
                "quiet_pct": None,
                "is_short": False,
                "is_followed": False,
            },
        )

    def test_how_quiet_it_is(self) -> None:
        self.look()

        for i in range(10):
            if i < 3:
                self.notes.busy_at = self.now + 14
            stream = self.look()

        self.assertAlmostEqual(stream["quiet_pct"], 70, delta=0.5)

        # nobody knows what goes on while a camera is offline
        for _ in range(10):
            stream = self.look(camera_fps=0.0)

        self.assertAlmostEqual(stream["quiet_pct"], 70, delta=0.5)

    def test_a_rest_is_not_always_quiet(self) -> None:
        """Somebody watches, so the camera rests, but something moves there."""
        self.look()
        self.notes.moving_at = self.now + 14

        stream = self.look()

        assert stream is not None
        self.assertEqual(stream["quiet_pct"], 0)

    def test_a_device_that_follows_everything(self) -> None:
        self.notes.covered_by = 3

        stream = self.look()

        assert stream is not None
        self.assertIs(stream["is_followed"], True)

    def test_an_eventful_day_is_forgotten(self) -> None:
        self.look()

        for hours in range(24):
            self.notes.busy_at = self.now + 3600
            self.look(3600)

        for hours in range(24):
            stream = self.look(3600)

        self.assertAlmostEqual(stream["quiet_pct"], 67, delta=1)


if __name__ == "__main__":
    unittest.main()
