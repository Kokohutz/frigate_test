"""Tests for per stream recording health tracking in the camera watchdog."""

import inspect
import os
import subprocess as sp
import time
import unittest
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, PropertyMock, call, patch

from frigate.camera.resting import MAX_COVERED_INTERVAL, RestNotes
from frigate.config import FrigateConfig
from frigate.const import STREAM_TYPE_MAIN, STREAM_TYPE_SUB
from frigate.video.ffmpeg import (
    MAX_CHIP_FAILURES,
    MAX_EMPTY_RUNS,
    RECORD_GRACE_SECONDS,
    CameraCaptureRunner,
    CameraWatchdog,
    DetectLogPipe,
)


def build_watchdog(
    sub_enabled: bool = True,
    output_args: dict | None = None,
    inputs: list[dict] | None = None,
) -> CameraWatchdog:
    config = FrigateConfig(
        **{
            "mqtt": {"host": "mqtt"},
            "cameras": {
                "front_door": {
                    "ffmpeg": {
                        "output_args": output_args or {},
                        "inputs": inputs
                        or [
                            {
                                "path": "rtsp://10.0.0.1:554/video",
                                "roles": ["record"],
                            },
                            {
                                "path": "rtsp://10.0.0.1:554/video2",
                                "roles": ["detect", "record_sub"],
                            },
                        ],
                    },
                    "record": {
                        "enabled": True,
                        "sub": {"enabled": sub_enabled},
                    },
                }
            },
        }
    )
    camera_config = config.cameras["front_door"]

    with (
        patch("frigate.video.ffmpeg.DetectLogPipe"),
        patch("frigate.video.ffmpeg.InterProcessRequestor"),
        patch("frigate.video.ffmpeg.RecordingsDataSubscriber"),
        patch("frigate.video.ffmpeg.CameraConfigUpdateSubscriber"),
    ):
        watchdog = CameraWatchdog(
            camera_config,
            1,
            MagicMock(),
            MagicMock(),
            MagicMock(),
            MagicMock(),
            MagicMock(),
            MagicMock(),
            MagicMock(),
            MagicMock(),
        )

    return watchdog


class TestCameraWatchdogReset(unittest.TestCase):
    def _build_resettable_watchdog(self) -> CameraWatchdog:
        watchdog = build_watchdog()
        watchdog.ffmpeg_detect_process = MagicMock()
        watchdog.capture_thread = MagicMock()
        watchdog.capture_thread.is_alive.return_value = False
        watchdog.start_ffmpeg_detect = MagicMock()
        return watchdog

    def test_reset_does_not_buffer_raw_frames(self):
        watchdog = self._build_resettable_watchdog()
        process = watchdog.ffmpeg_detect_process

        watchdog.reset_capture_thread()

        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=30)
        process.communicate.assert_not_called()
        watchdog.start_ffmpeg_detect.assert_called_once()

    def test_timed_out_reset_kills_and_reaps_without_reading_stdout(self):
        watchdog = self._build_resettable_watchdog()
        process = watchdog.ffmpeg_detect_process
        process.wait.side_effect = [sp.TimeoutExpired("ffmpeg", 30), 0]

        watchdog.reset_capture_thread()

        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_args_list, [call(timeout=30), call()])
        process.communicate.assert_not_called()
        watchdog.start_ffmpeg_detect.assert_called_once()


