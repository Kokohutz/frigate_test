"""Tests for CameraMaintainer: SHM cleanup on camera remove, and cameras that die.

Regression coverage for the case where a camera is removed and then a
new camera is added with the same name. Without unlinking the per-frame
YUV SHM slots, the maintainer's frame_manager.create call hits
FileExistsError and falls back to reopening the existing segment at the
*old* size, which the new ffmpeg process then writes mismatched-size
frames into.
"""

import signal
import unittest
from unittest.mock import MagicMock, patch

from frigate.camera.maintainer import CameraMaintainer
from frigate.util.shared_event import SharedEvent
from frigate.watchdog import FORK_SERVER_GONE, Restarts


class TestMaintainerUnlinkFrameSlotsOnRemove(unittest.TestCase):
    def _make_maintainer(self) -> CameraMaintainer:
        """Build a maintainer without invoking __init__ (avoids needing real
        FrigateConfig, queues, multiprocessing manager, etc.). We're only
        exercising the SHM-cleanup helper, so the surrounding init is
        irrelevant."""
        maintainer = CameraMaintainer.__new__(CameraMaintainer)
        maintainer.frame_manager = MagicMock()
        return maintainer

    def test_unlinks_only_segments_with_matching_prefix(self) -> None:
        maintainer = self._make_maintainer()
        maintainer.frame_manager.shm_store = {
            "front_frame0": object(),
            "front_frame1": object(),
            "front_frame2": object(),
            # Different camera; must not be touched.
            "side_frame0": object(),
            # Detector input/output buffers are sized by the model and
            # cached by the long-lived DetectorRunner — must not be
            # touched even when their owning camera is removed.
            "front": object(),
            "out-front": object(),
        }

        # __name-mangled access from outside the class.
        maintainer._CameraMaintainer__unlink_camera_frame_slots("front")

        deleted = [c.args[0] for c in maintainer.frame_manager.delete.call_args_list]
        self.assertEqual(
            sorted(deleted),
            ["front_frame0", "front_frame1", "front_frame2"],
        )

    def test_handles_camera_with_no_slots(self) -> None:
        """Cameras that were removed before any frame slot was ever
        created (e.g. cancelled during preparing_clip) should be a no-op."""
        maintainer = self._make_maintainer()
        maintainer.frame_manager.shm_store = {"other_frame0": object()}

        maintainer._CameraMaintainer__unlink_camera_frame_slots("front")

        maintainer.frame_manager.delete.assert_not_called()

    def test_swallows_delete_errors(self) -> None:
        """Unlink failures shouldn't abort the remove loop — best-effort."""
        maintainer = self._make_maintainer()
        maintainer.frame_manager.shm_store = {
            "front_frame0": object(),
            "front_frame1": object(),
        }
        maintainer.frame_manager.delete.side_effect = OSError("simulated")

        # Both slots are attempted; the OSError on the first doesn't
        # prevent the second from being tried.
        with patch("frigate.camera.maintainer.logger"):
            maintainer._CameraMaintainer__unlink_camera_frame_slots("front")

        self.assertEqual(maintainer.frame_manager.delete.call_count, 2)


class FakeProcess:
    """A process of a camera that can end."""

    def __init__(self, kind: str, camera: str, can_start: bool = True) -> None:
        self.name = f"frigate.{kind}:{camera}"
        self.pid = 1
        self.can_start = can_start
        self.exitcode: int | None = None
        self.was_joined = False

    def start(self) -> None:
        if not self.can_start:
            raise OSError("Cannot allocate memory")

    def is_alive(self) -> bool:
        return self.exitcode is None

    def join(self, timeout: float | None = None) -> None:
        # the stop event is set, so it ends
        self.exitcode = self.exitcode or 0
        self.was_joined = True


