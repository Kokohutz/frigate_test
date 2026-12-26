"""Tests for the episode notices: skipped detections, dropped frames, high CPU, and
cameras that are offline."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call, patch

from frigate.const import REPLAY_CAMERA_PREFIX
from frigate.notices.types import NOTICE_KINDS
from frigate.stats import emitter
from frigate.stats.emitter import (
    DROPPED_FRAMES_PCT,
    SKIPPED_DETECTIONS_PCT,
    EpisodeTracker,
    cpu_average,
)
from frigate.stats.util import frame_percent


class TestFramePercent(unittest.TestCase):
    def test_share_of_all_frames(self):
        self.assertEqual(frame_percent(0.5, 5.0, True), 10.0)

    def test_offline_camera_reports_zero(self):
        self.assertEqual(frame_percent(2.0, 0.0, True), 0.0)

    def test_disabled_camera_reports_zero(self):
        self.assertEqual(frame_percent(2.0, 5.0, False), 0.0)


class TestEpisodeTracker(unittest.TestCase):
    def _cameras(self, pct: float) -> dict:
        return {"front_door": pct}

    def test_below_threshold_never_qualifies(self):
        tracker = EpisodeTracker(SKIPPED_DETECTIONS_PCT)

        for tick in range(10):
            self.assertEqual(tracker.update(self._cameras(4.9), tick * 15.0), [])

    def test_qualifies_once_after_the_hold(self):
        tracker = EpisodeTracker(SKIPPED_DETECTIONS_PCT)

        results = [
            tracker.update(self._cameras(10.0), tick * 15.0) for tick in range(8)
        ]

        # ticks at 0, 15, 30, and 45 s are inside the hold; 60 s qualifies
        self.assertEqual(results[:4], [[], [], [], []])
        self.assertEqual(results[4], ["front_door"])
        self.assertEqual(results[5:], [[], [], []])

    def test_a_dip_restarts_the_hold(self):
        tracker = EpisodeTracker(SKIPPED_DETECTIONS_PCT)

        for now, pct in ((0.0, 10.0), (15.0, 10.0), (30.0, 10.0), (45.0, 2.0)):
            self.assertEqual(tracker.update(self._cameras(pct), now), [])

        self.assertEqual(tracker.update(self._cameras(10.0), 60.0), [])
        self.assertEqual(tracker.update(self._cameras(10.0), 120.0), ["front_door"])

    def test_recovery_then_relapse_is_a_new_episode(self):
        tracker = EpisodeTracker(SKIPPED_DETECTIONS_PCT)
        tracker.update(self._cameras(10.0), 0.0)
        self.assertEqual(tracker.update(self._cameras(10.0), 60.0), ["front_door"])

        tracker.update(self._cameras(0.0), 75.0)
        tracker.update(self._cameras(10.0), 90.0)

        self.assertEqual(tracker.update(self._cameras(10.0), 150.0), ["front_door"])

    def test_cameras_are_tracked_separately(self):
        tracker = EpisodeTracker(SKIPPED_DETECTIONS_PCT)
        tracker.update({"a": 10.0, "b": 0.0}, 0.0)

        qualified = tracker.update({"a": 10.0, "b": 10.0}, 60.0)

        self.assertEqual(qualified, ["a"])

    def test_a_removed_camera_starts_a_new_episode(self):
        tracker = EpisodeTracker(SKIPPED_DETECTIONS_PCT)
        tracker.update(self._cameras(10.0), 0.0)
        tracker.update({}, 15.0)
        tracker.update(self._cameras(10.0), 30.0)

        self.assertEqual(tracker.update(self._cameras(10.0), 60.0), [])
        self.assertEqual(tracker.update(self._cameras(10.0), 90.0), ["front_door"])

    def test_a_missing_value_ends_the_episode(self):
        tracker = EpisodeTracker(SKIPPED_DETECTIONS_PCT)
        tracker.update(self._cameras(10.0), 0.0)
        tracker.update({"front_door": None}, 30.0)

        self.assertEqual(tracker.update(self._cameras(10.0), 60.0), [])


class TestCpuAverage(unittest.TestCase):
    def test_reads_the_lifetime_average(self):
        usages = {"42": {"cpu": "80.0", "cpu_average": "25.0"}}

        self.assertEqual(cpu_average(usages, 42), 25.0)

    def test_unknown_process_has_no_average(self):
        self.assertIsNone(cpu_average({}, 42))
        self.assertIsNone(cpu_average({"42": {"cpu_average": "25.0"}}, None))
        self.assertIsNone(cpu_average({"42": {"cpu_average": ""}}, 42))


class TestEmitterNotices(unittest.TestCase):
    def setUp(self):
        raise_patch = patch.object(emitter, "raise_notice")
        resolve_patch = patch.object(emitter, "resolve_notice")
        flush_patch = patch.object(emitter, "flush_notices")
        self.raise_notice = raise_patch.start()
        self.resolve_notice = resolve_patch.start()
        self.flush_notices = flush_patch.start()
        self.addCleanup(raise_patch.stop)
        self.addCleanup(resolve_patch.stop)
        self.addCleanup(flush_patch.stop)

    def _emitter(self) -> emitter.StatsEmitter:
        stats_emitter = emitter.StatsEmitter.__new__(emitter.StatsEmitter)
        stats_emitter.skipped_detections = EpisodeTracker(SKIPPED_DETECTIONS_PCT)
        stats_emitter.dropped_frames = EpisodeTracker(DROPPED_FRAMES_PCT)
        stats_emitter.ffmpeg_cpu = EpisodeTracker(emitter.FFMPEG_HIGH_CPU_PCT)
        stats_emitter.detect_cpu = EpisodeTracker(emitter.DETECT_HIGH_CPU_PCT)
        stats_emitter.offline = EpisodeTracker(1, emitter.OFFLINE_HOLD_S)
        stats_emitter._online = set()
        stats_emitter.mqtt_offline = EpisodeTracker(1, emitter.OFFLINE_HOLD_S)
        stats_emitter._is_mqtt_fine = True
        stats_emitter._blocked_detectors = set()
        stats_emitter.config = SimpleNamespace(
            cameras={
                name: SimpleNamespace(enabled=True)
                for name in ("front_door", "driveway")
            },
            find_detector_addresses=dict,
        )
        stats_emitter._shm_checked = False
        stats_emitter._shm_params = None
        return stats_emitter

    def _stats(
        self,
        uptime: int,
        pct: float,
        ffmpeg_cpu: str = "5.0",
        detect_cpu: str = "5.0",
        dropped: dict[str, float] | None = None,
    ) -> dict:
        cameras = {
            "front_door": {
                "camera_fps": 5.0,
                "skipped_pct": pct,
                "dropped_pct": 0.0,
                "ffmpeg_pid": 10,
                "pid": 11,
            }
        }

        for camera, dropped_pct in (dropped or {}).items():
            cameras.setdefault(camera, {"camera_fps": 5.0, "skipped_pct": 0.0})
            cameras[camera]["dropped_pct"] = dropped_pct

        return {
            "service": {
                "uptime": uptime,
                "storage": {"/dev/shm": {}},
                "mqtt_connected": None,
            },
            "cameras": cameras,
            "cpu_usages": {
                "10": {"cpu_average": ffmpeg_cpu},
                "11": {"cpu_average": detect_cpu},
            },
        }

    def test_qualified_camera_raises_a_notice(self):
        stats_emitter = self._emitter()

        stats_emitter._update_notices(self._stats(300, 12.5), 0.0)
        stats_emitter._update_notices(self._stats(360, 12.5), 60.0)

        self.raise_notice.assert_called_once_with(
            "skipped_detections", scope="front_door", params={"pct": 12.5}
        )

    def test_high_cpu_raises_a_notice_per_process(self):
        stats_emitter = self._emitter()

        for uptime, now in ((300, 0.0), (360, 60.0)):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, ffmpeg_cpu="25.0", detect_cpu="45.0"), now
            )

        self.assertEqual(
            self.raise_notice.call_args_list,
            [
                call("ffmpeg_high_cpu", scope="front_door", params={"cpu": 25.0}),
                call("detect_high_cpu", scope="front_door", params={"cpu": 45.0}),
            ],
        )

    def test_cpu_below_each_threshold_raises_nothing(self):
        stats_emitter = self._emitter()

        for uptime, now in ((300, 0.0), (360, 60.0)):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, ffmpeg_cpu="19.0", detect_cpu="39.0"), now
            )

        self.raise_notice.assert_not_called()

    def test_missing_cpu_stats_raise_nothing(self):
        stats_emitter = self._emitter()

        for uptime, now in ((300, 0.0), (360, 60.0)):
            stats = self._stats(uptime, 0.0)
            del stats["cpu_usages"]
            stats_emitter._update_notices(stats, now)

        self.raise_notice.assert_not_called()
        self.assertEqual(self.flush_notices.call_count, 2)

    def test_startup_window_is_ignored(self):
        stats_emitter = self._emitter()

        stats_emitter._update_notices(self._stats(30, 50.0), 0.0)
        stats_emitter._update_notices(self._stats(90, 50.0), 60.0)

        self.raise_notice.assert_not_called()

    def test_dropped_frames_raise_one_system_notice(self):
        stats_emitter = self._emitter()
        dropped = {"front_door": 12.0, "driveway": 8.0}

        for uptime, now in ((300, 0.0), (360, 60.0)):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, dropped=dropped), now
            )

        self.raise_notice.assert_called_once_with("object_processing_behind")

    def test_staggered_cameras_raise_one_notice(self):
        stats_emitter = self._emitter()

        for uptime, now, dropped in (
            (300, 0.0, {"front_door": 12.0}),
            (330, 30.0, {"front_door": 12.0, "driveway": 8.0}),
            (360, 60.0, {"front_door": 12.0, "driveway": 8.0}),
            (390, 90.0, {"front_door": 12.0, "driveway": 8.0}),
        ):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, dropped=dropped), now
            )

        self.raise_notice.assert_called_once_with("object_processing_behind")

    def test_drops_passing_between_cameras_raise_the_notice(self):
        stats_emitter = self._emitter()

        for uptime, now, dropped in (
            (300, 0.0, {"front_door": 12.0, "driveway": 0.0}),
            (330, 30.0, {"front_door": 0.0, "driveway": 8.0}),
            (360, 60.0, {"front_door": 0.0, "driveway": 8.0}),
        ):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, dropped=dropped), now
            )

        self.raise_notice.assert_called_once_with("object_processing_behind")

    def test_drops_return_after_recovery_raise_again(self):
        stats_emitter = self._emitter()

        for uptime, now, pct in (
            (300, 0.0, 12.0),
            (360, 60.0, 12.0),
            (390, 90.0, 0.0),
            (420, 120.0, 12.0),
            (480, 180.0, 12.0),
        ):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, dropped={"front_door": pct}), now
            )

        self.assertEqual(self.raise_notice.call_count, 2)

    def test_dropped_frames_during_startup_raise_nothing(self):
        stats_emitter = self._emitter()

        for uptime, now in ((30, 0.0), (90, 60.0)):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, dropped={"front_door": 50.0}), now
            )

        self.raise_notice.assert_not_called()

    def test_brief_dropped_frames_raise_nothing(self):
        stats_emitter = self._emitter()

        for uptime, now, pct in ((300, 0.0, 12.0), (330, 30.0, 0.0), (360, 60.0, 12.0)):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, dropped={"front_door": pct}), now
            )

        self.raise_notice.assert_not_called()

    def test_replay_camera_dropped_frames_raise_nothing(self):
        stats_emitter = self._emitter()
        dropped = {f"{REPLAY_CAMERA_PREFIX}front_door": 50.0}

        for uptime, now in ((300, 0.0), (360, 60.0)):
            stats_emitter._update_notices(
                self._stats(uptime, 0.0, dropped=dropped), now
            )

        self.raise_notice.assert_not_called()

    def test_dropped_frames_kind_is_registered(self):
        self.assertIn("object_processing_behind", NOTICE_KINDS)

    def test_every_tick_flushes_held_repeats(self):
        self._emitter()._update_notices(self._stats(30, 0.0), 0.0)

        self.flush_notices.assert_called_once_with()

    def _run_for(
        self,
        stats_emitter: emitter.StatsEmitter,
        seconds: int,
        fps: float,
        start: float = 0.0,
    ) -> float:
        """Let time pass while the camera has so many frames per second."""
        for now in range(0, seconds + 1, 15):
            stats = self._stats(300, 0.0)
            stats["cameras"]["front_door"]["camera_fps"] = fps
            stats_emitter._update_notices(stats, start + now)

        return start + seconds + 15

    def _get_resolved(self) -> list[str]:
        """Get the cameras that aren't offline any more."""
        calls = [one.args for one in self.resolve_notice.call_args_list]
        return [args[1] for args in calls if args[0] == "camera_offline"]

    def test_offline_camera_raises_a_notice(self):
        stats_emitter = self._emitter()

        now = self._run_for(stats_emitter, 105, fps=0)
        self.raise_notice.assert_not_called()

        self._run_for(stats_emitter, 60, fps=0, start=now)
        self.raise_notice.assert_called_once_with(
            "camera_offline", scope="front_door", params={"camera": "front_door"}
        )

    def test_a_camera_that_is_back_resolves_it(self):
        stats_emitter = self._emitter()
        now = self._run_for(stats_emitter, 180, fps=0)
        self.assertEqual(self._get_resolved(), [])

        now = self._run_for(stats_emitter, 30, fps=5, start=now)
        self.assertEqual(self._get_resolved(), ["front_door"])

        # and so on
        self._run_for(stats_emitter, 180, fps=0, start=now)
        self.assertEqual(self.raise_notice.call_count, 2)

    def test_one_from_the_last_run_is_resolved(self):
        self._run_for(self._emitter(), 0, fps=5)

        self.assertEqual(self._get_resolved(), ["front_door"])

    def test_a_camera_that_is_switched_off_has_no_problem(self):
        stats_emitter = self._emitter()
        now = self._run_for(stats_emitter, 180, fps=0)
        stats_emitter.config.cameras["front_door"].enabled = False

        self._run_for(stats_emitter, 180, fps=0, start=now)

        self.raise_notice.assert_called_once()
        self.assertEqual(self._get_resolved(), ["front_door"])


