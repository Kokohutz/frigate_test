import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import DEFAULT, AsyncMock, MagicMock, patch

from peewee import SqliteDatabase

# Mock complex imports before importing maintainer, saving originals so we can
# restore them after import and avoid polluting sys.modules for other tests.
_MOCKED_MODULES = [
    "frigate.comms.inter_process",
    "frigate.comms.detections_updater",
    "frigate.comms.recordings_updater",
    "frigate.config.camera.updater",
]
# These would keep what they have imported from there, so other tests need new ones
_USING_MOCKS = ["frigate.sounds.recordings", "frigate.sounds.report"]
_originals = {name: sys.modules.get(name) for name in [*_MOCKED_MODULES, *_USING_MOCKS]}
for name in _MOCKED_MODULES:
    sys.modules[name] = MagicMock()

# Now import the class under test
from frigate.config import FrigateConfig, RetainModeEnum  # noqa: E402
from frigate.models import ReviewSegment  # noqa: E402
from frigate.record.maintainer import (  # noqa: E402
    MAX_KNOWN_FORMATS,
    RecordingMaintainer,
    SegmentInfo,
)
from frigate.second_look.keyframes import read_keyframes, read_video  # noqa: E402
from frigate.test.recordings import make_recording  # noqa: E402
from frigate.util.mp4 import Movie, UnreadableMovie  # noqa: E402

# Restore original modules (or remove mock if there was no original)
for name, orig in _originals.items():
    if orig is None:
        sys.modules.pop(name, None)
        # "from package import module" would still find it there
        package, _, module = name.rpartition(".")

        if package in sys.modules:
            vars(sys.modules[package]).pop(module, None)
    else:
        sys.modules[name] = orig


def setUpModule() -> None:
    """Open no sockets, also if another test imported the recorder before this one.

    Python can wait forever when it cleans up sockets that nobody has closed.
    """
    sockets = patch.multiple(
        "frigate.record.maintainer",
        InterProcessRequestor=DEFAULT,
        CameraConfigUpdateSubscriber=DEFAULT,
        DetectionSubscriber=DEFAULT,
        RecordingsDataPublisher=DEFAULT,
        RecordingListener=DEFAULT,
    )
    sockets.start()
    unittest.addModuleCleanup(sockets.stop)


