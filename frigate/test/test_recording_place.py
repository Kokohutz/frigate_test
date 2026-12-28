"""Recordings go to the folder that somebody has chosen, or at least to the standard one."""

import datetime
import errno
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from frigate.config import FrigateConfig
from frigate.config.camera.record import RecordConfig
from frigate.models import Recordings
from frigate.record.cleanup import RecordingCleanup
from frigate.record.maintainer import RecordingMaintainer, SegmentInfo
from frigate.recording_place import (
    recordings_folder,
    set_places,
    set_recordings_folder,
)
from frigate.recording_place.places import RecordingPlaces
from frigate.second_disk import other_folders, out_of_reach
from frigate.second_disk.folder import MARKER, Mount, Problem
from frigate.storage import StorageMaintainer
from frigate.test.const import TEST_DB
from frigate.test.two_disks import DAY, HOUR, TwoDisks
from frigate.util.media import sync_recordings


class TestRecordingPlace(TwoDisks):
    """The standard folder is self.first, the chosen one is on the disk self.other."""

    def setUp(self):
        super().setUp()
        self.other = f"{self.root}/other"
        os.makedirs(self.other)
        # disks aren't found next to the database
        self.database = f"{self.root}/config/frigate.db"
        os.makedirs(os.path.dirname(self.database))
        os.symlink(os.path.abspath(TEST_DB), self.database)
        self.capacity[self.other] = self.capacity[f"{self.other}/recordings"] = 5000.0
        self.places_file = f"{self.root}/recording_places.json"
        self.config_file = f"{self.root}/config.yml"
        environment = patch.dict(os.environ, {"CONFIG_FILE": self.config_file})
        environment.start()
        self.addCleanup(environment.stop)

        for name, value in {
            "frigate.recording_place.places.STATE_FILE": self.places_file,
            "frigate.recording_place.places.space_of": self.space_of,
            "frigate.recording_place.places.raise_notice": self._raise_notice,
            "frigate.recording_place.places.resolve_notice": self._resolve_notice,
            "frigate.second_disk.folder.get_mounts": lambda: [
                Mount("/", "0:1", "ext4", False),
                Mount(self.second, "0:2", "ext4", False),
                Mount(self.other, "0:3", "ext4", False),
            ],
        }.items():
            patcher = patch(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.addCleanup(set_places, None)
        self.addCleanup(set_recordings_folder, None)

    def choose(self, folder: str = "", **second_disk) -> str:
        """Save another folder, and start Frigate again."""
        second_disk = {"enabled": False, "path": ""} | second_disk
        self.save(folder)
        self.config = self.make_config(record={"path": folder}, **second_disk)
        self.config.database.path = self.database
        self.disk = self.start_frigate()
        self.chosen = RecordingPlaces(lambda: self.config)
        folder = self.chosen.decide()
        set_places(self.chosen)
        self.assertEqual(folder, recordings_folder())
        return folder

    def save(self, folder: str) -> None:
        """Save another folder, without starting again."""
        with open(self.config_file, "w") as file:
            json.dump({"record": {"path": folder} if folder else None}, file)

    def record_here(self, age: float, **fields) -> str:
        """A recording in the folder where they go now."""
        id = self.record(age, **fields)
        old = self.path_of(id)
        new = old.replace(self.first, recordings_folder(), 1)

        if new != old:
            os.makedirs(os.path.dirname(new), exist_ok=True)
            shutil.move(old, new)
            Recordings.update(path=new).where(Recordings.id == id).execute()

        return id

    def test_the_standard_folder(self):
        self.assertEqual(self.choose(), self.first)
        self.assertEqual(other_folders(), [])
        self.assertEqual(out_of_reach(), [])
        self.assertFalse(os.path.exists(self.places_file))

    def test_another_folder(self):
        self.assertEqual(self.choose(self.other), f"{self.other}/recordings")
        self.assertIsNone(self.chosen.problem)
        self.assertTrue(os.path.exists(f"{self.other}/recordings/{MARKER}"))
        self.assertEqual(other_folders(), [f"{self.other}/recordings"])
        # and it's still the right one after a restart
        self.assertEqual(self.choose(self.other), f"{self.other}/recordings")

    def test_a_folder_that_is_not_there(self):
        self.assertEqual(self.choose(f"{self.root}/nothing"), self.first)
        self.assertEqual(self.chosen.problem, Problem.not_found)
        self.chosen.check()
        self.assertIn("recording_place_problem", self.notices)

    def test_a_disk_that_is_not_connected(self):
        self.choose(self.other)
        id = self.record_here(HOUR)
        os.rename(self.other, f"{self.root}/away")
        os.mkdir(self.other)

        self.assertEqual(self.choose(self.other), self.first)
        self.assertEqual(self.chosen.problem, Problem.missing)
        self.assertEqual(out_of_reach(), [f"{self.other}/recordings"])
        # nothing is made in the empty folder
        self.assertEqual(os.listdir(self.other), [])

        # it's not forgotten that there are recordings
        sync_recordings(force=True)
        self.assertTrue(self.exists(id))

        os.rmdir(self.other)
        os.rename(f"{self.root}/away", self.other)
        self.assertEqual(self.choose(self.other), f"{self.other}/recordings")
        self.assertEqual(out_of_reach(), [])
        self.chosen.check()
        self.assertNotIn("recording_place_problem", self.notices)

    def test_recordings_of_another_frigate(self):
        self.choose(self.other)
        os.unlink(self.places_file)
        self.assertEqual(self.choose(self.other), self.first)
        self.assertEqual(self.chosen.problem, Problem.foreign)

    def test_a_lost_file_with_the_state(self):
        """The database still knows the folder."""
        self.choose(self.other)
        self.record_here(HOUR)
        os.unlink(self.places_file)
        self.assertEqual(self.choose(self.other), f"{self.other}/recordings")

    def test_a_disk_that_cannot_be_written(self):
        with patch(
            "frigate.recording_place.places.write_marker",
            side_effect=OSError(errno.EIO, "Input/output error"),
        ):
            self.assertEqual(self.choose(self.other), self.first)

        self.assertEqual(self.chosen.problem, Problem.failed)
        self.assertEqual(self.chosen.detail, "Input/output error")

    def test_old_recordings_stay_and_are_cleaned_up(self):
        self.choose()
        old, older = self.record_here(HOUR), self.record_here(20 * DAY)
        self.choose(self.other)
        new, expired = self.record_here(60), self.record_here(19 * DAY)
        paths = [self.path_of(id) for id in (older, expired)]

        RecordingCleanup(self.config, self.stop_event).clean_up()
        self.assertTrue(self.exists(old) and self.exists(new))
        self.assertFalse(self.exists(older) or self.exists(expired))

        for path in paths:
            self.assertFalse(os.path.exists(os.path.dirname(path)))

    def test_back_to_the_standard_folder(self):
        self.choose(self.other)
        there, expired = self.record_here(HOUR), self.record_here(20 * DAY)
        self.assertEqual(self.choose(), self.first)
        path = self.path_of(expired)
        RecordingCleanup(self.config, self.stop_event).clean_up()
        self.assertTrue(self.exists(there))
        self.assertFalse(self.exists(expired) or os.path.exists(path))

    def test_files_that_nobody_knows(self):
        self.choose()
        self.record_here(5 * HOUR)
        self.choose(self.other)
        known, lost = self.record_here(4 * HOUR), self.record_here(3 * HOUR)
        path = self.path_of(lost)
        Recordings.delete().where(Recordings.id == lost).execute()
        hour_ago = time.time() - HOUR
        os.utime(path, (hour_ago, hour_ago))
        # somebody else's
        Path(self.other, "recordings", "notes.txt").write_text("mine")

        result = sync_recordings(force=True)
        self.assertEqual(result.orphan_paths, [path])
        self.assertTrue(os.path.exists(self.path_of(known)))
        self.assertTrue(os.path.exists(f"{self.other}/recordings/notes.txt"))
        self.assertTrue(os.path.exists(f"{self.other}/recordings/{MARKER}"))

    def test_a_full_disk_only_loses_its_own_recordings(self):
        self.choose()
        old = self.record_here(10 * HOUR, size=2)
        self.choose(self.other)
        new = self.record_here(5 * HOUR, size=2)
        storage = StorageMaintainer(self.config, self.stop_event, lambda: self.config)
        storage.expected_hourly_bandwidth = lambda: 1.0
        storage.reduce_storage_consumption()
        self.assertTrue(self.exists(old))
        self.assertFalse(self.exists(new))

        # clips still go to the standard disk, which may be full, too
        storage.check_storage_needs_cleanup = lambda folder=None: folder is not None
        storage._keep_former_disk_usable()
        self.assertFalse(self.exists(old))

    def test_older_recordings_still_move(self):
        self.choose(self.other, enabled=True, path=self.second)
        old, new = self.record_here(10 * DAY), self.record_here(HOUR)
        self.move()
        self.assertEqual(self.place_of(old), "second")
        self.assertTrue(self.path_of(new).startswith(self.other))

    def test_the_second_disk_can_become_the_first(self):
        self.choose("", enabled=True, path=self.second)
        id = self.record_here(10 * DAY)
        self.move()
        self.assertEqual(self.place_of(id), "second")

        self.assertEqual(self.choose(self.second), self.there)
        self.assertIsNone(self.chosen.problem)
        self.assertIsNone(self.disk.folder)
        self.assertEqual(other_folders(), [self.there])
        self.assertEqual(out_of_reach(), [])

    def test_what_the_web_app_gets(self):
        self.choose()
        self.record_here(HOUR, size=3)
        status = self.chosen.status()
        first = os.path.dirname(self.first)
        self.assertEqual(status["path"], first)
        self.assertEqual(status["chosen"], first)
        self.assertFalse(status["needs_restart"])
        self.assertEqual([place["path"] for place in status["places"]], [first])
        self.assertEqual(status["places"][0]["size"], 3)
        self.assertIn(self.other, [disk["path"] for disk in status["disks"]])

        # saving it changes the file, but not the running configuration
        self.save(f"{self.other}/")
        status = self.chosen.status()
        self.assertTrue(status["needs_restart"])
        self.assertEqual((status["path"], status["chosen"]), (first, self.other))

        # somebody is in the middle of editing the file
        with open(self.config_file, "w") as file:
            file.write("record: [")
        self.assertFalse(self.chosen.status()["needs_restart"])

        self.choose(self.other)
        status = self.chosen.status()
        self.assertEqual(status["path"], self.other)
        self.assertEqual(
            [place["path"] for place in status["places"]], [self.other, first]
        )

        self.save("")
        status = self.chosen.status()
        self.assertTrue(status["needs_restart"])
        self.assertEqual(status["chosen"], first)
        json.dumps(status)


class TestSavingSegments(unittest.IsolatedAsyncioTestCase):
    """A chosen folder that fails never costs any footage."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.standard, self.chosen = f"{self.root}/standard", f"{self.root}/chosen"
        os.mkdir(self.standard)
        os.mkdir(self.chosen)
        patcher = patch("frigate.recording_place.RECORD_DIR", self.standard)
        patcher.start()
        self.addCleanup(patcher.stop)
        set_recordings_folder(self.chosen)
        self.addCleanup(set_recordings_folder, None)
        self.maintainer = RecordingMaintainer.__new__(RecordingMaintainer)
        self.maintainer.folder_failed_at = None
        self.maintainer.end_time_cache = {}
        self.maintainer.unreadable_segments = {}
        self.minute = 0

    async def save(self, saver) -> str:
        """The folder that a segment goes to."""
        self.minute += 1
        name = f"front_door@202606101430{self.minute:02}+0000.mp4"
        cache_path = f"{self.root}/{name}"
        Path(cache_path).write_bytes(b"0" * 100)
        start = datetime.datetime(2026, 6, 10, 14, 30, self.minute, tzinfo=datetime.UTC)

        with patch("frigate.record.maintainer.save_with_index_first", saver):
            row = await self.maintainer.move_segment(
                "front_door",
                "main",
                start,
                start + datetime.timedelta(seconds=10),
                10.0,
                cache_path,
                SegmentInfo(0, 0, 0, 0),
            )

        path = row["path"]
        self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(cache_path))
        return path.split("/2026")[0]

    @staticmethod
    def copy(source, target, _start):
        shutil.copy(source, target)

    async def test_goes_to_the_chosen_folder(self):
        self.assertEqual(await self.save(self.copy), self.chosen)

    async def test_the_disk_fails(self):
        def fail(source, target, start):
            if target.startswith(self.chosen):
                raise OSError(errno.EIO, "Input/output error")
            self.copy(source, target, start)

        with self.assertLogs("frigate.record.maintainer", "ERROR") as logs:
            self.assertEqual(await self.save(fail), self.standard)

        self.assertIn("Input/output error", logs.output[0])
        # it isn't tried again for a while, and then it is
        self.assertEqual(await self.save(self.copy), self.standard)
        self.maintainer.folder_failed_at -= 301
        self.assertEqual(await self.save(self.copy), self.chosen)

    async def test_the_disk_is_still_gone_later(self):
        shutil.rmtree(self.chosen)
        Path(self.chosen).write_text("not a folder")
        self.assertEqual(await self.save(self.copy), self.standard)
        self.maintainer.folder_failed_at -= 301
        self.assertEqual(await self.save(self.copy), self.standard)

    async def test_the_disk_never_answers(self):
        answer = threading.Event()
        self.addCleanup(answer.set)

        def hang(source, target, start):
            if target.startswith(self.chosen):
                answer.wait(10)
            else:
                self.copy(source, target, start)

        with patch("frigate.record.maintainer.FOLDER_SAVE_TIMEOUT", 0.1):
            started = time.monotonic()
            self.assertEqual(await self.save(hang), self.standard)
            self.assertLess(time.monotonic() - started, 5)


class TestRecordingPlaceConfig(unittest.TestCase):
    def test_path(self):
        for text, path in {
            "": "",
            " /media/disk2/ ": "/media/disk2",
            "/media/frigate": "",
            "/media/frigate/recordings/": "",
        }.items():
            self.assertEqual(RecordConfig(path=text).path, path)

    def test_both_disks_are_the_same(self):
        with self.assertRaisesRegex(ValueError, "can't both go to /media/disk2"):
            FrigateConfig(
                mqtt={"enabled": False},
                cameras={},
                record={"path": "/media/disk2"},
                second_disk={"enabled": True, "path": "/media/disk2"},
            )
