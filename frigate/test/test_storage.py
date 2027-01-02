import datetime
import gc
import logging
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from peewee import DoesNotExist, SqliteDatabase
from peewee_migrate import Router

from frigate.config import FrigateConfig
from frigate.const import STREAM_TYPE_MAIN, STREAM_TYPE_SUB
from frigate.db.queue_database import QueueDatabase
from frigate.models import Event, Recordings
from frigate.storage import MAX_CALCULATED_BANDWIDTH, StorageMaintainer, folder_size
from frigate.test.const import TEST_DB, TEST_DB_CLEANUPS, TEST_DB_PRAGMAS


class TestHttp(unittest.TestCase):
    def setUp(self):
        # setup clean database for each test run
        migrate_db = SqliteDatabase(TEST_DB, pragmas=TEST_DB_PRAGMAS)
        del logging.getLogger("peewee_migrate").handlers[:]
        router = Router(migrate_db)
        router.run()
        migrate_db.close()
        self.db = QueueDatabase(TEST_DB, pragmas=TEST_DB_PRAGMAS)
        models = [Event, Recordings]
        self.enterContext(self.db.bind_ctx(models))
        self.test_dir = tempfile.mkdtemp()

        # The maintainers are never stopped, so a real subscriber leaks a zmq
        # context whose garbage collection can hang a later test in term()
        subscriber_patch = patch("frigate.storage.CameraConfigUpdateSubscriber")
        subscriber_patch.start()
        self.addCleanup(subscriber_patch.stop)

        self.minimal_config = {
            "mqtt": {"host": "mqtt"},
            "cameras": {
                "front_door": {
                    "ffmpeg": {
                        "inputs": [
                            {
                                "path": "rtsp://10.0.0.1:554/video",
                                "roles": ["detect", "record"],
                            }
                        ]
                    },
                    "detect": {
                        "height": 1080,
                        "width": 1920,
                        "fps": 5,
                    },
                    "record": {"enabled": True},
                }
            },
        }
        self.double_cam_config = {
            "mqtt": {"host": "mqtt"},
            "cameras": {
                "front_door": {
                    "ffmpeg": {
                        "inputs": [
                            {
                                "path": "rtsp://10.0.0.1:554/video",
                                "roles": ["detect", "record"],
                            }
                        ]
                    },
                    "detect": {
                        "height": 1080,
                        "width": 1920,
                        "fps": 5,
                    },
                    "record": {"enabled": True},
                },
                "back_door": {
                    "ffmpeg": {
                        "inputs": [
                            {
                                "path": "rtsp://10.0.0.2:554/video",
                                "roles": ["detect", "record"],
                            }
                        ]
                    },
                    "detect": {
                        "height": 1080,
                        "width": 1920,
                        "fps": 5,
                    },
                    "record": {"enabled": True},
                },
            },
        }

    def tearDown(self):
        self.db.stop()
        if not self.db.is_closed():
            self.db.close()

        try:
            for file in TEST_DB_CLEANUPS:
                os.remove(file)
        except OSError:
            pass

    def test_segment_calculations(self):
        """Test that the segment calculations are correct."""
        config = FrigateConfig(**self.double_cam_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        rec_fd_id = "1234567.frontdoor"
        rec_bd_id = "1234568.backdoor"
        _insert_mock_recording(
            rec_fd_id,
            os.path.join(self.test_dir, f"{rec_fd_id}.tmp"),
            time_keep,
            time_keep + 10,
            camera="front_door",
            seg_size=4,
            seg_dur=10,
        )
        _insert_mock_recording(
            rec_bd_id,
            os.path.join(self.test_dir, f"{rec_bd_id}.tmp"),
            time_keep + 10,
            time_keep + 20,
            camera="back_door",
            seg_size=8,
            seg_dur=20,
        )
        storage.calculate_camera_bandwidth()
        assert storage.camera_storage_stats == {
            "front_door": {
                "bandwidth": 1440,
                "bandwidth_by_stream": {STREAM_TYPE_MAIN: 1440},
                "needs_refresh": True,
            },
            "back_door": {
                "bandwidth": 2880,
                "bandwidth_by_stream": {STREAM_TYPE_MAIN: 2880},
                "needs_refresh": True,
            },
        }

    def test_segment_calculations_with_zero_segments(self):
        """Ensure segment calculation does not fail when migrating from previous version."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        rec_fd_id = "1234567.frontdoor"
        _insert_mock_recording(
            rec_fd_id,
            os.path.join(self.test_dir, f"{rec_fd_id}.tmp"),
            time_keep,
            time_keep + 10,
            camera="front_door",
            seg_size=0,
            seg_dur=10,
        )
        storage.calculate_camera_bandwidth()
        assert storage.camera_storage_stats == {
            "front_door": {
                "bandwidth": 0,
                "bandwidth_by_stream": {},
                "needs_refresh": True,
            },
        }

    def test_segment_calculations_with_recent_zero_segments(self):
        """A run of recent zero-size segments must not zero out the bandwidth.

        Older nonzero segments still describe the camera's real write rate.
        """
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        for i in range(10):
            _insert_mock_recording(
                f"nonzero_{i}.frontdoor",
                os.path.join(self.test_dir, f"nonzero_{i}.tmp"),
                time_keep + i * 10,
                time_keep + i * 10 + 10,
                camera="front_door",
                seg_size=4,
                seg_dur=10,
            )
        for i in range(100):
            _insert_mock_recording(
                f"zero_{i}.frontdoor",
                os.path.join(self.test_dir, f"zero_{i}.tmp"),
                time_keep + 1000 + i * 10,
                time_keep + 1000 + i * 10 + 10,
                camera="front_door",
                seg_size=0,
                seg_dur=10,
            )

        storage.calculate_camera_bandwidth()
        assert storage.camera_storage_stats == {
            "front_door": {
                "bandwidth": 1440,
                "bandwidth_by_stream": {STREAM_TYPE_MAIN: 1440},
                "needs_refresh": True,
            },
        }

    def test_camera_usages_split_by_stream_type(self):
        """Usage and bandwidth are reported per stream type."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        _insert_mock_recording(
            "1234567.frontdoor",
            os.path.join(self.test_dir, "main.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=20,
            seg_dur=10,
            stream_type=STREAM_TYPE_MAIN,
        )
        _insert_mock_recording(
            "1234568.frontdoor",
            os.path.join(self.test_dir, "sub.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=2,
            seg_dur=10,
            stream_type=STREAM_TYPE_SUB,
        )

        storage.calculate_camera_bandwidth()
        usages = storage.calculate_camera_usages()

        assert usages["front_door"]["usage"] == 22
        assert usages["front_door"]["bandwidth"] == 7920
        assert usages["front_door"]["streams"] == {
            STREAM_TYPE_MAIN: {"usage": 20, "bandwidth": 7200},
            STREAM_TYPE_SUB: {"usage": 2, "bandwidth": 720},
        }

    def test_camera_usages_omits_streams_without_segments(self):
        """A camera with no sub segments reports no sub entry."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        _insert_mock_recording(
            "1234567.frontdoor",
            os.path.join(self.test_dir, "main.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=20,
            seg_dur=10,
        )

        storage.calculate_camera_bandwidth()
        usages = storage.calculate_camera_usages()

        assert usages["front_door"]["usage"] == 20
        assert usages["front_door"]["streams"] == {
            STREAM_TYPE_MAIN: {"usage": 20, "bandwidth": 7200},
        }

    def test_camera_bandwidth_clamp_scales_stream_values(self):
        """Clamping the total keeps the per stream values summing to it."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        _insert_mock_recording(
            "1234567.frontdoor",
            os.path.join(self.test_dir, "main.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=40,
            seg_dur=10,
            stream_type=STREAM_TYPE_MAIN,
        )
        _insert_mock_recording(
            "1234568.frontdoor",
            os.path.join(self.test_dir, "sub.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=4,
            seg_dur=10,
            stream_type=STREAM_TYPE_SUB,
        )

        storage.calculate_camera_bandwidth()
        stats = storage.camera_storage_stats["front_door"]

        assert stats["bandwidth"] == MAX_CALCULATED_BANDWIDTH
        assert (
            round(sum(stats["bandwidth_by_stream"].values()), 2)
            == MAX_CALCULATED_BANDWIDTH
        )

    def test_stream_bandwidth_is_none_without_a_cached_sample(self):
        """A stream that appears after the bandwidth cache freezes has no estimate.

        Sub stream recording can be toggled on at runtime, so the cache can hold
        a main-only sample while sub segments are already landing on disk.
        Reporting 0 there would claim the sub stream costs nothing.
        """
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        for i in range(60):
            _insert_mock_recording(
                f"main_{i}.frontdoor",
                os.path.join(self.test_dir, f"main_{i}.tmp"),
                time_keep + i * 10,
                time_keep + i * 10 + 10,
                seg_size=20,
                seg_dur=10,
            )

        # 50 or more segments flips needs_refresh off, freezing the cache
        storage.calculate_camera_bandwidth()
        assert storage.camera_storage_stats["front_door"]["needs_refresh"] is False

        for i in range(60):
            _insert_mock_recording(
                f"sub_{i}.frontdoor",
                os.path.join(self.test_dir, f"sub_{i}.tmp"),
                time_keep + 5000 + i * 10,
                time_keep + 5000 + i * 10 + 10,
                seg_size=2,
                seg_dur=10,
                stream_type=STREAM_TYPE_SUB,
            )

        storage.calculate_camera_bandwidth()
        streams = storage.calculate_camera_usages()["front_door"]["streams"]

        assert streams[STREAM_TYPE_SUB]["usage"] == 120
        assert streams[STREAM_TYPE_SUB]["bandwidth"] is None
        assert streams[STREAM_TYPE_MAIN]["bandwidth"] == 7200

    def test_expected_bandwidth_follows_recording_config(self):
        """Only the streams a camera currently records count toward cleanup."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())
        record = config.cameras["front_door"].record

        time_keep = datetime.datetime.now().timestamp()
        _insert_mock_recording(
            "1234567.frontdoor",
            os.path.join(self.test_dir, "main.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=20,
            seg_dur=10,
        )
        _insert_mock_recording(
            "1234568.frontdoor",
            os.path.join(self.test_dir, "sub.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=2,
            seg_dur=10,
            stream_type=STREAM_TYPE_SUB,
        )

        storage.calculate_camera_bandwidth()

        # sub segments are still on disk but the camera no longer records them
        assert storage.expected_hourly_bandwidth() == 7200

        record.sub.enabled = True
        assert storage.expected_hourly_bandwidth() == 7920

        record.enabled = False
        assert storage.expected_hourly_bandwidth() == 0

    def test_stream_stays_dirty_until_it_has_its_own_samples(self):
        """A stream enabled before its first segment keeps the camera dirty.

        The record config update can be handled on a tick before ffmpeg has
        written anything, so a camera-wide segment count would settle the camera
        on the strength of the other stream's history and never measure the new
        stream at all.
        """
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())
        record = config.cameras["front_door"].record
        stats = storage.camera_storage_stats

        time_keep = datetime.datetime.now().timestamp()
        for i in range(60):
            _insert_mock_recording(
                f"main_{i}.frontdoor",
                os.path.join(self.test_dir, f"main_{i}.tmp"),
                time_keep + i * 10,
                time_keep + i * 10 + 10,
                seg_size=20,
                seg_dur=10,
            )

        storage.calculate_camera_bandwidth()
        assert stats["front_door"]["needs_refresh"] is False

        record.sub.enabled = True
        stats["front_door"]["needs_refresh"] = True
        storage.calculate_camera_bandwidth()

        assert stats["front_door"]["needs_refresh"] is True
        assert storage.expected_hourly_bandwidth() == 7200

        for i in range(60):
            _insert_mock_recording(
                f"sub_{i}.frontdoor",
                os.path.join(self.test_dir, f"sub_{i}.tmp"),
                time_keep + 5000 + i * 10,
                time_keep + 5000 + i * 10 + 10,
                seg_size=2,
                seg_dur=10,
                stream_type=STREAM_TYPE_SUB,
            )

        storage.calculate_camera_bandwidth()

        assert stats["front_door"]["needs_refresh"] is False
        assert storage.expected_hourly_bandwidth() == 7920

    def test_camera_usages_with_no_recordings(self):
        """A camera with no segments reports zero usage and no streams."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        storage.calculate_camera_bandwidth()
        usages = storage.calculate_camera_usages()

        assert usages["front_door"]["usage"] == 0
        assert usages["front_door"]["streams"] == {}

    def test_camera_usages_keyed_by_camera_id(self):
        """Cameras sharing a friendly name keep separate usage entries."""
        self.double_cam_config["cameras"]["front_door"]["friendly_name"] = "Door"
        self.double_cam_config["cameras"]["back_door"]["friendly_name"] = "Door"
        config = FrigateConfig(**self.double_cam_config)
        storage = StorageMaintainer(config, MagicMock())

        time_keep = datetime.datetime.now().timestamp()
        _insert_mock_recording(
            "1234567.frontdoor",
            os.path.join(self.test_dir, "front.tmp"),
            time_keep,
            time_keep + 10,
            seg_size=20,
        )
        _insert_mock_recording(
            "1234568.backdoor",
            os.path.join(self.test_dir, "back.tmp"),
            time_keep,
            time_keep + 10,
            camera="back_door",
            seg_size=5,
        )

        storage.calculate_camera_bandwidth()
        usages = storage.calculate_camera_usages()

        assert usages["front_door"]["usage"] == 20
        assert usages["back_door"]["usage"] == 5

    def test_storage_cleanup(self):
        """Ensure that all recordings are cleaned up when necessary."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        id = "123456.keep"
        time_keep = datetime.datetime.now().timestamp()
        _insert_mock_event(id, time_keep, time_keep + 30)
        rec_k_id = "1234567.keep"
        rec_k2_id = "1234568.keep"
        rec_k3_id = "1234569.keep"
        _insert_mock_recording(
            rec_k_id,
            os.path.join(self.test_dir, f"{rec_k_id}.tmp"),
            time_keep,
            time_keep + 10,
        )
        _insert_mock_recording(
            rec_k2_id,
            os.path.join(self.test_dir, f"{rec_k2_id}.tmp"),
            time_keep + 10,
            time_keep + 20,
        )
        _insert_mock_recording(
            rec_k3_id,
            os.path.join(self.test_dir, f"{rec_k3_id}.tmp"),
            time_keep + 20,
            time_keep + 30,
        )

        id2 = "7890.delete"
        time_delete = datetime.datetime.now().timestamp() - 360
        _insert_mock_event(id2, time_delete, time_delete + 30)
        rec_d_id = "78901.delete"
        rec_d2_id = "78902.delete"
        rec_d3_id = "78903.delete"
        _insert_mock_recording(
            rec_d_id,
            os.path.join(self.test_dir, f"{rec_d_id}.tmp"),
            time_delete,
            time_delete + 10,
        )
        _insert_mock_recording(
            rec_d2_id,
            os.path.join(self.test_dir, f"{rec_d2_id}.tmp"),
            time_delete + 10,
            time_delete + 20,
        )
        _insert_mock_recording(
            rec_d3_id,
            os.path.join(self.test_dir, f"{rec_d3_id}.tmp"),
            time_delete + 20,
            time_delete + 30,
        )

        storage.calculate_camera_bandwidth()
        storage.reduce_storage_consumption()
        with self.assertRaises(DoesNotExist):
            assert Recordings.get(Recordings.id == rec_k_id)
            assert Recordings.get(Recordings.id == rec_k2_id)
            assert Recordings.get(Recordings.id == rec_k3_id)
            Recordings.get(Recordings.id == rec_d_id)
            Recordings.get(Recordings.id == rec_d2_id)
            Recordings.get(Recordings.id == rec_d3_id)

    def test_storage_cleanup_deletes_oldest_first(self):
        """Ensure cleanup deletes the oldest segments and only expires their events."""
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())

        seg_len = 600
        base = datetime.datetime.now().timestamp() - 7200
        _insert_mock_event("old.event", base, base + 2.5 * seg_len)
        _insert_mock_event("new.event", base + 8 * seg_len, base + 9.5 * seg_len)

        paths = {}
        for i in range(10):
            rec_id = f"segment-{i}"
            paths[rec_id] = os.path.join(self.test_dir, f"{rec_id}.tmp")
            _insert_mock_recording(
                rec_id, paths[rec_id], base + i * seg_len, base + (i + 1) * seg_len
            )

        # Hourly bandwidth is 48 MB, so cleanup removes the oldest 56 MB
        storage.calculate_camera_bandwidth()
        storage.reduce_storage_consumption()

        # flush the queued writes, and collect the abandoned recordings
        # cursor so this connection stops reading its stale snapshot
        self.db.stop()
        self.db.start()
        gc.collect()

        kept = {"segment-7", "segment-8", "segment-9"}
        remaining = {r.id for r in Recordings.select(Recordings.id)}
        on_disk = {rec_id for rec_id, path in paths.items() if os.path.exists(path)}
        self.assertEqual(remaining, kept)
        self.assertEqual(on_disk, kept)
        self.assertFalse(Event.get(Event.id == "old.event").has_clip)
        self.assertTrue(Event.get(Event.id == "new.event").has_clip)
        self.assertFalse(storage.retention_unmet)

    def test_unmet_retention_sets_the_live_flag(self):
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())
        storage.camera_storage_stats = {
            "front_door": {"needs_refresh": False, "usage": 10, "bandwidth": 10}
        }

        with patch.object(storage, "expected_hourly_bandwidth", return_value=100.0):
            storage.reduce_storage_consumption()

        self.assertTrue(storage.retention_unmet)

    def test_clean_run_clears_the_live_flag(self):
        config = FrigateConfig(**self.minimal_config)
        storage = StorageMaintainer(config, MagicMock())
        storage.retention_unmet = True

        with patch.object(storage, "check_storage_needs_cleanup", return_value=False):
            storage._maintain_once()

        self.assertFalse(storage.retention_unmet)

    def test_counts_a_folder(self):
        self.assertEqual(folder_size(os.path.join(self.test_dir, "gone")), 0)
        os.makedirs(os.path.join(self.test_dir, "a", "b"))

        for name in ("one", "a/two", "a/b/three"):
            with open(os.path.join(self.test_dir, name), "wb") as file:
                file.write(bytes(1024 * 512))

        os.symlink(self.test_dir, os.path.join(self.test_dir, "a", "loop"))
        self.assertAlmostEqual(folder_size(self.test_dir), 1.5, 2)


class TestStorageLimit(unittest.TestCase):
    """The oldest recordings go before Frigate takes more than it may."""

    def setUp(self):
        TestHttp.setUp(self)
        self.addCleanup(self.close)
        self.config = FrigateConfig(**self.minimal_config)
        stop_event = MagicMock()
        stop_event.is_set.return_value = False
        self.storage = StorageMaintainer(
            FrigateConfig(**self.minimal_config), stop_event, lambda: self.config
        )
        self.others = 0.0
        self.sizes = patch(
            "frigate.storage.folder_size", side_effect=lambda _: self.others / 2
        ).start()
        self.raised = patch("frigate.storage.raise_notice").start()
        self.resolved = patch("frigate.storage.resolve_notice").start()
        patch.object(
            self.storage, "expected_hourly_bandwidth", return_value=100.0
        ).start()
        self.addCleanup(patch.stopall)
        self.now = datetime.datetime.now().timestamp()

    def close(self):
        if not self.db.is_closed():
            self.db.close()

        for file in TEST_DB_CLEANUPS:
            try:
                os.remove(file)
            except OSError:
                pass

    def limit(self, gb):
        # that's how saved settings arrive
        self.config = FrigateConfig(**self.minimal_config, record={"max_gb": gb})

    def record(self, count, size=100.0, newest=2.0):
        """One recording an hour, the first is the oldest."""
        for i in range(count):
            hours = newest + count - 1 - i
            name = f"rec-{i:03}"
            path = os.path.join(self.test_dir, name)
            open(path, "wb").close()
            Recordings.insert(
                id=name,
                path=path,
                camera="front_door",
                start_time=self.now - hours * 3600 - 10,
                end_time=self.now - hours * 3600,
                duration=10,
                motion=1,
                objects=1,
                segment_size=size,
            ).execute()

    def left(self):
        self.db.stop()
        self.db.start()
        gc.collect()
        ids = sorted(row.id for row in Recordings.select(Recordings.id))
        self.assertEqual(
            sorted(n for n in os.listdir(self.test_dir) if n.startswith("rec")), ids
        )
        return [int(id[4:]) for id in ids]

    def test_there_is_no_limit(self):
        self.record(30)
        self.storage.keep_limit()
        self.assertEqual(len(self.left()), 30)
        self.sizes.assert_not_called()
        self.assertIsNone(self.storage.others_size)
        # one that's left from before is wrong now, but once is enough
        self.storage.keep_limit()
        self.resolved.assert_called_once_with("storage_limit_too_small")

    def test_the_oldest_make_room(self):
        self.limit(1)
        # 25 MB of room for what comes until the next look
        self.record(9)
        self.storage.keep_limit()
        self.assertEqual(self.left(), list(range(9)))

        self.others = 200.0
        self.storage._others_counted -= 4000
        self.storage.keep_limit()
        # 1124 of 1024 MB: 1124 + 50 - 1024 have to go
        self.assertEqual(self.left(), list(range(2, 9)))
        self.assertEqual(self.storage.others_size, 200)
        self.assertFalse(self.storage.is_limit_too_small)
        self.raised.assert_not_called()

        # nothing to do the next time
        self.storage.keep_limit()
        self.assertEqual(len(self.left()), 7)

    def test_is_much_smaller_than_what_there_is(self):
        self.limit(1)
        self.record(40, size=400.0)

        with patch.object(
            self.storage, "delete_oldest", wraps=self.storage.delete_oldest
        ) as deleting:
            self.storage.keep_limit()

        self.assertGreater(deleting.call_count, 2)
        self.assertEqual(self.left(), [38, 39])

    def test_somebody_changes_their_mind(self):
        self.limit(1)
        self.record(40, size=400.0)
        real = self.storage.delete_oldest

        def delete(*args):
            self.limit(1000)
            return real(*args)

        with patch.object(self.storage, "delete_oldest", side_effect=delete):
            self.storage.keep_limit()

        # stops after the first 5 GB
        self.assertEqual(len(self.left()), 27)

    def test_is_too_small(self):
        self.limit(1)
        self.others = 2000.0
        self.record(4, newest=0.5)
        self.storage.keep_limit()
        # the newest hour stays
        self.assertEqual(self.left(), [3])
        self.assertTrue(self.storage.is_limit_too_small)
        self.storage.keep_limit()
        self.raised.assert_called_once_with(
            "storage_limit_too_small", params={"limit": 1, "others": 2.0}
        )

        self.limit(10)
        self.storage.keep_limit()
        self.assertFalse(self.storage.is_limit_too_small)
        self.resolved.assert_called_with("storage_limit_too_small")

    def test_the_second_disk_is_away(self):
        self.limit(1)
        self.record(20)
        disk = MagicMock()
        disk.is_in_reach.return_value = False
        disk.recordings = str(self.test_dir)

        with (
            patch("frigate.second_disk._second_disk", disk),
            patch(
                "frigate.recording_place.RECORD_DIR",
                os.path.join(self.test_dir, "first"),
            ),
        ):
            self.storage.keep_limit()
            self.assertEqual(len(self.left()), 20)

            disk.is_in_reach.return_value = True
            self.storage.keep_limit()
            self.assertEqual(len(self.left()), 9)


def _insert_mock_event(
    id: str,
    start: int,
    end: int,
    camera: str = "front_door",
    label: str = "Mock",
) -> Event:
    """Inserts a basic event model with a given id."""
    return Event.insert(
        id=id,
        label=label,
        camera=camera,
        start_time=start,
        end_time=end,
        top_score=100,
        false_positive=False,
        zones=list(),
        thumbnail="",
        region=[],
        box=[],
        area=0,
        has_clip=True,
        has_snapshot=True,
    ).execute()


def _insert_mock_recording(
    id: str,
    file: str,
    start: int,
    end: int,
    camera="front_door",
    seg_size=8,
    seg_dur=10,
    stream_type=STREAM_TYPE_MAIN,
) -> Event:
    """Inserts a basic recording model with a given id."""
    # we must open the file so storage maintainer will delete it
    with open(file, "w"):
        pass

    return Recordings.insert(
        id=id,
        camera=camera,
        path=file,
        start_time=start,
        end_time=end,
        duration=seg_dur,
        motion=True,
        objects=True,
        segment_size=seg_size,
        stream_type=stream_type,
    ).execute()