class TestMaintainerRevivesCameras(unittest.TestCase):
    CAMERAS = ("front", "side")

    def setUp(self) -> None:
        config = MagicMock()
        config.cameras = {
            name: MagicMock(enabled_in_config=True, frame_shape_yuv=(6, 4))
            for name in self.CAMERAS
        }
        for name, camera in config.cameras.items():
            camera.name = name

        self.now = 1000.0
        self.can_start = True
        self.started: list[str] = []

        for target, replacement in (
            ("CameraConfigUpdateSubscriber", MagicMock()),
            ("SharedMemoryFrameManager", MagicMock()),
            ("RestNotes", MagicMock()),
            ("models_for_camera", MagicMock()),
            ("calculate_shm_requirements", lambda _: None),
            ("empty_and_close_queue", MagicMock()),
            ("CameraTracker", lambda config, *_: self._process("process", config)),
            ("CameraCapture", lambda config, *_: self._process("capture", config)),
        ):
            patcher = patch(f"frigate.camera.maintainer.{target}", replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

        patcher = patch("frigate.camera.maintainer.raise_notice")
        self.raise_notice = patcher.start()
        self.addCleanup(patcher.stop)

        self.maintainer = CameraMaintainer(
            config,
            MagicMock(),
            MagicMock(),
            {name: MagicMock() for name in self.CAMERAS},
            {name: MagicMock() for name in self.CAMERAS},
            SharedEvent(),
            MagicMock(),
        )
        self.maintainer.region_grids = {name: [] for name in self.CAMERAS}

        for name, camera in config.cameras.items():
            self.maintainer._CameraMaintainer__start_camera_processor(name, camera)
            self.maintainer._CameraMaintainer__start_camera_capture(name, camera)

        self.started.clear()

    def _process(self, kind: str, config: MagicMock) -> FakeProcess:
        process = FakeProcess(kind, config.name, self.can_start)
        self.started.append(process.name)
        return process

    def _check(self, seconds_later: float = 1) -> list[str]:
        """Let the maintainer have a look and return what it started."""
        self.started.clear()
        self.now += seconds_later

        with (
            patch("frigate.camera.maintainer.time.monotonic", return_value=self.now),
            patch("frigate.camera.maintainer.logger"),
        ):
            self.maintainer._CameraMaintainer__revive_cameras()

        return list(self.started)

    def test_nothing_happens_while_all_is_well(self) -> None:
        self.assertEqual(self._check(), [])
        self.raise_notice.assert_not_called()

    def test_both_processes_start_over_when_one_is_gone(self) -> None:
        for processes, others, exit_code, notice in (
            (
                self.maintainer.capture_processes,
                self.maintainer.camera_processes,
                -signal.SIGKILL,
                "camera_killed",
            ),
            (
                self.maintainer.camera_processes,
                self.maintainer.capture_processes,
                -signal.SIGSEGV,
                "camera_crashed",
            ),
            # its thread ended with an error, the process itself is fine
            (
                self.maintainer.capture_processes,
                self.maintainer.camera_processes,
                0,
                "camera_crashed",
            ),
        ):
            with self.subTest(notice=notice, exit_code=exit_code):
                other = others["front"]
                processes["front"].exitcode = exit_code

                started = self._check(seconds_later=Restarts.CALM_S)

                self.assertEqual(
                    started, ["frigate.process:front", "frigate.capture:front"]
                )
                self.assertTrue(other.was_joined)
                self.raise_notice.assert_called_with(notice, scope="front")
                self.assertEqual(self._check(), [])

        self.assertEqual(self.raise_notice.call_count, 3)

    def test_nothing_is_started_twice(self) -> None:
        # without its fork server, Python takes all processes for ended
        for processes in (
            self.maintainer.capture_processes,
            self.maintainer.camera_processes,
        ):
            for process in processes.values():
                process.exitcode = FORK_SERVER_GONE

        self.assertEqual(self._check(), [])

    def test_nothing_is_started_while_frigate_stops(self) -> None:
        self.maintainer.capture_processes["front"].exitcode = 1
        self.maintainer.stop_event.set()
        self.assertEqual(self._check(), [])

    def test_waits_longer_and_longer_if_it_does_not_help(self) -> None:
        attempts = []

        for second in range(2000):
            self.maintainer.capture_processes["front"].exitcode = -signal.SIGKILL

            if self._check():
                attempts.append(second)

        pauses = [b - a for a, b in zip(attempts, attempts[1:])]
        self.assertEqual(pauses[:7], [10, 20, 40, 80, 160, 300, 300])

        # once it went well for a while, it gets another quick try
        self.assertTrue(self._check(seconds_later=Restarts.LONGEST_PAUSE_S))
        self.assertFalse(self._check(seconds_later=Restarts.CALM_S))
        self.maintainer.capture_processes["front"].exitcode = -signal.SIGKILL
        self.assertTrue(self._check())
        self.maintainer.capture_processes["front"].exitcode = -signal.SIGKILL
        self.assertFalse(self._check())
        self.assertTrue(self._check(seconds_later=Restarts.FIRST_PAUSE_S))

    def test_tries_again_if_there_is_no_memory_for_a_new_process(self) -> None:
        self.maintainer.camera_processes["front"].exitcode = -signal.SIGKILL
        self.can_start = False
        self.assertEqual(self._check(), ["frigate.process:front"])

        self.can_start = True
        self.assertEqual(self._check(), [])
        self.assertEqual(
            self._check(seconds_later=Restarts.FIRST_PAUSE_S),
            ["frigate.process:front", "frigate.capture:front"],
        )


if __name__ == "__main__":
    unittest.main()