class TestCameraWatchdogDecoding(unittest.TestCase):
    """Who decodes the stream, the capture process or ffmpeg."""

    def setUp(self) -> None:
        self.watchdog = build_watchdog()
        self.watchdog.notes = MagicMock()
        patches = [
            patch("frigate.video.ffmpeg.can_decode", return_value=True),
            patch("frigate.video.ffmpeg.start_or_restart_ffmpeg"),
            patch("frigate.video.ffmpeg.CameraCaptureRunner"),
            patch.object(
                type(self.watchdog.config),
                "can_rest",
                new_callable=PropertyMock,
                return_value=True,
            ),
            patch.object(
                type(self.watchdog.config),
                "compressed_detect_cmd",
                new_callable=PropertyMock,
                return_value=["compressed"],
            ),
            patch.object(
                type(self.watchdog.config),
                "has_video_chip",
                new_callable=PropertyMock,
                return_value=True,
            ),
        ]
        mocks = [patcher.start() for patcher in patches]
        self.start_ffmpeg, self.runner, self.can_rest = mocks[1:4]
        self.addCleanup(patch.stopall)

    def _run(
        self, had_pictures: bool, seconds: float = 1000, is_too_much: bool = False
    ) -> bool:
        """Let ffmpeg run for a while, and tell whether it only passed the stream on."""
        self.watchdog.start_ffmpeg_detect()
        decodes_stream = self.watchdog.decodes_stream
        # the capture thread only gives up what it decodes
        is_too_much &= decodes_stream
        self.watchdog.capture_thread.gave_up = is_too_much
        self.watchdog.capture_thread.is_too_much = is_too_much
        self.watchdog.capture_thread.had_pictures = had_pictures
        self.watchdog.capture_thread.started_at = time.time() - seconds
        self.outdated = self.watchdog._is_decoder_outdated()
        return decodes_stream

    def _runner_option(self, name: str) -> Any:
        """What the capture thread was told."""
        return (
            inspect.signature(CameraCaptureRunner)
            .bind(*self.runner.call_args.args, **self.runner.call_args.kwargs)
            .arguments[name]
        )

    def test_compressed_stream_is_not_held_back(self) -> None:
        self.watchdog.start_ffmpeg_detect()

        command, _, _, chunk_size = self.start_ffmpeg.call_args.args
        self.assertEqual(command, ["compressed"])
        self.assertEqual(chunk_size, 0)
        self.assertIs(self._runner_option("notes"), self.watchdog.notes)
        self.assertIs(self._runner_option("decodes_stream"), True)

    def test_ffmpeg_decodes_for_a_camera_that_can_not_rest(self) -> None:
        self.can_rest.return_value = False
        self.watchdog.start_ffmpeg_detect()

        command, _, _, chunk_size = self.start_ffmpeg.call_args.args
        self.assertNotEqual(command, ["compressed"])
        self.assertEqual(chunk_size, self.watchdog.frame_size)
        # the notes say when there's too little time for all pictures, too
        self.assertIs(self._runner_option("notes"), self.watchdog.notes)
        self.assertIs(self._runner_option("decodes_stream"), False)

    def test_nothing_changes_while_there_are_pictures(self) -> None:
        for _ in range(10):
            self.assertTrue(self._run(True))
            self.assertFalse(self.outdated)

    def test_ffmpeg_gets_a_try_when_there_are_no_pictures(self) -> None:
        # so a camera that is off gets on the usual way most of the time
        runs = [self._run(False) for _ in range(9)]

        self.assertEqual(runs, ([True] * MAX_EMPTY_RUNS + [False]) * 2 + [True])
        self.assertFalse(self.watchdog.decoding_failed)

    def test_camera_that_came_back_during_a_try_can_rest_again(self) -> None:
        for _ in range(3):
            self.assertTrue(all(self._run(False) for _ in range(MAX_EMPTY_RUNS)))
            self.assertFalse(self._run(True))
            self.assertTrue(self.outdated)
            self.assertTrue(self._run(True))
            self.assertFalse(self.outdated)

        self.assertFalse(self.watchdog.decoding_failed)

    def test_ffmpeg_takes_over_if_only_that_works(self) -> None:
        for is_first in (True, False):
            self.assertTrue(all(self._run(False) for _ in range(MAX_EMPTY_RUNS)))
            self.assertFalse(self._run(True))
            self.assertEqual(self.outdated, is_first)

        self.assertTrue(self.watchdog.decoding_failed)
        self.assertFalse(self._run(True))
        self.assertFalse(self.outdated)

    def test_ffmpeg_takes_over_from_a_capture_thread_that_gave_up(self) -> None:
        self.assertTrue(self._run(True))
        self.watchdog.capture_thread.gave_up = True
        self.watchdog.capture_thread.is_too_much = False

        self.assertTrue(self.watchdog._is_decoder_outdated())
        self.assertFalse(self._run(True))
        self.assertFalse(self.outdated)
        self.assertEqual(
            (self.watchdog.notes.unfit, self.watchdog.notes.on_chip), (True, False)
        )

    def test_what_is_too_much_goes_to_the_graphics_chip(self) -> None:
        self.assertTrue(self._run(True, 3, is_too_much=True))
        self.assertTrue(self.outdated)
        self.assertFalse(self.watchdog.notes.on_chip)

        # and stays there
        for _ in range(3):
            self.assertFalse(self._run(True))
            self.assertFalse(self.outdated)

        self.assertEqual(
            (self.watchdog.notes.unfit, self.watchdog.notes.on_chip), (False, True)
        )
        self.assertNotEqual(self.start_ffmpeg.call_args.args[0], ["compressed"])

    def test_comes_back_if_the_graphics_chip_has_no_pictures(self) -> None:
        for has_chip in [True] * MAX_CHIP_FAILURES:
            self.assertTrue(self._run(True, 3, is_too_much=True))
            self.assertIs(self._runner_option("has_chip"), has_chip)
            self.assertFalse(self._run(False, 1))

        # it isn't asked again
        with self.assertLogs("watchdog.front_door", "WARNING"):
            self.assertTrue(self._run(True))

        self.assertIs(self._runner_option("has_chip"), False)
        self.assertFalse(self.watchdog.notes.on_chip)
        self.assertFalse(self.outdated)

    def test_does_not_wait_for_a_graphics_chip_that_does_not_work(self) -> None:
        for is_alive, had_pictures, failures in (
            # it may take a moment to connect to the camera
            (True, False, 0),
            # it has nothing to do with the chip if that has worked by then
            (False, True, 0),
            (False, False, 1),
        ):
            with self.subTest(is_alive=is_alive, had_pictures=had_pictures):
                self.watchdog.ffmpeg_detect_process = MagicMock()
                self.watchdog.needs_chip = True
                self.watchdog.capture_thread = MagicMock(
                    gave_up=False,
                    is_too_much=False,
                    had_pictures=had_pictures,
                    is_alive=lambda is_alive=is_alive: is_alive,
                )

                self.assertIs(self.watchdog._is_decoder_outdated(), failures > 0)
                self.assertEqual(self.watchdog.chip_failures, failures)

    def test_a_camera_that_was_off_can_go_back_to_the_graphics_chip(self) -> None:
        self.assertTrue(self._run(True, 3, is_too_much=True))

        for _ in range(3 * MAX_CHIP_FAILURES):
            # it goes off just then, and has pictures the next time
            self.assertFalse(self._run(False))
            self.assertTrue(self._run(True, 3, is_too_much=True))
            self.assertIs(self._runner_option("has_chip"), True)
            self.assertFalse(self._run(True))

    def test_other_settings_for_ffmpeg_are_a_new_chance(self) -> None:
        self.watchdog.needs_chip = True
        self.watchdog.decoding_failed = True
        self.watchdog.chip_failures = MAX_CHIP_FAILURES
        self.watchdog.stop_event.wait.side_effect = [True, False, True]
        self.watchdog.config.enabled = False

        with patch.object(
            self.watchdog, "_check_config_updates", return_value={"ffmpeg": []}
        ):
            self.watchdog.run()

        self.assertTrue(self.watchdog._can_decode_stream())
        self.assertEqual(self.watchdog.chip_failures, 0)

    def test_does_not_wait_with_what_is_known(self) -> None:
        # for as long as it takes to connect to the camera, unless it's clear before
        # that somebody else has to decode it
        for gave_up, seconds in ((True, 1), (False, 10)):
            with (
                self.subTest(gave_up=gave_up),
                patch("frigate.video.ffmpeg.time") as mock_time,
            ):
                clock = [0.0]
                mock_time.monotonic.side_effect = lambda: clock[0]
                self.watchdog.capture_thread = MagicMock(gave_up=gave_up)
                self.watchdog.stop_event.wait.side_effect = lambda seconds: (
                    clock.__setitem__(0, clock[0] + seconds)
                )

                self.watchdog._wait_for_start()

                self.assertEqual(clock[0], seconds)

    def test_only_unplanned_restarts_count_as_reconnects(self) -> None:
        self.watchdog.ffmpeg_detect_process = MagicMock()
        self.watchdog.reconnects = MagicMock(value=0)

        with patch.object(self.watchdog, "start_ffmpeg_detect"):
            self.watchdog.reset_capture_thread(is_planned=True)
            self.assertEqual(self.watchdog.reconnects.value, 0)
            self.watchdog.reset_capture_thread()
            self.assertEqual(self.watchdog.reconnects.value, 1)

    def test_switching_resting_on_or_off_takes_a_restart(self) -> None:
        self.assertTrue(self._run(True))
        self.can_rest.return_value = False
        self.assertTrue(self.watchdog._is_decoder_outdated())

        self.assertFalse(self._run(True))
        self.can_rest.return_value = True
        self.assertTrue(self.watchdog._is_decoder_outdated())