KIND = "mqtt_offline"


class TestMqttNotice(unittest.TestCase):
    """The notice about a broker that can't be reached."""

    def setUp(self):
        for name in ("InterProcessRequestor", "HardwareStats", "LoadStats"):
            patcher = patch.object(emitter, name)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.log = Mock()

        for name in ("raise_notice", "resolve_notice"):
            patcher = patch.object(emitter, name, getattr(self.log, name))
            patcher.start()
            self.addCleanup(patcher.stop)

        self.emitter = emitter.StatsEmitter(MagicMock(), MagicMock(), MagicMock())
        self.now = 0.0

    def run_for(self, seconds: int, is_connected: bool | None) -> None:
        """Let time pass while there's a connection, or none."""
        for _ in range(0, seconds, 15):
            self.emitter._update_mqtt_notice(is_connected, self.now)
            self.now += 15

    def get_changes(self) -> list[str]:
        return [name for name, args, _ in self.log.mock_calls if args == (KIND,)]

    def test_a_short_break_is_no_problem(self):
        self.run_for(120, is_connected=False)

        self.assertEqual(self.get_changes(), [])

    def test_a_broker_that_is_gone_is_told_once(self):
        self.run_for(600, is_connected=False)

        self.assertEqual(self.get_changes(), ["raise_notice"])

    def test_it_is_solved_once_it_is_back(self):
        self.run_for(300, is_connected=False)
        self.run_for(300, is_connected=True)
        self.run_for(300, is_connected=False)

        self.assertEqual(
            self.get_changes(), ["raise_notice", "resolve_notice", "raise_notice"]
        )

    def test_one_from_the_last_run_is_resolved(self):
        self.run_for(300, is_connected=True)

        self.assertEqual(self.get_changes(), ["resolve_notice"])

    def test_nobody_misses_a_broker_without_mqtt(self):
        self.run_for(600, is_connected=None)

        self.assertEqual(self.get_changes(), ["resolve_notice"])

    def test_the_kind_is_registered(self):
        self.assertIn(KIND, NOTICE_KINDS)
