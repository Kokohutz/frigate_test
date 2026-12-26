"""Recordings get deleted on both disks, and none is forgotten on one that's away."""

import errno
import os
import time
from pathlib import Path
from unittest.mock import patch

from frigate.const import SUB_CACHE_TAG
from frigate.models import Previews, Recordings
from frigate.record.cleanup import RecordingCleanup
from frigate.test.two_disks import DAY, HOUR, TwoDisks
from frigate.util.camera_cleanup import cleanup_camera_db, cleanup_camera_files
from frigate.util.media import SyncResult, sync_recordings


class TestRetention(TwoDisks):
    """Recordings are kept for 12 days, and move after 7."""

    def setUp(self) -> None:
        super().setUp()
        self.configure()
        self.move()

    def configure(self, **changes) -> None:
        super().configure(record={"continuous": {"days": 12}}, **changes)

    def clean_up(self) -> None:
        RecordingCleanup(self.config, self.stop_event).clean_up()

    def old_and_new(self) -> tuple[str, str, str, str]:
        """Two recordings on each disk, one of which has expired by now."""
        moved = self.record(20 * DAY), self.record(10 * DAY)
        self.move()
        self.later(700)
        self.assertEqual(self.places([*moved]), ["second", "second"])
        return *moved, self.record(19 * DAY), self.record(1 * DAY)

    def test_both_disks(self) -> None:
        ids = self.old_and_new()
        folder = os.path.dirname(self.path_of(ids[0]))
        self.clean_up()
        self.assertEqual([self.exists(id) for id in ids], [False, True, False, True])
        self.assertEqual(len(self.files(self.first)), 1)
        self.assertEqual(len(self.files(self.second)), 1)

        # with the folders of the hour and the day
        self.assertFalse(os.path.exists(os.path.dirname(os.path.dirname(folder))))
        self.assertTrue(os.path.exists(f"{self.there}/frigate.txt"))

    def test_second_disk_is_away(self) -> None:
        ids = self.old_and_new()
        self.unplug()
        self.clean_up()
        self.assertEqual([self.exists(id) for id in ids], [True, True, False, True])

        # what's older than the settings say is deleted once the disk is back
        self.plug_in()
        self.disk.check()
        self.clean_up()
        self.assertEqual([self.exists(id) for id in ids], [False, True, False, True])
        self.assertEqual(len(self.files(self.second)), 1)

    def test_second_disk_is_asleep(self) -> None:
        ids = self.old_and_new()
        self.configure(hour=3)
        self.disk._remember(last_run=time.time() - 5 * HOUR)

        with patch("frigate.second_disk.disk.look_at") as look:
            self.clean_up()
            look.assert_not_called()

        self.assertEqual([self.exists(id) for id in ids], [True, True, False, True])

        # it's awake after the next run
        self.disk._remember(last_run=time.time())
        self.clean_up()
        self.assertEqual([self.exists(id) for id in ids], [False, True, False, True])

    def test_previews_stay_as_long_as_the_recordings(self) -> None:
        self.record(20 * DAY)
        self.move()
        start = Recordings.get().start_time
        path = f"{self.root}/preview.mp4"
        Path(path).touch()
        Previews.insert(
            id="preview",
            camera="front_door",
            path=path,
            start_time=start - 60,
            end_time=start + 60,
            duration=120,
        ).execute()

        self.unplug()
        self.clean_up()
        self.assertTrue(os.path.exists(path))

        self.plug_in()
        self.disk.check()
        self.clean_up()
        self.assertFalse(os.path.exists(path))
        self.assertEqual(Previews.select().count(), 0)

    def test_camera_that_was_removed(self) -> None:
        ids = [self.record(20 * DAY, camera="garage"), self.record(9 * DAY)]
        self.move()
        self.later(700)
        ids.append(self.record(19 * DAY, camera="garage"))
        self.unplug()
        self.clean_up()
        self.assertEqual([self.exists(id) for id in ids], [True, True, False])

        self.plug_in()
        self.disk.check()
        self.clean_up()
        self.assertEqual([self.exists(id) for id in ids], [False, True, False])

    def test_disk_that_deletes_nothing(self) -> None:
        """Such as one that was damaged and is read-only now."""
        self.record(21 * DAY)
        ids = self.old_and_new()
        real = Path.unlink

        def unlink(path, missing_ok=False):
            if str(path).startswith(self.second):
                raise OSError(errno.EROFS, os.strerror(errno.EROFS))

            real(path, missing_ok=missing_ok)

        with (
            patch.object(Path, "unlink", unlink),
            self.assertLogs("frigate.record.cleanup", "ERROR") as logs,
        ):
            self.clean_up()

        self.assertEqual([self.exists(id) for id in ids], [True, True, False, True])
        self.assertEqual(len(logs.output), 1)