class TestCameraWatchdogStop(unittest.TestCase):
    def _build_stopping_watchdog(self, capture_reading: bool) -> CameraWatchdog:
        watchdog = build_watchdog()
        watchdog.ffmpeg_detect_process = MagicMock()
        watchdog.capture_thread = MagicMock()
        watchdog.capture_thread.is_alive.return_value = capture_reading
        watchdog.capture_thread.is_reading = capture_reading
        return watchdog

    def test_live_capture_thread_terminates_without_reading_stdout(self):
        watchdog = self._build_stopping_watchdog(capture_reading=True)
        process = watchdog.ffmpeg_detect_process

        with patch("frigate.video.ffmpeg.stop_ffmpeg") as stop_ffmpeg:
            watchdog.stop_all_ffmpeg()

        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=30)
        process.kill.assert_not_called()
        process.communicate.assert_not_called()
        stop_ffmpeg.assert_not_called()
        self.assertIsNone(watchdog.ffmpeg_detect_process)

    def test_live_capture_thread_kills_ffmpeg_that_ignores_sigterm(self):
        watchdog = self._build_stopping_watchdog(capture_reading=True)
        process = watchdog.ffmpeg_detect_process
        process.wait.side_effect = [sp.TimeoutExpired("ffmpeg", 30), 0]

        watchdog.stop_all_ffmpeg()

        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_args_list, [call(timeout=30), call()])
        process.communicate.assert_not_called()

    def test_joined_capture_thread_uses_stop_ffmpeg(self):
        watchdog = self._build_stopping_watchdog(capture_reading=False)
        process = watchdog.ffmpeg_detect_process
        watchdog.capture_thread.is_alive.side_effect = [True, False]

        with patch("frigate.video.ffmpeg.stop_ffmpeg") as stop_ffmpeg:
            watchdog.stop_all_ffmpeg()

        stop_ffmpeg.assert_called_once_with(process, watchdog.logger)
        process.terminate.assert_not_called()
        self.assertIsNone(watchdog.ffmpeg_detect_process)


