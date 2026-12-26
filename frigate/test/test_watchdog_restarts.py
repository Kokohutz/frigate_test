"""Tests for parts of Frigate that end unexpectedly and are started again."""

import os
import queue
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from frigate.app import FrigateApp
from frigate.object_detection.base import next_request
from frigate.util.process import (
    EXTRA_OOM_SIZE,
    OPTIONAL_OOM_SIZE,
    volunteer_for_oom,
)
from frigate.watchdog import (
    FORK_SERVER_GONE,
    MAX_DETECTOR_RESTARTS,
    MEMORY_PAUSE_S,
    FrigateWatchdog,
    Restarts,
)


class TestRestarts(unittest.TestCase):
    def test_at_once_then_less_and_less_often(self) -> None:
        restarts = Restarts()
        times = []

        for second in range(2000):
            if restarts.is_due(second):
                restarts.note(second)
                times.append(second)

        self.assertEqual(times[:7], [0, 10, 30, 70, 150, 310, 610])

    def test_starts_over_after_a_calm_time(self) -> None:
        restarts = Restarts()
        restarts.note(0)
        restarts.note(10)
        self.assertEqual(restarts.pause, 20)

        restarts.note(10 + Restarts.CALM_S + 1)

        self.assertEqual(restarts.pause, Restarts.FIRST_PAUSE_S)


class WatchdogTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1000.0

        for name in ("raise_notice", "restart_frigate", "logger"):
            patcher = patch(f"frigate.watchdog.{name}")
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

        patcher = patch("frigate.watchdog.time.monotonic", side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestMonitoredProcesses(WatchdogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.process = self.running()
        self.factory = MagicMock(side_effect=self.running)
        self.on_restart = MagicMock()
        self.watchdog = FrigateWatchdog({}, MagicMock())
        self.watchdog.register("recording", self.process, self.factory, self.on_restart)
        self.entry = self.watchdog._monitored[0]

    def running(self) -> MagicMock:
        process = MagicMock(exitcode=None, is_optional=False)
        process.is_alive.side_effect = lambda: process.exitcode is None
        return process

    def check(self) -> None:
        self.watchdog._check_process(self.entry)

    def test_starts_a_killed_process_again(self) -> None:
        self.check()
        self.factory.assert_not_called()

        self.process.exitcode = -signal.SIGKILL
        self.check()

        self.assertIsNot(self.entry.process, self.process)
        self.entry.process.start.assert_called_once_with()
        self.on_restart.assert_called_once_with(self.entry.process)
        self.raise_notice.assert_called_once_with(
            "process_killed", scope="recording", params={"part": "recording"}
        )

        self.check()
        self.factory.assert_called_once()

    def test_an_optional_one_leaves_the_memory_to_the_others(self) -> None:
        self.process.is_optional = True
        self.process.exitcode = -signal.SIGKILL
        self.check()
        self.now += MEMORY_PAUSE_S - 1
        self.check()
        self.factory.assert_not_called()

        self.now += 1
        self.check()
        self.factory.assert_called_once()

    def test_an_optional_one_that_crashed_is_back_at_once(self) -> None:
        self.process.is_optional = True
        self.process.exitcode = 1
        self.check()
        self.factory.assert_called_once()

    def test_leaves_one_that_ended_on_purpose(self) -> None:
        self.process.exitcode = 0
        self.check()
        self.factory.assert_not_called()

    def test_tries_again_if_it_can_not_be_started(self) -> None:
        self.process.exitcode = 1
        self.factory.side_effect = OSError("Cannot allocate memory")
        self.check()
        self.process.close.assert_not_called()

        self.factory.side_effect = self.running
        self.now += Restarts.FIRST_PAUSE_S
        self.check()

        self.process.close.assert_called_once_with()
        self.assertIsNone(self.entry.process.exitcode)
        self.raise_notice.assert_called_with(
            "process_crashed", scope="recording", params={"part": "recording"}
        )


class TestDetectors(WatchdogTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.detector = MagicMock()
        self.detector.detection_start.value = 0.0
        self.detector.detect_process.is_alive.return_value = False
        self.detector.detect_process.exitcode = -signal.SIGKILL
        self.watchdog = FrigateWatchdog({"cpu": self.detector}, MagicMock())

    def test_only_the_detector_starts_again(self) -> None:
        self.watchdog._check_detectors()

        self.detector.start_or_restart.assert_called_once_with()
        self.raise_notice.assert_called_once_with(
            "detector_killed", scope="cpu", params={"detector": "cpu"}
        )
        self.restart_frigate.assert_not_called()

    def test_frigate_starts_over_if_that_does_not_help(self) -> None:
        for _ in range(1000):
            self.watchdog._check_detectors()
            self.now += 1

            if self.restart_frigate.called:
                break

        self.assertEqual(
            self.detector.start_or_restart.call_count, MAX_DETECTOR_RESTARTS
        )
        self.restart_frigate.assert_called_once_with()

    def test_tries_again_if_it_can_not_be_started(self) -> None:
        self.detector.start_or_restart.side_effect = OSError("Cannot allocate memory")
        self.watchdog._check_detectors()
        self.now += Restarts.FIRST_PAUSE_S
        self.watchdog._check_detectors()
        self.assertEqual(self.detector.start_or_restart.call_count, 2)

    def test_a_detector_that_runs_is_left_alone(self) -> None:
        self.detector.detect_process.is_alive.return_value = True
        self.watchdog._check_detectors()
        self.detector.start_or_restart.assert_not_called()


class TestVitalProcesses(WatchdogTestCase):
    """Without them, starting single processes again doesn't help."""

    def setUp(self) -> None:
        super().setUp()
        self.manager = MagicMock()
        self.manager._process.is_alive.return_value = True
        self.process = MagicMock(exitcode=None)
        self.process.is_alive.return_value = True
        self.detector = MagicMock()
        self.detector.detection_start.value = 0.0
        self.detector.detect_process.exitcode = None
        self.factory = MagicMock()

        # two rounds, then Frigate is told to stop
        self.stop_event = MagicMock()
        self.stop_event.wait.side_effect = [False, False, True]

        self.watchdog = FrigateWatchdog(
            {"cpu": self.detector}, self.stop_event, self.manager
        )
        self.watchdog.register("recording", self.process, self.factory)

        patcher = patch("frigate.watchdog.threading.Timer")
        self.timer = patcher.start()
        self.addCleanup(patcher.stop)

        patcher = patch("frigate.watchdog.time.sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_started_over(self) -> None:
        self.restart_frigate.assert_called_once_with()
        self.raise_notice.assert_called_once_with("frigate_killed")
        self.factory.assert_not_called()
        self.detector.start_or_restart.assert_not_called()
        # if it can't stop, it ends anyway
        self.assertIs(self.timer.call_args.args[1], os._exit)
        self.timer.return_value.start.assert_called_once_with()

    def test_nothing_happens_while_they_are_there(self) -> None:
        self.watchdog.run()
        self.restart_frigate.assert_not_called()

    def test_the_one_that_holds_what_the_others_share(self) -> None:
        self.manager._process.is_alive.return_value = False
        self.watchdog.run()
        self.assert_started_over()

    def test_the_one_that_starts_the_others(self) -> None:
        # they go on, but Python takes them for ended
        for process in (self.process, self.detector.detect_process):
            process.exitcode = FORK_SERVER_GONE
            process.is_alive.return_value = False

        self.watchdog.run()
        self.assert_started_over()


class TestWhenMemoryRunsOut(unittest.TestCase):
    def test_replaceable_processes_go_first(self) -> None:
        with tempfile.NamedTemporaryFile("w+", suffix="oom_score_adj") as file:
            # before Python 3.12, none can be made while the class is patched
            score = Path(file.name)

            for memory, is_optional, before, after in (
                (8 * EXTRA_OOM_SIZE, False, "0", 125),
                (64 * EXTRA_OOM_SIZE, False, "0", 16),
                # cameras and recordings go on without it
                (8 * (EXTRA_OOM_SIZE + OPTIONAL_OOM_SIZE), True, "0", 125),
                # the container was started with a score of its own
                (8 * EXTRA_OOM_SIZE, False, "-500\n", -375),
                (8 * EXTRA_OOM_SIZE, False, "900", 1000),
            ):
                score.write_text(before)

                with (
                    self.subTest(memory=memory, optional=is_optional, before=before),
                    patch("frigate.util.process.memory_total", return_value=memory),
                    patch("frigate.util.process.pathlib.Path") as path,
                ):
                    path.return_value = score
                    volunteer_for_oom(is_optional)

                    self.assertEqual(int(score.read_text()), after)

    def test_goes_on_where_that_is_not_allowed(self) -> None:
        with patch("frigate.util.process.pathlib.Path") as path:
            path.return_value.read_text.side_effect = PermissionError
            volunteer_for_oom(is_optional=False)

    def test_the_next_start_tells_that_frigate_was_killed(self) -> None:
        app = FrigateApp.__new__(FrigateApp)

        with (
            tempfile.TemporaryDirectory() as config_dir,
            patch("frigate.app.CONFIG_DIR", config_dir),
            patch("frigate.app.NoticeRegistry"),
            patch("frigate.app.install_registry"),
            patch("frigate.app.raise_notice") as raise_notice,
        ):
            app.install_notice_registry()
            raise_notice.assert_not_called()

            (Path(config_dir) / ".killed").touch()
            app.install_notice_registry()
            raise_notice.assert_called_once_with("frigate_killed")

            # only once
            app.install_notice_registry()
            raise_notice.assert_called_once()


class TestNextRequest(unittest.TestCase):
    def test_does_not_hold_the_lock_while_waiting(self) -> None:
        # whoever holds the lock when it is killed keeps it forever
        requests = MagicMock()
        requests._reader.poll.return_value = False

        with self.assertRaises(queue.Empty):
            next_request(requests)

        requests.get.assert_not_called()

        requests._reader.poll.return_value = True
        self.assertIs(next_request(requests), requests.get.return_value)


if __name__ == "__main__":
    unittest.main()