class TestOrphans(TwoDisks):
    """Files without a recording in the database, and recordings without a file."""

    def leftover(self, folder: str, place: str = "2026-01-02/03/yard/04.05.mp4") -> str:
        """A file that nobody knows."""
        path = f"{folder}/{place}"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(b"1234")
        os.utime(path, (0, 0))
        return path

    def sync(self, **options) -> SyncResult:
        result = sync_recordings(**options)
        self.assertIsNone(result.error)
        return result

    def some_on_both(self) -> list[str]:
        ids = [self.record(days * DAY) for days in (12, 11, 10, 9, 3, 2, 1)]
        self.move()
        self.later(700)
        return ids

    def test_both_disks(self) -> None:
        ids = self.some_on_both()
        os.unlink(self.path_of(ids[0]))
        os.unlink(self.path_of(ids[6]))
        files = [
            self.leftover(self.first),
            self.leftover(self.there),
            # Frigate was stopped while it copied this one
            self.leftover(self.there, "2026-01-02/03/yard/04.15.mp4.new"),
        ]
        others = [
            self.leftover(self.second, "photos/2026-01-02/03/beach/04.05.mp4"),
            self.leftover(self.there, "notes.txt"),
            self.leftover(self.there, "2026-01-02/03/yard/notes.txt"),
        ]

        result = self.sync(dry_run=True)
        self.assertEqual(sorted(result.orphan_paths), sorted(files))
        self.assertEqual(len(result.orphan_db_paths), 2)
        self.assertEqual(result.bytes_reclaimed, 12)
        self.assertTrue(all(os.path.exists(file) for file in files))

        result = self.sync()
        self.assertEqual(result.orphans_found, 5)
        self.assertEqual(result.orphans_deleted, 5)
        self.assertFalse(any(os.path.exists(file) for file in files))
        self.assertTrue(all(os.path.exists(file) for file in others))
        self.assertTrue(os.path.exists(f"{self.there}/frigate.txt"))
        self.assertEqual([self.exists(id) for id in ids], [False, *[True] * 5, False])
        self.assertEqual(self.sync().orphans_found, 0)

    def test_second_disk_is_away(self) -> None:
        ids = self.some_on_both()
        os.unlink(self.path_of(ids[6]))
        file = self.leftover(self.first)
        self.unplug()
        result = self.sync()
        self.assertEqual(result.orphan_paths, [file])
        self.assertEqual(result.orphans_deleted, 2)
        self.assertEqual([self.exists(id) for id in ids], [*[True] * 6, False])

    def test_unplugged_meanwhile(self) -> None:
        ids = self.some_on_both()
        self.sync()

        def is_missing(path):
            if not os.path.exists(f"{self.root}/unplugged"):
                self.unplug()

            return not os.path.exists(path)

        with patch("frigate.util.media._is_missing", side_effect=is_missing):
            self.assertEqual(self.sync().orphans_found, 0)

        self.assertEqual(Recordings.select().count(), len(ids))

    def test_disk_with_a_problem(self) -> None:
        """Something can't be read, but it isn't gone."""
        self.some_on_both()
        real = os.stat

        def stat(path, **options):
            if str(path).endswith(".mp4"):
                raise OSError(errno.EIO, os.strerror(errno.EIO))

            return real(path, **options)

        with patch("frigate.util.media.os.stat", side_effect=stat):
            self.assertEqual(self.sync(dry_run=True).orphan_db_paths, [])

    def test_originals_that_somebody_may_be_watching(self) -> None:
        ids = [self.record(10 * DAY), self.record(9 * DAY)]
        self.move()
        self.assertEqual(len(self.files(self.first)), 2)
        self.assertEqual(self.sync().orphans_found, 0)
        self.assertEqual(self.places(ids), ["second", "second"])
        self.assertEqual(len(self.files(self.first)), 2)

    def test_storage_pool(self) -> None:
        """What's on the second disk is the same as on the first one."""
        ids = [self.record(1 * DAY), self.record(2 * DAY), self.record(3 * DAY)]
        os.symlink(self.first, self.there)
        self.move()
        file = self.leftover(self.first)
        self.sync()
        self.assertEqual(self.places(ids), ["first"] * 3)
        self.assertFalse(os.path.exists(file))

    def test_just_saved(self) -> None:
        """The database doesn't know it yet."""
        file = self.leftover(self.first)
        os.utime(file)
        self.record(1 * DAY)
        self.assertEqual(self.sync().orphans_found, 0)
        self.assertTrue(os.path.exists(file))

    def test_every_page(self) -> None:
        missing = {0, 999, 1000, 1200, 2000, 2499}
        paths = [f"{self.first}/{number:04}.mp4" for number in range(2500)]

        for number, path in enumerate(paths):
            if number not in missing:
                Path(path).touch()

        rows = [
            {
                "id": str(number),
                "camera": "front_door",
                "path": path,
                "start_time": number,
                "end_time": number + 1,
                "duration": 1,
            }
            for number, path in enumerate(paths)
        ]

        for start in range(0, len(rows), 100):
            Recordings.insert_many(rows[start : start + 100]).execute()

        result = self.sync()
        self.assertEqual(
            result.orphan_db_paths, [paths[number] for number in sorted(missing)]
        )
        self.assertEqual(result.orphans_deleted, len(missing))
        self.assertEqual(Recordings.select().count(), 2500 - len(missing))

    def test_nearly_everything_is_missing(self) -> None:
        """That's rather a wrong setting than a loss."""
        ids = self.some_on_both()

        for id in ids[:5]:
            os.unlink(self.path_of(id))

        self.assertTrue(self.sync().aborted)
        self.assertEqual(Recordings.select().count(), 7)
        self.assertEqual(self.sync(force=True).orphans_deleted, 5)
        self.assertEqual(Recordings.select().count(), 2)