class TestCameraWatchdogStreamHealth(unittest.TestCase):
    def _build_watchdog(
        self, sub_enabled: bool = True, output_args: dict | None = None
    ) -> CameraWatchdog:
        return build_watchdog(sub_enabled, output_args)

    def test_stale_sub_does_not_mark_main_stale(self):
        watchdog = self._build_watchdog()
        now = datetime.now().astimezone(UTC)
        stale = (now - timedelta(hours=1)).timestamp()

        watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = now.timestamp()
        watchdog.latest_valid_segment_time[STREAM_TYPE_MAIN] = now.timestamp()
        watchdog.latest_cache_segment_time[STREAM_TYPE_SUB] = stale
        watchdog.latest_valid_segment_time[STREAM_TYPE_SUB] = stale

        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, now) is None
        assert watchdog._stream_staleness(STREAM_TYPE_SUB, now) is not None

    def test_stale_main_does_not_mark_sub_stale(self):
        watchdog = self._build_watchdog()
        now = datetime.now().astimezone(UTC)
        stale = (now - timedelta(hours=1)).timestamp()

        watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = stale
        watchdog.latest_valid_segment_time[STREAM_TYPE_MAIN] = stale
        watchdog.latest_cache_segment_time[STREAM_TYPE_SUB] = now.timestamp()
        watchdog.latest_valid_segment_time[STREAM_TYPE_SUB] = now.timestamp()

        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, now) is not None
        assert watchdog._stream_staleness(STREAM_TYPE_SUB, now) is None

    def test_grace_period_suppresses_staleness(self):
        watchdog = self._build_watchdog()
        now = datetime.now().astimezone(UTC)
        watchdog.record_enable_time = now - timedelta(seconds=10)
        watchdog.latest_cache_segment_time[STREAM_TYPE_SUB] = (
            now - timedelta(hours=1)
        ).timestamp()

        assert watchdog._stream_staleness(STREAM_TYPE_SUB, now) is None

    def test_status_goes_to_the_matching_role_topic(self):
        watchdog = self._build_watchdog()

        watchdog.record_status[STREAM_TYPE_MAIN].send("online", 100.0)
        watchdog.record_status[STREAM_TYPE_SUB].send("offline", 100.0)

        watchdog.requestor.send_data.assert_any_call(
            "front_door/status/record", "online"
        )
        watchdog.requestor.send_data.assert_any_call(
            "front_door/status/record_sub", "offline"
        )

    def test_status_is_cached_per_stream(self):
        watchdog = self._build_watchdog()

        watchdog.record_status[STREAM_TYPE_MAIN].send("online", 100.0)
        watchdog.record_status[STREAM_TYPE_SUB].send("online", 100.0)
        watchdog.record_status[STREAM_TYPE_MAIN].send("online", 100.0)

        assert watchdog.requestor.send_data.call_count == 2

    def test_recorded_streams_follows_config(self):
        watchdog = self._build_watchdog()
        assert watchdog._recorded_streams(["record"]) == [STREAM_TYPE_MAIN]
        assert watchdog._recorded_streams(["detect", "record_sub"]) == [STREAM_TYPE_SUB]
        assert watchdog._recorded_streams(["detect"]) == []

        disabled = self._build_watchdog(sub_enabled=False)
        assert disabled._recorded_streams(["detect", "record_sub"]) == []

    def test_restart_grace_suppresses_repeat_staleness(self):
        watchdog = self._build_watchdog()
        now = datetime.now().astimezone(UTC)
        stale = (now - timedelta(hours=1)).timestamp()

        watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = stale
        watchdog.latest_valid_segment_time[STREAM_TYPE_MAIN] = stale
        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, now) is not None

        watchdog._grant_restart_grace([STREAM_TYPE_MAIN], now)

        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, now) is None
        assert (
            watchdog._stream_staleness(STREAM_TYPE_MAIN, now + timedelta(seconds=89))
            is None
        )
        assert (
            watchdog._stream_staleness(STREAM_TYPE_MAIN, now + timedelta(seconds=91))
            is not None
        )

    def test_restart_grace_is_per_stream(self):
        watchdog = self._build_watchdog()
        now = datetime.now().astimezone(UTC)
        stale = (now - timedelta(hours=1)).timestamp()

        for stream_type in (STREAM_TYPE_MAIN, STREAM_TYPE_SUB):
            watchdog.latest_cache_segment_time[stream_type] = stale
            watchdog.latest_valid_segment_time[stream_type] = stale

        watchdog._grant_restart_grace([STREAM_TYPE_MAIN], now)

        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, now) is None
        assert watchdog._stream_staleness(STREAM_TYPE_SUB, now) is not None

    def test_detect_reset_grants_the_shared_sub_stream_grace(self):
        watchdog = self._build_watchdog()
        watchdog.detect_process_record_streams = [STREAM_TYPE_SUB]
        watchdog.ffmpeg_detect_process = MagicMock()
        watchdog.capture_thread = MagicMock()
        watchdog.capture_thread.is_alive.return_value = False
        watchdog.start_ffmpeg_detect = MagicMock()

        now = datetime.now().astimezone(UTC)
        stale = (now - timedelta(hours=1)).timestamp()
        watchdog.latest_cache_segment_time[STREAM_TYPE_SUB] = stale
        watchdog.latest_valid_segment_time[STREAM_TYPE_SUB] = stale
        assert watchdog._stream_staleness(STREAM_TYPE_SUB, now) is not None

        watchdog.reset_capture_thread(terminate=False)

        # the sub check runs later in the same tick against a stale can_restart,
        # so without this grace it would kill the just-restarted process again
        assert (
            watchdog._stream_staleness(STREAM_TYPE_SUB, datetime.now().astimezone(UTC))
            is None
        )

    def test_detect_reset_leaves_sub_alone_when_not_shared(self):
        watchdog = self._build_watchdog()
        watchdog.detect_process_record_streams = []
        watchdog.ffmpeg_detect_process = MagicMock()
        watchdog.capture_thread = MagicMock()
        watchdog.capture_thread.is_alive.return_value = False
        watchdog.start_ffmpeg_detect = MagicMock()

        now = datetime.now().astimezone(UTC)
        stale = (now - timedelta(hours=1)).timestamp()
        watchdog.latest_cache_segment_time[STREAM_TYPE_SUB] = stale
        watchdog.latest_valid_segment_time[STREAM_TYPE_SUB] = stale

        watchdog.reset_capture_thread(terminate=False)

        assert (
            watchdog._stream_staleness(STREAM_TYPE_SUB, datetime.now().astimezone(UTC))
            is not None
        )

    def _after_segments(
        self, *lengths: float, segment_time: int = 10, restart_after: int | None = None
    ) -> str | None:
        """What's wrong after segments with these lengths, in seconds."""
        watchdog = self._build_watchdog(
            output_args={"record": f"-f segment -segment_time {segment_time} -c copy"}
        )
        now = datetime.now().astimezone(UTC)
        start = now.timestamp() - sum(lengths)

        for i in range(len(lengths) + 1):
            if i == restart_after:
                watchdog._grant_restart_grace([STREAM_TYPE_MAIN], now)

            watchdog._note_valid_segment(STREAM_TYPE_MAIN, start + sum(lengths[:i]))

        watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = now.timestamp()
        after_grace = now + timedelta(seconds=RECORD_GRACE_SECONDS)
        return watchdog._stream_staleness(STREAM_TYPE_MAIN, after_grace)

    def test_many_short_segments_in_a_row_need_a_restart(self):
        for name, lengths, options, is_bad in (
            ("a camera whose clock jumped", [10, 10, *[1] * 5], {}, True),
            ("fewer of them", [10, 10, *[1] * 4], {}, False),
            ("a longer one in between", [10, 1, 1, 1, 10, 1, 1, 1], {}, False),
            ("slightly short ones", [10, 10, *[6] * 9], {}, False),
            ("other lengths in the config", [60] + [6] * 5, {"segment_time": 60}, True),
            # a restart is no use for these
            ("a camera that has always done it", [1] * 60, {}, False),
            ("still short afterwards", [10] + [1] * 60, {"restart_after": 6}, False),
            (
                "another jump afterwards",
                [10, *[1] * 5, 3, 10, 10, *[1] * 5],
                {"restart_after": 7},
                True,
            ),
        ):
            with self.subTest(name):
                reason = self._after_segments(*lengths, **options)
                assert (reason is not None) is is_bad, reason

    def test_stale_threshold_follows_each_stream_segment_time(self):
        watchdog = self._build_watchdog(
            output_args={
                "record": "-f segment -segment_time 10 -c copy",
                "record_sub": "-f segment -segment_time 60 -c copy",
            }
        )

        assert watchdog.record_stale_threshold[STREAM_TYPE_MAIN] == 120
        assert watchdog.record_stale_threshold[STREAM_TYPE_SUB] == 150


