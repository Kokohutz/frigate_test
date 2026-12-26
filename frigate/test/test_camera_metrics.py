"""Tests for what the processes of a camera tell about it."""

import multiprocessing as mp
import unittest
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

from frigate.camera import AllCameraMetrics, CameraMetrics


def capture(metrics: CameraMetrics) -> None:
    metrics.camera_fps.value = 4.9
    metrics.stalls_last_hour.value = 3
    metrics.frame_queue.put(("yard_frame0", 1700000000.5))


def listen(audio: Any, started: Any, added: Any) -> None:
    started.set()
    added.wait(30)
    audio["attic"].audio_rms.value = 512.5


class TestCameraMetrics(unittest.TestCase):
    def run_process(self, target: Callable, *args: Any) -> mp.Process:
        # the way Frigate starts its processes
        process = mp.get_context("forkserver").Process(
            target=target, args=args, daemon=True
        )
        process.start()
        self.addCleanup(process.join)
        self.addCleanup(process.kill)
        return process

    def test_starts_without_numbers(self) -> None:
        metrics = CameraMetrics(MagicMock())
        self.assertEqual(metrics.camera_fps.value, 0)
        self.assertEqual(metrics.process_pid.value, 0)
        self.assertTrue(metrics.frame_queue.empty())

        # these can be 0 as well, so it takes something else to say that there's none
        self.assertLess(metrics.detection_work.value, 0)
        self.assertLess(metrics.detection_work_saved.value, 0)

    def test_the_main_process_sees_what_the_others_write(self) -> None:
        metrics, other = CameraMetrics(MagicMock()), CameraMetrics(MagicMock())
        # the audio process doesn't get them like this, and mocks can't be passed on
        metrics.audio_rms = metrics.audio_dBFS = None  # type: ignore[assignment]
        self.run_process(capture, metrics).join(timeout=30)

        self.assertEqual(metrics.camera_fps.value, 4.9)
        self.assertEqual(metrics.stalls_last_hour.value, 3)
        self.assertEqual(metrics.frame_queue.get(timeout=5)[0], "yard_frame0")

        self.assertEqual(other.camera_fps.value, 0)
        self.assertTrue(other.frame_queue.empty())

    def test_the_audio_process_finds_a_camera_that_was_added_later(self) -> None:
        with mp.Manager() as manager:
            metrics = AllCameraMetrics(manager)
            metrics["yard"] = CameraMetrics(manager)
            started, added = manager.Event(), manager.Event()
            process = self.run_process(listen, metrics.audio, started, added)
            self.assertTrue(started.wait(30))

            metrics["attic"] = CameraMetrics(manager)
            added.set()
            process.join(timeout=30)

            self.assertEqual(metrics["attic"].audio_rms.value, 512.5)
            self.assertEqual(metrics["yard"].audio_rms.value, 0)


class TestAllCameraMetrics(unittest.TestCase):
    def setUp(self) -> None:
        self.metrics = AllCameraMetrics(MagicMock(dict=dict))
        self.yard, self.attic = MagicMock(), MagicMock()
        self.metrics["yard"] = self.yard
        self.metrics["attic"] = self.attic

    def test_the_audio_process_finds_its_part(self) -> None:
        self.assertEqual(
            self.metrics.audio["yard"], (self.yard.audio_rms, self.yard.audio_dBFS)
        )

        # a camera that was added again starts with new values
        new = self.metrics["yard"] = MagicMock()
        self.assertIs(self.metrics.audio["yard"].audio_rms, new.audio_rms)

    def test_nobody_finds_a_camera_that_is_gone(self) -> None:
        self.assertIs(self.metrics.pop("yard", None), self.yard)
        self.assertIsNone(self.metrics.pop("yard", None))
        self.assertEqual(list(self.metrics), ["attic"])
        self.assertEqual(list(self.metrics.audio), ["attic"])

    def test_a_camera_can_go_while_somebody_looks_through_them(self) -> None:
        """As the statistics are made by another thread."""
        seen = {}

        for camera, metrics in self.metrics.items():
            seen[camera] = metrics
            self.metrics.pop("attic", None)

        self.assertEqual(seen, {"yard": self.yard, "attic": self.attic})

        for _ in self.metrics:
            self.metrics["cellar"] = MagicMock()

        for _ in self.metrics.values():
            self.metrics.pop("cellar", None)

        self.assertEqual(list(self.metrics), ["yard"])


if __name__ == "__main__":
    unittest.main()
