"""Tests for listening to recordings while they are saved."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.config import FrigateConfig
from frigate.sounds import recordings
from frigate.sounds.ear import UNKNOWN, Heard
from frigate.sounds.recordings import RHYTHM_SCORE, RecordingListener, get_level
from frigate.sounds.rhythm import Alarm
from frigate.test.sounds import CO, SMOKE, make_alarm, make_noise, write_recording
from frigate.video.stream import can_decode

START = 1_800_000_000.0
CONFIG = """
mqtt:
  enabled: false
cameras:
  door:
    ffmpeg:
      inputs:
        - path: rtsp://10.0.0.1/video
          roles: [detect]
"""


class ListenerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = directory.name

        for name, value in (
            ("CACHE_DIR", self.folder),
            ("SoundReporter", MagicMock()),
        ):
            patcher = patch.object(recordings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.config = FrigateConfig.parse_yaml(CONFIG)
        self.listener = self.make_listener()

    def make_listener(self) -> RecordingListener:
        listener = RecordingListener(self.config, MagicMock())
        self.addCleanup(listener.executor.shutdown)
        return listener

    def choose(self, **settings) -> None:
        camera = self.config.cameras["door"]
        camera.sounds = camera.sounds.model_copy(update=settings)

    def record(self, samples: np.ndarray | None, **options) -> str:
        path = os.path.join(self.folder, "door@20270115080000+0000.mp4")
        write_recording(path, samples, **options)
        return path

    def get_reports(self) -> list[tuple[str, list, float]]:
        return [call.args for call in self.listener.reporter.report.call_args_list]


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestListen(ListenerTest):
    async def test_rates_what_it_hears(self) -> None:
        path = self.record(make_noise(10))
        heard = await self.listener.listen("door", path, START)

        self.assertEqual(heard.rating, UNKNOWN)
        self.assertAlmostEqual(heard.loudness, -40, delta=4)
        self.assertIsNone(heard.alarm)
        self.assertEqual(self.get_reports(), [])
        # nothing is left behind
        self.assertEqual(os.listdir(self.folder), [os.path.basename(path)])

    async def test_tells_about_an_alarm(self) -> None:
        for label, rhythm, seconds in (("fire_alarm", SMOKE, 10), ("co_alarm", CO, 14)):
            with self.subTest(label):
                self.listener = self.make_listener()
                self.listener.reporter.reset_mock()
                samples = make_alarm(seconds, rhythm, start=1) + make_noise(seconds)
                heard = await self.listener.listen("door", self.record(samples), START)
                [(camera, [sound], loudness)] = self.get_reports()

                self.assertEqual(camera, "door")
                self.assertEqual(sound.label, label)
                self.assertEqual(sound.score, RHYTHM_SCORE)
                self.assertAlmostEqual(sound.start, START + 1, delta=0.3)
                self.assertGreater(sound.end, START + 7)
                self.assertEqual(loudness, heard.loudness)

    async def test_alarm_that_nobody_wants_to_know_about(self) -> None:
        self.choose(listen=["co_alarm", "bark"])
        path = self.record(make_alarm(10) + make_noise(10))
        heard = await self.listener.listen("door", path, START)

        self.assertEqual(heard.alarm.label, "fire_alarm")
        self.assertEqual(self.get_reports(), [])

    async def test_switched_off(self) -> None:
        path = self.record(make_alarm(10) + make_noise(10))

        for settings in ({"enabled": False}, {"listen": []}):
            with self.subTest(settings):
                self.choose(**{"enabled": True, "listen": ["bark"], **settings})

                with patch.object(recordings, "read_sound") as read:
                    self.assertIsNone(await self.listener.listen("door", path, START))

                read.assert_not_called()

        self.assertEqual(self.get_reports(), [])

    async def test_starts_over_after_it_was_off(self) -> None:
        path = self.record(make_noise(10))

        for number in range(10):
            last = await self.listener.listen("door", path, START + 10 * number)

        self.assertNotEqual(last.rating, UNKNOWN)
        self.choose(enabled=False)
        await self.listener.listen("door", path, START + 100)
        self.choose(enabled=True)
        heard = await self.listener.listen("door", path, START + 110)
        self.assertEqual(heard.rating, UNKNOWN)

    async def test_other_kinds_of_sound_are_left_out_quietly(self) -> None:
        path = self.record(make_noise(10), rate=48000, codec="libopus")

        with self.assertNoLogs(recordings.logger, "INFO"):
            self.assertIsNone(await self.listener.listen("door", path, START))

    async def test_problems_cost_nothing_but_the_sound(self) -> None:
        path = self.record(make_noise(10))
        good = self.record(make_noise(10))

        with open(path, "rb") as file:
            whole = file.read()

        bad = os.path.join(self.folder, "bad.mp4")

        with open(bad, "wb") as file:
            file.write(whole[:-50])

        # it's said only once
        with self.assertLogs(recordings.logger, "INFO") as logs:
            self.assertIsNone(await self.listener.listen("door", bad, START))
            self.assertIsNone(await self.listener.listen("door", bad, START))

        self.assertEqual(len(logs.records), 1)
        self.assertIn("bad.mp4", logs.output[0])
        self.assertIsNotNone(await self.listener.listen("door", good, START))

    async def test_mark_goes_away_after_an_error(self) -> None:
        path = self.record(make_noise(10))

        with (
            patch("frigate.sounds.decode.decode", side_effect=ValueError),
            self.assertLogs(recordings.logger, "WARNING"),
        ):
            self.assertIsNone(await self.listener.listen("door", path, START))

        self.assertFalse(os.path.exists(self.listener.mark))
        self.assertIsNotNone(await self.listener.listen("door", path, START))

    async def test_does_not_listen_again_to_what_ended_the_process(self) -> None:
        path = self.record(make_noise(10))

        # as if the process had ended in the middle of it
        def end(*_) -> None:
            self.assertTrue(os.path.exists(self.listener.mark))
            raise SystemExit

        with patch.object(recordings.os, "remove"):
            with patch("frigate.sounds.decode.decode", side_effect=end):
                with self.assertRaises(SystemExit):
                    self.listener._listen("door", path, START)

        with self.assertLogs(recordings.logger, "ERROR"):
            self.listener = self.make_listener()

        self.assertIsNone(await self.listener.listen("door", path, START))

        # the next start tries again
        self.listener = self.make_listener()
        self.assertIsNotNone(await self.listener.listen("door", path, START))


class TestRating(ListenerTest):
    def test_what_needs_a_name(self) -> None:
        for name, heard, listen, expected in (
            ("nothing", None, ["bark"], None),
            ("silence", Heard(0, -80, None), ["bark"], None),
            ("something", Heard(1.23456, -40, None), ["bark"], 1.235),
            ("nobody asks for it", Heard(3, -40, None), [], None),
            ("only the rhythm counts", Heard(3, -40, None), ["co_alarm"], None),
        ):
            with self.subTest(name):
                self.choose(listen=listen)
                self.assertEqual(self.listener.get_rating("door", heard), expected)

    def test_what_has_to_be_kept(self) -> None:
        alarm = Alarm("fire_alarm", START, START + 7)

        for name, heard, expected in (
            ("nothing", None, 0),
            ("usual", Heard(1, -40, None), 0),
            ("remarkable", Heard(3.2, -40.4, None), -40),
            ("an alarm", Heard(0.5, -20, alarm), -20),
            # 0 would mean that there's none
            ("as loud as possible", Heard(5, 0.1, None), -1),
        ):
            with self.subTest(name):
                self.assertEqual(get_level(heard), expected)


class TestStop(ListenerTest):
    def test_lets_go_of_everything(self) -> None:
        self.listener.stop()
        self.listener.reporter.stop.assert_called_once()

        with self.assertRaises(RuntimeError):
            self.listener.executor.submit(print)


if __name__ == "__main__":
    unittest.main()