class TestDetectLogPipe(unittest.TestCase):
    def _log(self, *lines: str) -> DetectLogPipe:
        pipe = DetectLogPipe("test.detect")
        os.write(pipe.fileno(), "".join(f"{line}\n" for line in lines).encode())
        pipe.close()
        pipe.join(timeout=5)
        return pipe

    def test_clock_jump_is_noticed_and_readable(self):
        # ffmpeg names the source of a line from version 8 on, and the level on request
        for line in (
            "25841.200000",
            "[Eval @ 0x7f440f3888a0] 25841.200000",
            "[Eval @ 0x7f11cf1f88a0] [error] 25841.200000",
        ):
            with self.subTest(line=line):
                pipe = self._log("first", line)

                self.assertTrue(pipe.clock_jumped)
                self.assertEqual(
                    list(pipe.deque),
                    ["first", "The clock of the stream jumped by 25841 seconds"],
                )

    def test_other_lines_are_kept_as_they_are(self):
        lines = [
            "[segment @ 0x55] Timestamps are unset in a packet for stream 0.",
            "DTS 2869027521, next:9472000 st:1 invalid dropping",
            "frame= 100 fps=5.0",
            "nan",
        ]
        pipe = self._log(*lines)

        self.assertFalse(pipe.clock_jumped)
        self.assertEqual(list(pipe.deque), lines)