class TestFullDisk(TwoDisks):
    """The oldest recordings go if the first disk gets full and nothing can move."""

    def setUp(self) -> None:
        super().setUp()
        self.ids = [self.record(10 * DAY, size=0.3)]
        self.move()
        self.later(700)
        self.unplug()
        self.ids += [self.record(age * DAY, size=0.3) for age in range(9, 0, -1)]
        self.disk.check()

    def test_frees_the_first_disk(self) -> None:
        self.storage.reduce_storage_consumption()
        self.assertEqual(
            [self.exists(id) for id in self.ids], [True, *[False] * 4, *[True] * 5]
        )
        self.assertFalse(self.storage.retention_unmet)

    def test_a_file_that_stays(self) -> None:
        broken = self.path_of(self.ids[2])
        real = Path.unlink

        def unlink(path, missing_ok=False):
            if str(path) == broken:
                raise OSError(errno.EIO, os.strerror(errno.EIO))

            real(path, missing_ok=missing_ok)

        with (
            patch.object(Path, "unlink", unlink),
            self.assertLogs("frigate.storage", "ERROR"),
        ):
            self.storage.reduce_storage_consumption()

        self.assertEqual(
            [self.exists(id) for id in self.ids],
            [True, False, True, *[False] * 3, *[True] * 4],
        )

    def test_a_disk_that_deletes_nothing(self) -> None:
        with (
            patch("frigate.storage.clear_and_unlink", side_effect=PermissionError) as f,
            self.assertLogs("frigate.storage", "ERROR"),
        ):
            self.record(9.5 * DAY)
            self.record(9.6 * DAY)
            self.storage.reduce_storage_consumption()

        self.assertEqual(f.call_count, 10)
        self.assertTrue(self.storage.retention_unmet)


class TestCameraRemoval(TwoDisks):
    def recordings(self) -> tuple[list[str], list[str]]:
        """Those of a camera that will be removed, and those of another one."""
        gone = [
            self.record(10 * DAY, camera="back_door"),
            self.record(9 * DAY, camera=f"back_door{SUB_CACHE_TAG}"),
        ]
        others = [self.record(10 * DAY), self.record(1 * DAY)]
        Recordings.update(camera="back_door").where(
            Recordings.camera == f"back_door{SUB_CACHE_TAG}"
        ).execute()
        self.move()
        gone.append(self.record(1 * DAY, camera="back_door"))
        return gone, others

    def remove(self) -> int:
        with (
            patch("frigate.util.camera_cleanup.CLIPS_DIR", f"{self.root}/clips"),
            patch("frigate.util.camera_cleanup.THUMB_DIR", f"{self.root}/thumbs"),
        ):
            counts, _ = cleanup_camera_db("back_door")
            cleanup_camera_files("back_door", [])
            return counts["recordings"]

    def test_both_disks(self) -> None:
        gone, others = self.recordings()
        self.assertEqual(self.remove(), 3)
        self.assertEqual([self.exists(id) for id in gone], [False] * 3)
        self.assertEqual(self.places(others), ["second", "first"])
        files = self.files(self.first) + self.files(self.second)
        self.assertTrue(files)
        self.assertFalse([file for file in files if "back_door" in file])

    def test_second_disk_is_away(self) -> None:
        gone, others = self.recordings()
        self.unplug()
        self.disk.check()
        self.assertEqual(self.remove(), 1)
        self.assertEqual([self.exists(id) for id in gone], [True, True, False])
        self.plug_in()
        self.disk.check()

        # They are deleted now that the camera isn't there any more
        self.config.record.continuous.days = 5
        del self.config.cameras["back_door"]
        RecordingCleanup(self.config, self.stop_event).clean_up()
        self.assertEqual([self.exists(id) for id in gone], [False] * 3)
        self.assertFalse([f for f in self.files(self.second) if "back_door" in f])