class TestMaintainer(unittest.IsolatedAsyncioTestCase):
    async def test_move_files_survives_bad_filename(self):
        config = MagicMock(spec=FrigateConfig)
        config.cameras = {}
        stop_event = MagicMock()

        maintainer = RecordingMaintainer(config, stop_event)

        # We need to mock end_time_cache to avoid key errors if logic proceeds
        maintainer.end_time_cache = {}

        # Mock filesystem
        # One bad file, one good file
        files = ["bad_filename.mp4", "camera@20210101000000+0000.mp4"]

        with patch("os.listdir", return_value=files):
            with patch("os.path.isfile", return_value=True):
                with patch(
                    "frigate.record.maintainer.psutil.process_iter", return_value=[]
                ):
                    with patch("frigate.record.maintainer.logger.warning") as warn:
                        # Mock validate_and_move_segment to avoid further logic.
                        # The requestor is real when another test imported the
                        # maintainer first, and it would block on a reply.
                        maintainer.validate_and_move_segment = AsyncMock()
                        maintainer.requestor = MagicMock()

                        try:
                            await maintainer.move_files()
                        except ValueError as e:
                            if "not enough values to unpack" in str(e):
                                self.fail("move_files() crashed on bad filename!")
                            raise e
                        except Exception:
                            # Ignore other errors (like DB connection) as we only care about the unpack crash
                            pass

                        # The bad filename is encountered in multiple loops, but should only warn once.
                        matching = [
                            c
                            for c in warn.call_args_list
                            if c.args
                            and isinstance(c.args[0], str)
                            and "Skipping unexpected files in cache" in c.args[0]
                        ]
                        self.assertEqual(
                            1,
                            len(matching),
                            f"Expected a single warning for unexpected files, got {len(matching)}",
                        )

    async def test_ended_review_stays_eligible_through_post_capture(self):
        config = MagicMock(spec=FrigateConfig)
        camera_config = MagicMock()
        camera_config.record.sub.enabled = False
        camera_config.record.event_post_capture = 60
        config.cameras = {"test_cam": camera_config}

        maintainer = RecordingMaintainer(config, MagicMock())
        maintainer.requestor = MagicMock()
        maintainer.recordings_publisher = MagicMock()
        maintainer.validate_and_move_segment = AsyncMock(return_value=None)

        db = SqliteDatabase(":memory:")
        with db.bind_ctx([ReviewSegment]):
            db.create_tables([ReviewSegment])

            # oldest cached segment starts 40s after the review ended
            segment_start = datetime.datetime(
                2026, 10, 19, 13, 1, 40, tzinfo=datetime.UTC
            )
            ReviewSegment.create(
                id="review",
                camera="test_cam",
                start_time=segment_start.timestamp() - 50,
                end_time=segment_start.timestamp() - 40,
                severity="alert",
                thumb_path="",
                data={},
            )

            with tempfile.TemporaryDirectory() as cache_dir:
                name = segment_start.strftime("%Y%m%d%H%M%S%z")
                Path(cache_dir, f"test_cam@{name}.mp4").touch()

                with (
                    patch("frigate.record.maintainer.CACHE_DIR", cache_dir),
                    patch(
                        "frigate.record.maintainer.psutil.process_iter", return_value=[]
                    ),
                ):
                    await maintainer.move_files()

            reviews = maintainer.validate_and_move_segment.call_args.args[1]
            self.assertEqual(
                [segment_start.timestamp() - 40], [r.end_time for r in reviews]
            )

    async def test_drops_quiet_segment_when_only_motion_retention(self):
        # Regression: when motion retention is enabled but a segment has no
        # motion and no review overlaps it, the segment must still be dropped.
        # Otherwise it sits in cache forever, accumulates, and triggers the
        # "Unable to keep up with recording segments in cache" warning every
        # ~10s as the overflow trim in move_files discards the oldest one.
        config = MagicMock(spec=FrigateConfig)

        camera_config = MagicMock()
        camera_config.record.enabled = True
        camera_config.record.continuous.days = 0
        camera_config.record.motion.days = 1
        camera_config.record.event_pre_capture = 5
        config.cameras = {"test_cam": camera_config}

        stop_event = MagicMock()
        maintainer = RecordingMaintainer(config, stop_event)

        now = datetime.datetime.now(datetime.UTC)
        start_time = now - datetime.timedelta(seconds=20)
        end_time = now - datetime.timedelta(seconds=10)
        cache_path = "/tmp/cache/test_cam@20260417150000+0000.mp4"

        maintainer.end_time_cache = {
            cache_path: (end_time, 10.0, None, None, None, None, None, None, None)
        }
        # Single processed frame well past end_time with no motion/objects.
        maintainer.object_recordings_info["test_cam"] = [(now.timestamp(), [], [], [])]
        maintainer.audio_recordings_info["test_cam"] = []

        maintainer.drop_segment = MagicMock()
        maintainer.recordings_publisher = MagicMock()

        result = await maintainer.validate_and_move_segment(
            "test_cam",
            reviews=[],
            recording={
                "start_time": start_time,
                "cache_path": cache_path,
                "stream_type": "main",
            },
        )

        self.assertIsNone(result)
        maintainer.drop_segment.assert_called_once_with(cache_path)

    async def test_counts_what_moved_in_frames_that_were_left_out(self):
        """A camera that rests while somebody watches shows few frames to the recorder."""
        config = FrigateConfig(
            mqtt={"enabled": False},
            cameras={
                "test_cam": {
                    "ffmpeg": {
                        "inputs": [{"path": "rtsp://10.0.0.1", "roles": ["detect"]}]
                    },
                    "detect": {"width": 640, "height": 360, "fps": 5},
                }
            },
        )
        start = datetime.datetime.fromtimestamp(1000, datetime.UTC)
        boxes = [(10 * i, 100, 10 * i + 40, 200) for i in range(9)]

        def tracked(is_real: bool, motionless: int, places: list | None):
            return {
                "false_positive": not is_real,
                "motionless_count": motionless,
                "passed": None
                if places is None
                else {"severity": None, "since": None, "zones": [], "boxes": places},
            }

        def count(*objects: dict, time: float = 1002) -> SegmentInfo:
            maintainer = RecordingMaintainer(config, MagicMock())
            motion = [(0, 0, 50, 50)]
            maintainer.object_recordings_info["test_cam"] = [
                (time, [*objects], motion, [(0, 0, 320, 320)])
            ]
            return maintainer.segment_stats(
                "test_cam", start, start + datetime.timedelta(seconds=10)
            )

        nobody = count()
        self.assertEqual((nobody.motion_count, nobody.active_object_count), (1, 0))

        for is_real, motionless, places, motion, active in (
            (True, 0, None, 1, 1),
            (True, 0, boxes, 10, 10),
            # who stands there by now has walked before
            (True, 8, boxes[:3], 4, 3),
            # what moves may be anything
            (False, 0, boxes, 10, 0),
        ):
            with self.subTest(is_real=is_real, motionless=motionless, places=places):
                found = count(tracked(is_real, motionless, places))
                self.assertEqual(found.motion_count, motion)
                self.assertEqual(found.active_object_count, active)
                self.assertEqual(found.region_count, 1)
                is_more = found.motion_heatmap != nobody.motion_heatmap
                self.assertEqual(is_more, places is not None)

        # it belongs to the segment with the frame that it came along with
        self.assertEqual(count(tracked(True, 0, boxes), time=1011).motion_count, 0)

    async def test_quiet_segment_kept_by_later_overlapping_alert(self):
        config = MagicMock(spec=FrigateConfig)

        camera_config = MagicMock()
        camera_config.record.enabled = True
        camera_config.record.continuous.days = 0
        camera_config.record.motion.days = 0
        camera_config.record.alerts.retain.mode = RetainModeEnum.all
        camera_config.record.detections.retain.mode = RetainModeEnum.motion
        camera_config.record.event_pre_capture = 60
        camera_config.record.get_review_pre_capture.return_value = 60
        camera_config.record.get_review_post_capture.return_value = 60
        config.cameras = {"test_cam": camera_config}

        maintainer = RecordingMaintainer(config, MagicMock())

        now = datetime.datetime.now(datetime.UTC)
        start_time = now - datetime.timedelta(seconds=20)
        end_time = now - datetime.timedelta(seconds=10)
        cache_path = "/tmp/cache/test_cam@20260417150000+0000.mp4"

        maintainer.end_time_cache = {
            cache_path: (end_time, 10.0, False, None, None, None, [], None, None)
        }
        maintainer.object_recordings_info["test_cam"] = [(now.timestamp(), [], [], [])]
        maintainer.audio_recordings_info["test_cam"] = []

        maintainer.drop_segment = MagicMock()
        maintainer.move_segment = AsyncMock(return_value=None)
        maintainer.recordings_publisher = MagicMock()

        # the detection's post capture and the alert's window both cover the segment
        detection = MagicMock()
        detection.severity = "detection"
        detection.start_time = start_time.timestamp() - 50
        detection.end_time = start_time.timestamp() - 40
        alert = MagicMock()
        alert.severity = "alert"
        alert.start_time = start_time.timestamp() - 10
        alert.end_time = start_time.timestamp()

        await maintainer.validate_and_move_segment(
            "test_cam",
            reviews=[detection, alert],
            recording={
                "start_time": start_time,
                "cache_path": cache_path,
                "stream_type": "main",
            },
        )

        maintainer.move_segment.assert_awaited_once()
        maintainer.drop_segment.assert_not_called()

    async def test_quiet_segment_kept_by_later_alert_with_longer_pre_capture(self):
        config = MagicMock(spec=FrigateConfig)

        camera_config = MagicMock()
        camera_config.record.enabled = True
        camera_config.record.continuous.days = 0
        camera_config.record.motion.days = 0
        camera_config.record.alerts.retain.mode = RetainModeEnum.all
        camera_config.record.detections.retain.mode = RetainModeEnum.all
        camera_config.record.event_pre_capture = 30
        camera_config.record.get_review_pre_capture.side_effect = lambda s: (
            30 if s == "alert" else 5
        )
        camera_config.record.get_review_post_capture.return_value = 5
        config.cameras = {"test_cam": camera_config}

        maintainer = RecordingMaintainer(config, MagicMock())

        now = datetime.datetime.now(datetime.UTC)
        start_time = now - datetime.timedelta(seconds=20)
        end_time = now - datetime.timedelta(seconds=10)
        cache_path = "/tmp/cache/test_cam@20260417150000+0000.mp4"

        maintainer.end_time_cache = {
            cache_path: (end_time, 10.0, False, None, None, None, [], None, None)
        }
        maintainer.object_recordings_info["test_cam"] = [(now.timestamp(), [], [], [])]
        maintainer.audio_recordings_info["test_cam"] = []

        maintainer.drop_segment = MagicMock()
        maintainer.move_segment = AsyncMock(return_value=None)
        maintainer.recordings_publisher = MagicMock()

        # the detection's pre capture starts after the segment, the alert's reaches it
        detection = MagicMock()
        detection.severity = "detection"
        detection.start_time = end_time.timestamp() + 10
        detection.end_time = end_time.timestamp() + 12
        alert = MagicMock()
        alert.severity = "alert"
        alert.start_time = end_time.timestamp() + 20
        alert.end_time = end_time.timestamp() + 25

        await maintainer.validate_and_move_segment(
            "test_cam",
            reviews=[detection, alert],
            recording={
                "start_time": start_time,
                "cache_path": cache_path,
                "stream_type": "main",
            },
        )

        maintainer.move_segment.assert_awaited_once()
        maintainer.drop_segment.assert_not_called()

    async def test_defers_review_overlap_segment_until_metadata_catches_up(self):
        # Regression: a segment overlapping an active_objects review must not
        # be dropped while detection metadata lags behind the segment end,
        # the missing frames may hold the active objects (or continuous
        # retention would keep it anyway).
        config = MagicMock(spec=FrigateConfig)

        camera_config = MagicMock()
        camera_config.record.enabled = True
        camera_config.record.continuous.days = 7
        camera_config.record.motion.days = 0
        camera_config.record.alerts.retain.mode = RetainModeEnum.active_objects
        camera_config.record.event_pre_capture = 5
        camera_config.record.get_review_pre_capture.return_value = 5
        camera_config.record.get_review_post_capture.return_value = 5
        config.cameras = {"test_cam": camera_config}

        stop_event = MagicMock()
        maintainer = RecordingMaintainer(config, stop_event)

        now = datetime.datetime.now(datetime.UTC)
        start_time = now - datetime.timedelta(seconds=20)
        end_time = now - datetime.timedelta(seconds=10)
        cache_path = "/tmp/cache/test_cam@20260417150000+0000.mp4"

        maintainer.end_time_cache = {
            cache_path: (end_time, 10.0, False, None, None, None, [], None, None)
        }
        # Metadata has only reached partway into the segment.
        maintainer.object_recordings_info["test_cam"] = [
            (end_time.timestamp() - 8, [], [], [])
        ]
        maintainer.audio_recordings_info["test_cam"] = []

        maintainer.drop_segment = MagicMock()
        maintainer.move_segment = AsyncMock(return_value=None)
        maintainer.recordings_publisher = MagicMock()

        review = MagicMock()
        review.severity = "alert"
        review.start_time = start_time.timestamp() - 30
        review.end_time = None

        result = await maintainer.validate_and_move_segment(
            "test_cam",
            reviews=[review],
            recording={
                "start_time": start_time,
                "cache_path": cache_path,
                "stream_type": "main",
            },
        )

        self.assertIsNone(result)
        maintainer.drop_segment.assert_not_called()
        maintainer.move_segment.assert_not_awaited()

        # Once metadata passes the segment end, continuous retention keeps it.
        maintainer.object_recordings_info["test_cam"].append(
            (now.timestamp(), [], [], [])
        )

        await maintainer.validate_and_move_segment(
            "test_cam",
            reviews=[review],
            recording={
                "start_time": start_time,
                "cache_path": cache_path,
                "stream_type": "main",
            },
        )

        maintainer.drop_segment.assert_not_called()
        maintainer.move_segment.assert_awaited_once()

    async def test_expire_stale_recordings_info_drops_only_absent_cameras(self):
        config = MagicMock(spec=FrigateConfig)
        config.cameras = {}
        stop_event = MagicMock()
        maintainer = RecordingMaintainer(config, stop_event)

        now = datetime.datetime.now().timestamp()
        ancient = now - 86400
        recent = now - 1

        maintainer.object_recordings_info["present_cam"] = [(ancient, [], [], [])]
        maintainer.audio_recordings_info["present_cam"] = [(ancient, 0, [])]

        maintainer.object_recordings_info["absent_cam"] = [
            (ancient, [], [], []),
            (recent, [], [], []),
        ]
        maintainer.audio_recordings_info["absent_cam"] = [
            (ancient, 0, []),
            (recent, 0, []),
        ]

        # keyed by (camera, stream_type), matching what move_files passes
        grouped_recordings = {("present_cam", "main"): [{"start_time": ancient}]}

        maintainer._expire_stale_recordings_info(grouped_recordings)

        self.assertEqual(
            maintainer.object_recordings_info["present_cam"], [(ancient, [], [], [])]
        )
        self.assertEqual(
            maintainer.audio_recordings_info["present_cam"], [(ancient, 0, [])]
        )

        self.assertEqual(
            maintainer.object_recordings_info["absent_cam"], [(recent, [], [], [])]
        )
        self.assertEqual(
            maintainer.audio_recordings_info["absent_cam"], [(recent, 0, [])]
        )