class WatchdogLoopTest(unittest.TestCase):
    def _run_one_tick(
        self,
        watchdog: CameraWatchdog,
        clock_jumped: bool = False,
        segments: tuple[str, ...] = (),
    ) -> None:
        """Run a single watchdog loop iteration with ffmpeg mocked out."""
        now = datetime.now().timestamp()
        watchdog.segment_subscriber.check_for_update.side_effect = [
            (f"recordings/{kind}", ("front_door", STREAM_TYPE_MAIN, now, "a.mp4"))
            for kind in segments
        ] + [(None, None)]
        watchdog.camera_fps.value = 0
        watchdog.reset_capture_thread = MagicMock()
        ticks = iter([False, True])
        runner = MagicMock(gave_up=False)

        def wait(_timeout):
            # skip the startup grace so staleness is evaluated on the first tick
            watchdog.record_enable_time = None
            watchdog.logpipe.clock_jumped |= clock_jumped
            return next(ticks)

        watchdog.stop_event.wait.side_effect = wait
        clock = iter(range(0, 10000, 10))

        with (
            patch("frigate.video.ffmpeg.LogPipe"),
            patch("frigate.video.ffmpeg.start_or_restart_ffmpeg"),
            patch("frigate.video.ffmpeg.CameraCaptureRunner", return_value=runner),
            patch("frigate.video.ffmpeg.time") as mock_time,
            patch.object(watchdog, "_update_enabled_state", return_value=True),
            patch.object(watchdog, "_check_config_updates", return_value={}),
            patch.object(watchdog, "_is_decoder_outdated", return_value=False),
            patch.object(watchdog, "_no_frames_received", return_value=False),
            patch.object(watchdog, "stop_all_ffmpeg"),
        ):
            mock_time.monotonic.side_effect = lambda: next(clock)
            watchdog.run()


class TestCameraWatchdogStalls(WatchdogLoopTest):
    """Whether there was a gap in what detection got."""

    def _count(self, seconds: float, **notes: float) -> int:
        """Count gaps, some time after detection got its last picture."""
        watchdog = build_watchdog(sub_enabled=False)
        watchdog.notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())

        for name, value in notes.items():
            setattr(watchdog.notes, name, value)

        watchdog.detection_frame.value = datetime.now().timestamp() - seconds
        self._run_one_tick(watchdog)
        return watchdog.stalls.value

    def test_a_rest_is_none(self):
        for seconds, notes, expected in (
            (1.5, {}, 0),
            (2.5, {}, 1),
            (2.5, {"resting": 1}, 0),
            (4.0, {"resting": 1}, 1),
        ):
            with self.subTest(seconds=seconds, notes=notes):
                self.assertEqual(self._count(seconds, **notes), expected)

    def test_a_rest_while_somebody_watches_is_none(self):
        """There's a complete picture every 4 seconds, and the device tells later."""
        notes = {"resting": 1, "is_covered": 1, "interval": MAX_COVERED_INTERVAL}

        self.assertEqual(self._count(8.0, **notes), 0)
        self.assertEqual(self._count(12.0, **notes), 1)


class TestCameraWatchdogSharedDetectRecord(WatchdogLoopTest):
    def test_stale_main_recording_on_detect_input_restarts_ffmpeg(self):
        watchdog = build_watchdog(
            sub_enabled=False,
            inputs=[
                {
                    "path": "rtsp://10.0.0.1:554/video",
                    "roles": ["detect", "record"],
                }
            ],
        )
        stale = (datetime.now().astimezone(UTC) - timedelta(hours=1)).timestamp()
        watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = stale
        watchdog.latest_valid_segment_time[STREAM_TYPE_MAIN] = stale

        self._run_one_tick(watchdog)

        watchdog.reset_capture_thread.assert_called_once()

    def test_healthy_main_recording_on_detect_input_does_not_restart(self):
        watchdog = build_watchdog(
            sub_enabled=False,
            inputs=[
                {
                    "path": "rtsp://10.0.0.1:554/video",
                    "roles": ["detect", "record"],
                }
            ],
        )
        now = datetime.now().astimezone(UTC).timestamp()
        watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = now
        watchdog.latest_valid_segment_time[STREAM_TYPE_MAIN] = now

        self._run_one_tick(watchdog)

        watchdog.reset_capture_thread.assert_not_called()

    def test_clock_jump_restarts_ffmpeg_only_when_it_records(self):
        for roles, restarts in ((["detect", "record"], 1), (["detect"], 0)):
            with self.subTest(roles=roles):
                inputs = [{"path": "rtsp://10.0.0.1:554/video", "roles": roles}]
                if "record" not in roles:
                    inputs.append(
                        {"path": "rtsp://10.0.0.1:554/main", "roles": ["record"]}
                    )
                watchdog = build_watchdog(sub_enabled=False, inputs=inputs)
                now = datetime.now().astimezone(UTC).timestamp()
                watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = now
                watchdog.latest_valid_segment_time[STREAM_TYPE_MAIN] = now

                self._run_one_tick(watchdog, clock_jumped=True)

                self.assertEqual(watchdog.reset_capture_thread.call_count, restarts)

    def test_invalid_segments_in_a_row_restart_ffmpeg(self):
        for segments, restarts in (
            (("invalid", "invalid", "invalid"), 1),
            (("invalid", "invalid"), 0),
            (("invalid", "invalid", "valid", "invalid"), 0),
        ):
            with self.subTest(segments=segments):
                watchdog = build_watchdog(
                    sub_enabled=False,
                    inputs=[
                        {
                            "path": "rtsp://10.0.0.1:554/video",
                            "roles": ["detect", "record"],
                        }
                    ],
                )

                self._run_one_tick(watchdog, segments=segments)

                self.assertEqual(watchdog.reset_capture_thread.call_count, restarts)

    def test_stream_without_segments_goes_stale_after_threshold(self):
        watchdog = build_watchdog(sub_enabled=False)
        now = datetime.now().astimezone(UTC)

        # first check after grace starts the clock
        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, now) is None

        later = now + timedelta(
            seconds=watchdog.record_stale_threshold[STREAM_TYPE_MAIN] + 1
        )
        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, later) is not None

    def test_restart_grace_restarts_the_no_segment_clock(self):
        watchdog = build_watchdog(sub_enabled=False)
        now = datetime.now().astimezone(UTC)
        watchdog._stream_staleness(STREAM_TYPE_MAIN, now)

        threshold = watchdog.record_stale_threshold[STREAM_TYPE_MAIN]
        restart = now + timedelta(seconds=threshold + 1)
        watchdog._grant_restart_grace([STREAM_TYPE_MAIN], restart)

        after_grace = restart + timedelta(seconds=RECORD_GRACE_SECONDS + 1)
        assert watchdog._stream_staleness(STREAM_TYPE_MAIN, after_grace) is None

    def test_record_toggled_on_at_runtime_gets_grace(self):
        watchdog = build_watchdog(
            sub_enabled=False,
            inputs=[
                {
                    "path": "rtsp://10.0.0.1:554/video",
                    "roles": ["detect", "record"],
                }
            ],
        )
        now = datetime.now().astimezone(UTC)
        # while recording is off, segments are written but none are valid
        watchdog.latest_cache_segment_time[STREAM_TYPE_MAIN] = now.timestamp()
        watchdog.latest_valid_segment_time[STREAM_TYPE_MAIN] = (
            now - timedelta(hours=1)
        ).timestamp()

        watchdog.segment_subscriber.check_for_update.return_value = (None, None)
        watchdog.camera_fps.value = 0
        watchdog.reset_capture_thread = MagicMock()
        record_enabled = iter([False, True])
        ticks = iter([False, False, True])
        runner = MagicMock(gave_up=False)

        def wait(_timeout):
            tick = next(ticks)

            if not tick:
                watchdog.record_enable_time = None
                watchdog.config.record.enabled = next(record_enabled)

            return tick

        watchdog.stop_event.wait.side_effect = wait
        clock = iter(range(0, 10000, 10))

        with (
            patch("frigate.video.ffmpeg.start_or_restart_ffmpeg"),
            patch("frigate.video.ffmpeg.CameraCaptureRunner", return_value=runner),
            patch("frigate.video.ffmpeg.time") as mock_time,
            patch.object(watchdog, "_update_enabled_state", return_value=True),
            patch.object(watchdog, "_check_config_updates", return_value={}),
            patch.object(watchdog, "_no_frames_received", return_value=False),
            patch.object(watchdog, "stop_all_ffmpeg"),
        ):
            mock_time.monotonic.side_effect = lambda: next(clock)
            watchdog.run()

        watchdog.reset_capture_thread.assert_not_called()