class TestMoveSegment(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.record_dir = os.path.join(self.tmp.name, "recordings")
        self.cache_path = os.path.join(
            self.tmp.name, "test_cam@20260417150000+0000.mp4"
        )
        self.dest_path = os.path.join(
            self.record_dir, "2026-04-17", "15", "test_cam", "00.00.mp4"
        )
        Path(self.cache_path).write_bytes(b"segment")

        config = MagicMock(spec=FrigateConfig)
        config.cameras = {}
        config.ffmpeg = MagicMock(ffmpeg_path="ffmpeg")
        self.maintainer = RecordingMaintainer(config, MagicMock())
        self.maintainer.end_time_cache = {self.cache_path: MagicMock()}

    def tearDown(self):
        self.tmp.cleanup()

    async def _move(
        self, returncode: int = 0, stderr: bytes = b""
    ) -> tuple[dict | None, AsyncMock]:
        def fake_exec(*args, **kwargs):
            # ffmpeg leaves its output behind even when it fails partway
            Path(args[-1]).write_bytes(b"remuxed")
            process = MagicMock()
            process.communicate = AsyncMock(return_value=(None, stderr))
            process.returncode = returncode
            return process

        exec_mock = AsyncMock(side_effect=fake_exec)

        with patch(
            "frigate.record.maintainer.asyncio.create_subprocess_exec", exec_mock
        ):
            result = await self._move_segment()

        return result, exec_mock

    async def _move_with(self, script: str) -> dict | None:
        """Move the segment with a shell script in place of ffmpeg."""
        path = Path(self.tmp.name, "ffmpeg")
        path.write_text(f'#!/bin/bash\nfor output in "$@"; do :; done\n{script}\n')
        path.chmod(0o755)

        with patch("frigate.record.maintainer.REMUX_FFMPEG_PATH", str(path)):
            return await self._move_segment()

    async def _move_segment(self) -> dict | None:
        start = datetime.datetime(2026, 4, 17, 15, 0, 0, tzinfo=datetime.UTC)

        with (
            patch("frigate.recording_place.RECORD_DIR", self.record_dir),
            patch("frigate.record.maintainer.chown_to_runtime"),
        ):
            return await self.maintainer.move_segment(
                "test_cam",
                "main",
                start,
                start + datetime.timedelta(seconds=10),
                10.0,
                self.cache_path,
                SegmentInfo(0, 0, 0, 0),
            )

    async def test_successful_move_clears_cache_entry(self):
        result, _ = await self._move()

        self.assertIsNotNone(result)
        self.assertTrue(os.path.exists(self.dest_path))
        self.assertFalse(os.path.exists(self.cache_path))
        self.assertNotIn(self.cache_path, self.maintainer.end_time_cache)

    async def test_usual_segments_are_saved_without_ffmpeg(self):
        pictures = [bytes([i]) * 100 for i in range(50)]
        make_recording(self.cache_path, pictures, [0, 25], has_sound=False)

        result, exec_mock = await self._move()

        exec_mock.assert_not_awaited()
        self.assertIsNotNone(result)
        self.assertFalse(os.path.exists(self.cache_path))
        self.assertEqual(
            read_keyframes(self.dest_path, read_video(self.dest_path).keyframes),
            [pictures[0], pictures[25]],
        )

    async def test_ffmpeg_gets_a_try_when_saving_fails(self):
        for error in (OSError("Input/output error"), ValueError("a mistake")):
            with (
                self.subTest(error=error),
                patch(
                    "frigate.record.maintainer.save_with_index_first",
                    side_effect=error,
                ),
            ):
                Path(self.cache_path).write_bytes(b"segment")
                Path(self.dest_path).unlink(missing_ok=True)

                result, exec_mock = await self._move()

                exec_mock.assert_awaited_once()
                self.assertIsNotNone(result)
                self.assertEqual(Path(self.dest_path).read_bytes(), b"remuxed")

    async def test_existing_destination_drops_cache_file(self):
        os.makedirs(os.path.dirname(self.dest_path))
        Path(self.dest_path).write_bytes(b"existing")

        result, exec_mock = await self._move()

        self.assertIsNone(result)
        exec_mock.assert_not_awaited()
        self.assertFalse(os.path.exists(self.cache_path))
        self.assertNotIn(self.cache_path, self.maintainer.end_time_cache)

    async def test_failed_move_removes_partial_output_for_retry(self):
        result, _ = await self._move(returncode=1)

        self.assertIsNone(result)
        self.assertFalse(os.path.exists(self.dest_path))
        self.assertTrue(os.path.exists(self.cache_path))
        self.assertIn(self.cache_path, self.maintainer.end_time_cache)

    async def test_unreadable_segment_is_dropped_after_three_attempts(self):
        corrupt = b"Could not find codec parameters for stream 0 (Video: none)"
        for _ in range(2):
            await self._move(returncode=1, stderr=corrupt)
            self.assertTrue(os.path.exists(self.cache_path))

        with patch("frigate.record.maintainer.logger.warning") as warn:
            result, _ = await self._move(returncode=1, stderr=corrupt)

        self.assertIsNone(result)
        self.assertFalse(os.path.exists(self.cache_path))
        self.assertNotIn(self.cache_path, self.maintainer.end_time_cache)
        self.assertNotIn(self.cache_path, self.maintainer.unreadable_segments)
        warn.assert_called_once()

    async def test_output_errors_never_drop_the_segment(self):
        disk_full = b"Error writing trailer: No space left on device"
        for _ in range(5):
            await self._move(returncode=1, stderr=disk_full)
        self.assertTrue(os.path.exists(self.cache_path))
        self.assertEqual(self.maintainer.unreadable_segments, {})

    async def test_a_warning_for_every_frame_does_not_block_the_recorder(self):
        # more than fits into the pipe, which nobody used to read until the end
        result = await self._move_with(
            "yes 'Non-monotonic DTS in output stream' | head -c 1000000 >&2\n"
            'echo remuxed > "$output"'
        )

        self.assertIsNotNone(result)
        self.assertTrue(os.path.exists(self.dest_path))
        self.assertFalse(os.path.exists(self.cache_path))

    async def test_a_hanging_ffmpeg_is_stopped(self):
        with (
            patch("frigate.record.maintainer.REMUX_TIMEOUT", 0.2),
            patch("frigate.record.maintainer.logger.error") as error,
        ):
            result = await self._move_with('echo part > "$output"\nexec sleep 60')

        self.assertIsNone(result)
        self.assertFalse(os.path.exists(self.dest_path))
        # it may work the next time
        self.assertTrue(os.path.exists(self.cache_path))
        self.assertEqual(error.call_count, 2)

    async def test_only_the_end_of_a_long_output_is_logged(self):
        with patch("frigate.record.maintainer.logger.error") as error:
            await self._move(returncode=1, stderr=b"broken frame\n" * 5000)

        self.assertEqual(error.call_args.args[0].count("broken frame"), 20)


class TestInspectSegment(unittest.IsolatedAsyncioTestCase):
    MOVIE = Movie(duration=10.0, format=b"h264", keyframes=[0, 5.0016], sound=9.9)
    FACTS = {
        "has_valid_video": True,
        "has_audio": True,
        "audio_rate": 16000,
        "audio_codec": "aac",
        "video_codec": "h264",
        "duration": 10.004,
    }
    INDEX = ([0, 5001], 9.91)

    def setUp(self):
        config = MagicMock(spec=FrigateConfig)
        config.cameras = {}
        config.ffmpeg = MagicMock(ffmpeg_path="ffmpeg")
        self.maintainer = RecordingMaintainer(config, MagicMock())

    async def _inspect(
        self,
        movie: Movie | Exception,
        facts: dict | None = None,
        index: tuple[list[int] | None, float | None] = INDEX,
        camera: str = "test_cam",
    ) -> tuple[tuple, int]:
        """Get what's found out, and how many times ffprobe was asked about codecs."""
        probe = AsyncMock(return_value=facts or self.FACTS)

        with (
            patch("frigate.record.maintainer.read_movie", side_effect=[movie]),
            patch("frigate.record.maintainer.get_video_properties", probe),
            patch(
                "frigate.record.maintainer.get_playback_index",
                AsyncMock(return_value=index),
            ),
        ):
            result = await self.maintainer._inspect_segment(camera, "main", "a.mp4")

        return result, probe.await_count

    async def test_ffprobe_only_looks_at_the_first_segment_of_a_kind(self):
        result, probes = await self._inspect(self.MOVIE)

        self.assertEqual(probes, 1)
        self.assertEqual(result, ({**self.FACTS, "duration": 10.0}, [0, 5001], 9.9))

        later = self.MOVIE._replace(duration=8.0, keyframes=[0], sound=7.5)
        result, probes = await self._inspect(later)

        self.assertEqual(probes, 0)
        self.assertEqual(result, ({**self.FACTS, "duration": 8.0}, [0], 7.5))

        # without the sound it's another kind, but only once
        silent = Movie(duration=10.0, format=b"silent", keyframes=[0], sound=None)
        facts = {**self.FACTS, "has_audio": False, "audio_codec": None}

        for expected_probes in (1, 0):
            result, probes = await self._inspect(silent, facts, ([0], 0.0))
            self.assertEqual(probes, expected_probes)
            self.assertEqual(result, ({**facts, "duration": 10.0}, [0], 0.0))

        for movie in (self.MOVIE, silent):
            _, probes = await self._inspect(movie)
            self.assertEqual(probes, 0)

        # another camera may use the same bytes for something else
        _, probes = await self._inspect(self.MOVIE, camera="other_cam")
        self.assertEqual(probes, 1)

    async def test_ffprobe_is_right_if_the_index_says_something_else(self):
        for name, facts, index in (
            ("duration", {"duration": 9.0}, self.INDEX),
            ("audio", {"has_audio": False}, self.INDEX),
            ("unknown audio", {"has_audio": None}, self.INDEX),
            ("length of the audio", {}, ([0, 5001], 4.0)),
            ("keyframes", {}, ([0, 2500, 5001], 9.9)),
            ("failed", {}, (None, None)),
        ):
            facts = {**self.FACTS, **facts}

            for _ in range(2):
                with self.subTest(name):
                    result, probes = await self._inspect(self.MOVIE, facts, index)
                    self.assertEqual(probes, 1)
                    self.assertEqual(result, (facts, *index))

    async def test_ffprobe_looks_at_what_can_not_be_read(self):
        for error in (UnreadableMovie("fragmented"), OSError(), ValueError()):
            with self.subTest(error=error):
                result, probes = await self._inspect(error)
                self.assertEqual(probes, 1)
                self.assertEqual(result, (self.FACTS, *self.INDEX))

    async def test_invalid_segments(self):
        for facts in (
            {"has_valid_video": False, "duration": -1},
            {**self.FACTS, "duration": 0.0},
            {**self.FACTS, "duration": 5000.0},
        ):
            with self.subTest(facts=facts):
                for movie in (self.MOVIE, UnreadableMovie("cut off")):
                    result, _ = await self._inspect(movie, facts)
                    self.assertEqual(result, (facts, None, None))

    async def test_does_not_collect_kinds_forever(self):
        for i in range(100):
            await self._inspect(self.MOVIE._replace(format=bytes([i])))

        formats = self.maintainer.known_formats[("test_cam", "main")]
        self.assertLessEqual(len(formats), MAX_KNOWN_FORMATS)


REAL = (10.0, True, 9.9)
STRAY = (10.0, True, 0.128)
NO_TRACK = (10.0, False, None)
PARTIAL = (10.0, True, 3.0)


class TestSegmentStart(unittest.TestCase):
    """The name of a file only has the second when it was opened."""

    SECOND = 1_798_305_990

    def setUp(self):
        config = MagicMock(spec=FrigateConfig)
        config.cameras = {}
        self.maintainer = RecordingMaintainer(config, MagicMock())
        handle, self.path = tempfile.mkstemp()
        os.close(handle)
        self.addCleanup(os.unlink, self.path)

    def start(self, closed, duration=10.0, last_end=None, missing=False):
        """When a file started, in seconds after the one in its name."""
        os.utime(self.path, (0, self.SECOND + closed))
        self.maintainer.last_segment_end["front", "main"] = (
            0.0 if last_end is None else self.SECOND + last_end
        )
        start = self.maintainer._resolve_segment_start(
            "front",
            "main",
            datetime.datetime.fromtimestamp(self.SECOND, tz=datetime.UTC),
            duration,
            "/missing" if missing else self.path,
        )
        return round(start.timestamp() - self.SECOND, 3)

    def test_follows_the_file_before(self):
        self.assertEqual(self.start(closed=10.43, last_end=0.4), 0.4)

    def test_is_measured_when_the_file_before_ended_at_another_time(self):
        self.assertEqual(self.start(closed=10.43, last_end=-30), 0.43)
        self.assertEqual(self.start(closed=10.43, last_end=1.2), 0.43)
        self.assertEqual(self.start(closed=10.43), 0.43)

    def test_a_file_opened_right_before_a_full_second_is_not_a_second_early(self):
        # the network took a moment longer when the next file was opened
        self.assertEqual(self.start(closed=11.02, last_end=1.03), 1.03)
        self.assertEqual(self.start(closed=11.02), 1.02)

    def test_a_file_opened_right_after_a_full_second(self):
        self.assertEqual(self.start(closed=9.97, last_end=-0.05), -0.05)

    def test_missing_pictures_do_not_make_it_start_late(self):
        self.assertEqual(self.start(closed=13.1, last_end=0.4), 0.4)
        self.assertEqual(self.start(closed=13.1, last_end=1.1), 1.1)
        self.assertEqual(self.start(closed=13.1, last_end=5), 0)

    def test_without_the_time_of_the_file(self):
        self.assertEqual(self.start(closed=0, last_end=0.4, missing=True), 0.4)
        self.assertEqual(self.start(closed=0, last_end=3, missing=True), 0)


class TestAudioDropoutNotice(unittest.TestCase):
    def setUp(self):
        config = MagicMock(spec=FrigateConfig)
        config.cameras = {}
        self.maintainer = RecordingMaintainer(config, MagicMock())

    def feed(self, segments, stream_type="main"):
        with patch("frigate.record.maintainer.raise_notice") as raise_notice:
            for duration, has_audio, audio_duration in segments:
                self.maintainer._track_audio_dropout(
                    "front", stream_type, duration, has_audio, audio_duration
                )
        return raise_notice

    def test_raises_after_a_minute_of_stray_audio(self):
        raise_notice = self.feed([REAL] + [STRAY] * 5)
        raise_notice.assert_not_called()

        raise_notice = self.feed([STRAY] * 3)
        raise_notice.assert_called_once_with(
            "recording_audio_dropout", scope="front", params={"camera": "front"}
        )

    def test_stray_audio_counts_before_real_audio(self):
        self.feed([STRAY] * 6).assert_called_once()

    def test_no_track_never_counts(self):
        self.feed([NO_TRACK] * 10).assert_not_called()

    def test_switching_to_no_audio_preset_does_not_raise(self):
        self.feed([REAL] * 3 + [NO_TRACK] * 10).assert_not_called()

    def test_real_audio_resets_the_run(self):
        segments = [REAL] + [STRAY] * 5 + [REAL] + [STRAY] * 5
        self.feed(segments).assert_not_called()

    def test_partial_audio_neither_counts_nor_resets(self):
        segments = [REAL] + [STRAY] * 3 + [PARTIAL] * 4 + [STRAY] * 3
        self.feed(segments).assert_called_once()

    def test_each_dropout_raises_again(self):
        episode = [REAL] + [STRAY] * 8
        self.assertEqual(self.feed(episode * 2).call_count, 2)

    def test_short_and_unprobed_segments_are_ignored(self):
        segments = [REAL, (4.0, True, 0.0), (10.0, True, None), (10.0, None, None)]
        self.feed(segments * 20).assert_not_called()

    def test_streams_are_tracked_separately(self):
        self.feed([STRAY] * 3, "main")
        self.feed([STRAY] * 3, "sub").assert_not_called()


if __name__ == "__main__":
    unittest.main()
