"""Older recordings move to a second disk, and none may ever get lost."""

import errno
import json
import os
import shutil
import threading
import time
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from frigate.models import Event, Recordings
from frigate.second_disk import deleting_recordings, out_of_reach
from frigate.second_disk.disk import Problem, last_time
from frigate.second_disk.folder import write_marker
from frigate.stats.util import stats_snapshot
from frigate.test.two_disks import DAY, HOUR, TwoDisks

EIO = OSError(errno.EIO, "Input/output error")
FULL = OSError(errno.ENOSPC, "No space left on device")


class TestMoving(TwoDisks):
    def test_older_recordings_move(self):
        old = [self.record(10 * DAY), self.record(8 * DAY, camera="back_door")]
        new = [self.record(6 * DAY), self.record(60)]
        self.move()

        self.assertIsNone(self.disk.problem)
        self.assertEqual(self.places(old), ["second", "second"])
        self.assertEqual(self.places(new), ["first", "first"])

    def test_paths_stay_the_same_below_the_new_folder(self):
        id = self.record(10 * DAY)
        before = self.path_of(id)
        self.move()
        self.assertEqual(
            self.path_of(id),
            before.replace(self.first, self.there),
        )

    def test_originals_go_later(self):
        """Somebody may be watching them."""
        old, new = self.record(10 * DAY), self.record(60)
        original = self.path_of(old)
        self.move()
        self.assertTrue(os.path.exists(original))

        self.later(500)
        self.assertTrue(os.path.exists(original))

        self.later(200)
        self.assertFalse(os.path.exists(original))
        # with its folders
        self.assertEqual(len(os.listdir(self.first)), 1)
        self.assertEqual(self.places([old, new]), ["second", "first"])

    def test_originals_go_sooner_if_the_room_is_needed(self):
        original = self.path_of(self.record(10 * DAY))
        self.move()
        self.capacity[self.first] = 1

        self.later(50)
        self.assertTrue(os.path.exists(original))
        self.later(20)
        self.assertFalse(os.path.exists(original))

    def test_folders_of_today_stay(self):
        """A new recording may be about to go there."""
        self.configure(after_days=0, record={"expire_interval": 1})
        ids = [self.record(3 * HOUR), self.record(5 * DAY)]
        folders = [os.path.dirname(self.path_of(id)) for id in ids]
        self.move()
        self.later(700)

        self.assertEqual(self.places(ids), ["second", "second"])
        day = os.path.dirname(os.path.dirname(folders[0]))
        now = time.gmtime()

        if day.endswith(time.strftime("%Y-%m-%d", now)):
            self.assertTrue(os.path.isdir(folders[0]))

        self.assertFalse(os.path.exists(folders[1]))

    def test_a_lot(self):
        ids = [self.record(9 * DAY - 10 * i, size=0.01) for i in range(130)]
        self.move()
        self.assertEqual(self.places(ids), ["second"] * 130)
        self.assertEqual(self.disk.status()["last"]["moved"], 130)

    def test_numbers_follow_what_moves(self):
        """They are only counted now and then."""
        old = [self.record(9 * DAY - 10 * i, size=1) for i in range(120)]
        self.record(60, size=1)
        self.assertEqual(self.numbers(), {"first": 121, "due": 120, "second": 0})
        seen = []
        real = self.disk._mover.tidy_up

        def tidy_up():
            seen.append(self.numbers())
            real()

        with patch.object(self.disk._mover, "tidy_up", side_effect=tidy_up):
            self.move()

        self.assertGreater(len(seen), 1)
        self.assertLess(seen[0]["second"], 120)

        for numbers in seen:
            self.assertEqual(numbers["first"] + numbers["second"], 121)
            self.assertEqual(numbers["due"] + numbers["second"], 120)

        self.assertEqual(seen[-1], {"first": 1, "due": 0, "second": 120})
        self.assertEqual(self.numbers(), seen[-1])
        self.assertEqual(self.places(old), ["second"] * 120)

        # the originals are still there
        status = self.disk.status()
        self.assertEqual(status["first"]["size"], 121)
        self.assertEqual(status["second"]["size"], 120)
        self.later(700)
        self.assertEqual(self.disk.status()["first"]["size"], 1)

    def numbers(self) -> dict[str, int]:
        status = self.disk.status()
        return {name: status[name]["count"] for name in ("first", "due", "second")}

    def test_new_recordings_come_and_go_meanwhile(self):
        """Somebody deletes a recording while it's being copied."""
        ids = [self.record(9 * DAY), self.record(8 * DAY)]
        real = self.disk._mover._copier.copy

        def copy(path, target):
            size = real(path, target)

            if ids[0] in Recordings.get(Recordings.path == path).id:
                Recordings.delete().where(Recordings.id == ids[0]).execute()

            return size

        with patch.object(self.disk._mover._copier, "copy", side_effect=copy):
            self.move()

        self.assertEqual(self.place_of(ids[1]), "second")
        self.assertEqual(len(self.files(self.there)), 1)

    def test_what_is_deleted_soon_doesnt_move(self):
        """The cutoff is a bit later than the one for deleting recordings."""
        self.configure(after_days=1, record={"expire_interval": 60})
        id = self.record(DAY + 30 * 60)
        self.move()
        self.assertEqual(self.place_of(id), "first")

    def test_missing_and_damaged_files_dont_stop_it(self):
        gone, damaged, good = (self.record(age * DAY) for age in (10, 9, 8))
        os.unlink(self.path_of(gone))
        damaged_path = self.path_of(damaged)
        real = os.open

        def open_file(path, *args, **kwargs):
            if path == damaged_path:
                raise EIO

            return real(path, *args, **kwargs)

        with (
            patch("frigate.second_disk.copier.os.open", side_effect=open_file),
            self.assertLogs("frigate.second_disk.mover", "WARNING") as logs,
        ):
            self.move()
            self.move()

        self.assertEqual(self.place_of(good), "second")
        self.assertTrue(self.path_of(gone).startswith(self.first))
        self.assertEqual(self.place_of(damaged), "first")
        # it isn't tried over and over again
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(self.disk._mover.due()[0], 0)

    def test_never_replaces_another_recording(self):
        """The clock was set back, so there are two recordings of the same time."""
        first = self.record(10 * DAY)
        self.move()
        self.later(700)

        with patch.object(self, "path_of", wraps=self.path_of):
            Recordings.update(id="first").where(Recordings.id == first).execute()

        second = self.record(10 * DAY)

        with self.assertLogs("frigate.second_disk.mover", "WARNING"):
            self.move()

        self.assertEqual(self.place_of(second), "first")
        self.assertTrue(self.path_of("first").startswith(self.second))
        self.assertTrue(os.path.exists(self.path_of("first")))

    def test_switched_off(self):
        self.configure(enabled=False)
        id = self.record(10 * DAY)
        self.move()
        self.assertEqual(self.place_of(id), "first")
        # not even the disk gets touched
        self.assertEqual(os.listdir(self.second), [])
        self.assertFalse(os.path.exists(self.state_file))

    def test_stops_when_its_switched_off(self):
        ids = [self.record(9 * DAY - 10 * i, size=0.01) for i in range(120)]
        real = self.disk._mover._point_to_copies

        def point(*args):
            real(*args)
            self.configure(enabled=False)

        with patch.object(self.disk._mover, "_point_to_copies", side_effect=point):
            self.move()

        self.assertEqual(self.places(ids), ["second"] * 50 + ["first"] * 70)

    def test_stops_with_frigate(self):
        ids = [self.record(9 * DAY - 10 * i, size=0.01) for i in range(60)]
        real = self.disk._mover._copier.copy

        def copy(*args):
            self.stop_event.set()
            return real(*args)

        with patch.object(self.disk._mover._copier, "copy", side_effect=copy):
            self.move()

        # what's copied counts
        self.assertEqual(self.places(ids), ["second"] + ["first"] * 59)

    def test_waits_for_somebody_who_deletes(self):
        self.disk.check()
        id = self.record(10 * DAY)

        with deleting_recordings():
            self.disk.check()
            time.sleep(0.1)
            self.assertEqual(self.place_of(id), "first")

        self.wait()
        self.assertEqual(self.place_of(id), "second")


class TestRoom(TwoDisks):
    def setUp(self):
        super().setUp()
        patcher = patch("frigate.second_disk.mover.BATCH", 1)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_moves_early_if_the_first_disk_gets_full(self):
        """With less than three hours left, until there's room for six again."""
        ids = [self.record((6 - i / 10) * DAY, size=0.5) for i in range(20)]
        self.capacity[self.first] = 12.5
        self.assertAlmostEqual(self.space_of(self.first).free, 2.5, 1)
        runs = self.watch_runs()
        self.move()
        self.assertEqual(self.places(ids), ["second"] * 7 + ["first"] * 13)
        self.assertTrue(runs[-1]["is_early"])
        self.assertAlmostEqual(runs[-1]["size"], 3.5, 1)

    def test_whats_old_enough_isnt_early(self):
        """Even if the first disk gets full at that moment."""
        ids = [self.record((20 - i) * DAY, size=0.5) for i in range(8)]
        self.capacity[self.first] = 4.5
        self.assertAlmostEqual(self.space_of(self.first).free, 0.5, 1)
        self.record(DAY, size=0.1)
        runs = self.watch_runs()

        with patch("frigate.second_disk.mover.BATCH", 4):
            self.move()

        self.assertEqual(self.places(ids), ["second"] * 8)
        self.assertFalse(runs[0]["is_early"])
        # there still isn't enough room, so this one moves as well
        self.assertTrue(runs[-1]["is_early"])

    def watch_runs(self) -> list:
        """What the page shows while recordings move."""
        seen = []
        real = self.disk._mover.tidy_up

        def tidy_up():
            if run := self.disk.status()["run"]:
                seen.append(run)

            real()

        patcher = patch.object(self.disk._mover, "tidy_up", side_effect=tidy_up)
        patcher.start()
        self.addCleanup(patcher.stop)
        return seen

    def test_stays_if_theres_room(self):
        ids = [self.record((6 - i / 10) * DAY, size=0.5) for i in range(20)]
        self.capacity[self.first] = 13.5
        self.move()
        self.assertEqual(self.places(ids), ["first"] * 20)

    def test_limit_for_the_first_disk(self):
        self.configure(first_max_gb=1)
        ids = [self.record((6 - i / 10) * DAY, segment_size=100) for i in range(12)]
        self.move()
        # 5 % less, so it doesn't start again with the next recording
        self.assertEqual(self.places(ids), ["second"] * 3 + ["first"] * 9)

    def test_nothing_is_deleted_as_long_as_the_first_disk_has_room(self):
        self.capacity[self.second] = 3.1
        ids = [self.record((20 - i) * DAY, size=0.5) for i in range(8)]
        self.move()

        # one MiB always stays free
        self.assertEqual(self.places(ids), ["second"] * 4 + ["first"] * 4)
        self.assertTrue(self.disk.status()["is_full"])
        self.assertFalse(self.disk.status()["are_both_full"])
        self.assertIsNone(self.disk.problem)
        self.assertEqual(self.notices, {})

    def test_the_oldest_are_deleted_if_both_are_full(self):
        self.capacity[self.second] = 3.1
        ids = [self.record((20 - i) * DAY, size=0.5) for i in range(8)]
        self.insert_event(ids[0])
        self.insert_event(ids[7])
        self.move()
        self.later(700)
        self.capacity[self.first] = 4
        self.move()

        there = {recording.id for recording in Recordings.select()}
        # there has to be room for six hours on the first disk, which only has four
        self.assertEqual(there, set(ids[4:]))
        self.assertEqual(self.places(ids[4:]), ["second"] * 4)
        self.assertFalse(Event.get(Event.id == ids[0]).has_clip)
        self.assertTrue(Event.get(Event.id == ids[7]).has_clip)
        self.assertEqual(self.notices, {"second_disk_full": {}})
        self.assertTrue(self.disk.status()["are_both_full"])

        # somebody has made room there
        self.capacity[self.second] = 100
        self.record(9 * DAY)
        self.move()
        self.assertEqual(self.notices, {})
        self.assertFalse(self.disk.status()["are_both_full"])
        self.assertFalse(self.disk.status()["is_full"])

    def test_plans_less_if_there_isnt_room_for_all(self):
        self.capacity = {self.first: 8.5, self.second: 3.1}

        for i in range(16):
            self.record((30 - i) * DAY, size=0.5)

        runs = self.watch_runs()

        with patch("frigate.second_disk.mover.BATCH", 2):
            self.move()

        # what's old enough takes 8 MiB, but only 5.5 have to leave the first disk
        self.assertAlmostEqual(runs[0]["size"], 5.5, 1)
        self.assertAlmostEqual(runs[-1]["size"], 6, 1)
        self.assertAlmostEqual(runs[-1]["moved_size"], 6, 1)

    def test_only_plans_what_fits(self):
        self.capacity[self.second] = 3.1

        for i in range(8):
            self.record((20 - i) * DAY, size=0.5)

        runs = self.watch_runs()
        self.move()
        self.assertEqual([run["size"] for run in runs], [2.1] * 4)
        self.assertAlmostEqual(runs[-1]["moved_size"], 2, 1)

    def test_somebody_makes_room_on_the_first_disk(self):
        ids = [self.record((20 - i) * DAY, size=0.5) for i in range(8)]
        self.capacity = {self.first: 4.5, self.second: 3.1}
        self.move()
        self.later(700)
        self.assertEqual(self.notices, {"second_disk_full": {}})

        # as long as it's only a bit, that's the usual up and down
        self.capacity[self.first] = 12
        self.record(9 * DAY, size=0.5)
        self.move()
        self.assertTrue(self.disk.status()["are_both_full"])
        self.assertEqual(self.notices, {"second_disk_full": {}})

        self.capacity[self.first] = 16
        self.move()
        status = self.disk.status()
        self.assertFalse(status["are_both_full"])
        self.assertTrue(status["is_full"])
        self.assertEqual(self.notices, {})
        self.assertFalse(self.exists(ids[0]))

    def test_both_are_still_full_after_a_restart(self):
        for i in range(8):
            self.record((20 - i) * DAY, size=0.5)

        self.capacity = {self.first: 4.5, self.second: 3.1}
        self.move()
        self.later(700)
        self.disk = self.start_frigate()
        self.assertTrue(self.disk.status()["are_both_full"])

        self.capacity[self.first] = 16
        self.move()
        self.assertFalse(self.disk.status()["are_both_full"])
        self.assertEqual(self.notices, {})

    def test_full_disks_dont_matter_without_the_second_one(self):
        self.capacity = {self.first: 4, self.second: 3.1}

        for i in range(12):
            self.record((20 - i) * DAY, size=0.5)

        for _ in range(3):
            self.move()
            self.later(700)

        self.assertEqual(self.notices, {"second_disk_full": {}})
        self.configure(enabled=False)
        self.disk.check()
        self.assertEqual(self.notices, {})

    def insert_event(self, id):
        recording = Recordings.get(Recordings.id == id)
        Event.insert(
            id=id,
            label="person",
            camera=recording.camera,
            start_time=recording.start_time + 1,
            end_time=recording.start_time + 2,
            top_score=1,
            score=1,
            false_positive=False,
            zones=[],
            thumbnail="",
            region=[],
            box=[],
            area=0,
            has_clip=True,
            has_snapshot=True,
        ).execute()

    def test_limit_for_the_second_disk(self):
        ids = [self.record((20 - i) * DAY, segment_size=300) for i in range(6)]
        self.move()
        self.assertEqual(self.places(ids), ["second"] * 6)
        self.assertIsNone(self.disk.problem)

        # it applies to what's there, too
        self.configure(max_gb=1)
        self.move()
        self.assertEqual(
            [recording.id for recording in Recordings.select().order_by("start_time")],
            ids[3:],
        )

        # and what doesn't fit stays on the first disk
        id = self.record(9 * DAY, segment_size=300)
        self.move()
        self.assertEqual(self.places(ids[3:] + [id]), ["second"] * 3 + ["first"])
        self.assertTrue(self.disk.status()["is_full"])
        # just as somebody wanted it
        self.assertEqual(self.notices, {})

    def test_a_quota_that_cant_be_seen(self):
        """It's only noticed when copying fails."""
        ids = [self.record((20 - i) * DAY, size=0.5) for i in range(3)]
        self.move()
        self.later(700)
        ids.append(self.record(9 * DAY, size=0.5))
        self.capacity[self.first] = 3

        real = self.disk._mover._copier.copy

        def copy(path, target):
            if len(self.files(self.there)) >= 3:
                raise FULL

            return real(path, target)

        with patch.object(self.disk._mover._copier, "copy", side_effect=copy):
            self.move()

        self.assertEqual(Recordings.select().count(), 2)
        self.assertEqual(self.places(ids[2:]), ["second"] * 2)
        self.assertIsNone(self.disk.problem)

    def test_a_disk_that_never_takes_anything_doesnt_cost_all_recordings(self):
        ids = [self.record((20 - i) * DAY, size=0.5) for i in range(5)]
        self.move()
        self.later(700)
        ids.append(self.record(9 * DAY, size=0.5))
        self.capacity[self.first] = 3

        with patch.object(self.disk._mover._copier, "copy", side_effect=FULL):
            for _ in range(5):
                self.move()

        self.assertEqual(self.places(ids[2:]), ["second"] * 3 + ["first"])

        # it does take something again
        self.move()
        self.assertEqual(self.places(ids[2:]), ["second"] * 4)

    def test_faster_if_the_room_is_needed(self):
        self.record(10 * DAY)
        self.move()
        self.assertEqual(self.disk._mover._copier.rate, 25)
        self.record(9 * DAY)
        self.capacity[self.first] = 2
        self.move()
        self.assertEqual(self.disk._mover._copier.rate, 100)


class TestCrashes(TwoDisks):
    """The power fails, or somebody kills Frigate."""

    class Crash(BaseException):
        pass

    def crash(self, where):
        """Frigate dies in this function of the mover while it moves recordings."""
        # nothing is that old
        self.configure(after_days=3650)
        self.move()
        self.configure()

        def die(*args, **kwargs):
            raise self.Crash

        with patch(where, side_effect=die), patch("threading.excepthook"):
            self.move()

        self.disk = self.start_frigate()

    def check_everything_moved(self, ids):
        self.move()
        self.assertEqual(self.places(ids), ["second"] * len(ids))
        self.later(700)
        self.assertEqual(self.files(self.first), [])
        self.assertEqual(
            sorted(
                f"{self.second}/recordings/{file}" for file in self.files(self.there)
            ),
            sorted(self.path_of(id) for id in ids),
        )

    def test_while_copying(self):
        ids = [self.record(10 * DAY), self.record(9 * DAY)]

        unlink = os.unlink

        def keep_unfinished(path):
            """Nothing tidies up any more after that."""
            if not str(path).endswith(".new"):
                unlink(path)

        with patch("frigate.second_disk.copier.os.unlink", side_effect=keep_unfinished):
            self.crash("frigate.second_disk.copier.os.fsync")

        self.assertEqual([name[-4:] for name in self.files(self.there)], [".new"])
        self.assertEqual(self.places(ids), ["first", "first"])
        self.check_everything_moved(ids)

    def test_before_the_database_knows(self):
        ids = [self.record(10 * DAY), self.record(9 * DAY)]
        self.crash("frigate.second_disk.mover.point_to")
        self.assertEqual(len(self.files(self.there)), 2)
        self.assertEqual(self.places(ids), ["first", "first"])
        self.check_everything_moved(ids)

    def test_before_the_originals_are_gone(self):
        ids = [self.record(10 * DAY), self.record(9 * DAY)]
        self.move()
        self.disk = self.start_frigate()
        self.assertEqual(len(self.files(self.first)), 2)

        self.move()
        self.assertEqual(self.files(self.first), [])
        self.assertEqual(os.listdir(self.first), [])
        self.assertEqual(self.places(ids), ["second", "second"])

    def test_only_deletes_originals_that_have_a_good_copy(self):
        ids = [self.record(age * DAY) for age in (11, 10, 9, 8)]
        whole, damaged, lost, unknown = ids
        paths = {id: self.path_of(id) for id in ids}
        self.move()

        # so it may be after a power cut
        with open(self.path_of(damaged), "wb") as file:
            file.write(b"short")

        os.unlink(self.path_of(lost))

        # nobody knows where this one comes from
        Recordings.delete().where(Recordings.id == unknown).execute()
        self.disk = self.start_frigate()
        self.move()

        self.assertFalse(os.path.exists(paths[whole]))
        self.assertTrue(os.path.exists(paths[unknown]))

        # the originals of these two count again, and get another copy
        self.assertEqual(
            self.places([whole, damaged, lost]), ["second", "first", "first"]
        )
        self.move()
        self.assertEqual(self.places([whole, damaged, lost]), ["second"] * 3)

    def test_the_power_fails_before_the_database_is_on_the_disk(self):
        """It says that the recording is on the first disk, where it still is."""
        id = self.record(10 * DAY)
        path = self.path_of(id)
        self.move()
        Recordings.update(path=path).where(Recordings.id == id).execute()
        self.disk = self.start_frigate()
        self.check_everything_moved([id])

    def test_the_disk_is_unmounted_while_recordings_move(self):
        ids = [self.record(10 * DAY), self.record(9 * DAY)]
        self.move()
        self.later(700)
        ids.append(self.record(8 * DAY))
        marker = f"{self.there}/frigate.txt"
        real = self.disk._mover._copier.copy

        def copy(path, target):
            os.rename(self.there, f"{self.root}/unmounted")
            return real(path, target)

        with patch.object(self.disk._mover._copier, "copy", side_effect=copy):
            self.move()

        self.assertFalse(os.path.exists(marker))
        self.assertEqual(self.disk.problem, Problem.missing)
        self.assertEqual(self.place_of(ids[2]), "first")
        self.assertEqual(self.files(self.second), [])

        # it's back
        shutil.rmtree(self.there)
        os.rename(f"{self.root}/unmounted", self.there)
        self.check_everything_moved(ids)


class TestDisk(TwoDisks):
    """Is it there, and is it the right one?"""

    def test_new_disk(self):
        self.disk.check()
        status = self.disk.status()
        self.assertIsNone(status["problem"])
        self.assertTrue(status["is_checked"])
        self.assertFalse(status["is_lost"])
        self.assertEqual(os.listdir(self.there), ["frigate.txt"])
        self.assertIsNone(status["second"]["oldest"])

    def test_from_when_its_recordings_are(self):
        """The folder of an hour has one for each camera."""
        hour = (time.time() - 10 * DAY) // HOUR * HOUR
        ages = [time.time() - hour - minutes * 60 for minutes in (50, 5, 30)]
        cameras = ["back_door", "front_door", "yard"]

        for age, camera in zip(ages, cameras):
            self.record(age, camera=camera)

        self.move()
        second = self.disk.status()["second"]
        self.assertEqual(second["count"], 3)
        self.assertAlmostEqual(second["oldest"], hour + 5 * 60, delta=10)
        self.assertAlmostEqual(second["newest"], hour + 50 * 60, delta=10)

    def test_no_folder_chosen(self):
        self.configure(path="")
        self.disk.check()
        self.assertEqual(self.disk.problem, Problem.unset)
        self.configure(path="", hour=3)
        self.disk.problem = None
        self.disk.check()
        self.assertEqual(self.disk.problem, Problem.unset)
        self.configure(path="", enabled=False)
        self.disk.check()
        self.assertIsNone(self.disk.problem)

    def test_its_space_is_in_the_stats(self):
        self.disk.check()
        config = SimpleNamespace(
            cameras={},
            telemetry=SimpleNamespace(stats=SimpleNamespace(network_bandwidth=False)),
        )
        tracking = {
            "camera_metrics": {},
            "detectors": {},
            "started": 0,
            "latest_frigate_version": "",
            "processes": {},
            "is_mqtt_connected": lambda: None,
        }

        def storage():
            with (
                patch("frigate.stats.util.get_detector_stats", return_value={}),
                patch("frigate.stats.util.embeddings_stats", return_value={}),
                patch("frigate.stats.util.calculate_shm_requirements"),
            ):
                return stats_snapshot(config, tracking, Mock())["service"]["storage"]

        self.assertEqual(storage()[self.second]["total"], 10_000)
        self.assertEqual(
            set(storage()[self.second]), set(storage()["/tmp/cache"]) | {"mount_type"}
        )

        # nobody knows how much is free on a disk that isn't there
        shutil.rmtree(self.second)
        self.disk.check()
        self.assertNotIn(self.second, storage())

    def test_unplugged_and_back(self):
        old = self.record(10 * DAY)
        self.move()
        self.unplug()
        next_one = self.record(9 * DAY)

        for _ in range(2):
            self.move()
            self.assertEqual(self.disk.problem, Problem.missing)
            self.assertEqual(self.place_of(next_one), "first")
            self.assertEqual(os.listdir(self.second), [])

        self.assertEqual(out_of_reach(), [self.there])

        # also after a restart
        self.disk = self.start_frigate()
        self.move()
        self.assertEqual(self.disk.problem, Problem.missing)
        status = self.disk.status()
        self.assertTrue(status["is_lost"])
        self.assertEqual(status["second"]["count"], 1)
        # what's there now is the first disk
        self.assertIsNone(status["second"]["space"])

        self.plug_in()
        self.move()
        self.assertIsNone(self.disk.problem)
        self.assertEqual(self.places([old, next_one]), ["second", "second"])

        self.assertEqual(out_of_reach(), [])

    def test_unplugged_before_anything_has_moved(self):
        self.disk.check()
        self.unplug()
        self.disk.check()
        self.assertEqual(self.disk.problem, Problem.missing)

    def test_folder_is_gone(self):
        self.record(10 * DAY)
        self.move()
        shutil.rmtree(self.second)
        self.disk.check()
        self.assertEqual(self.disk.problem, Problem.missing)
        self.assertFalse(self.disk.status()["is_usable"])

    def test_recordings_are_safe_after_its_switched_off(self):
        id = self.record(10 * DAY)
        self.move()
        self.configure(enabled=False, path="")
        self.disk.check()
        self.assertEqual(self.disk.folder, self.second)

        self.assertEqual(out_of_reach(), [])

        self.unplug()
        self.disk._seen_at = 0

        self.assertEqual(out_of_reach(), [self.there])

        self.assertTrue(self.path_of(id).startswith(self.second))

    def test_gone_for_good(self):
        old = self.record(10 * DAY)
        self.move()
        self.later(700)
        self.unplug()
        new = self.record(9 * DAY)
        self.move()
        self.assertTrue(self.disk.status()["is_usable"])

        # that's a new disk
        self.assertTrue(self.disk.forget())
        self.assertIsNone(self.disk.problem)
        self.assertFalse(Recordings.select().where(Recordings.id == old).exists())
        self.move()
        self.assertEqual(self.place_of(new), "second")

    def test_a_new_disk_isnt_full_like_the_former_one(self):
        self.capacity[self.second] = 3.1
        for i in range(8):
            self.record((20 - i) * DAY, size=0.5)

        self.move()
        self.assertTrue(self.disk.status()["is_full"])
        self.unplug()
        self.disk.check()
        self.assertFalse(self.disk.status()["is_full"])

        # which counts before anything moves there
        self.configure(hour=(datetime.now().hour + 2) % 24)
        self.capacity[self.second] = 100
        self.assertTrue(self.disk.forget())
        self.disk.check()
        self.assertIsNone(self.disk.problem)
        self.assertFalse(self.disk._mover.is_busy())
        self.assertFalse(self.disk.status()["is_full"])

    def test_gone_for_good_without_another_disk(self):
        self.record(10 * DAY)
        self.move()
        self.configure(enabled=False, path="")
        self.unplug()
        self.assertTrue(self.disk.forget())
        self.assertIsNone(self.disk.folder)
        self.assertEqual(Recordings.select().count(), 0)
        self.assertEqual(os.listdir(self.second), [])

    def test_doesnt_forget_a_disk_that_is_there(self):
        self.record(10 * DAY)
        self.move()
        self.assertFalse(self.disk.forget())
        self.assertEqual(Recordings.select().count(), 1)

    def test_recordings_of_another_frigate(self):
        write_marker(self.second)
        id = self.record(10 * DAY)
        self.move()
        self.assertEqual(self.disk.problem, Problem.foreign)
        self.assertEqual(self.place_of(id), "first")

        self.assertTrue(self.disk.take_over())
        self.assertIsNone(self.disk.problem)
        self.move()
        self.assertEqual(self.place_of(id), "second")
        self.assertFalse(self.disk.take_over())

    def test_disk_of_another_frigate_where_the_own_one_was(self):
        id = self.record(10 * DAY)
        self.move()
        self.unplug()
        write_marker(self.second)
        self.move()
        self.assertEqual(self.disk.problem, Problem.foreign)
        self.assertTrue(self.disk.take_over())
        self.assertFalse(Recordings.select().where(Recordings.id == id).exists())

    def test_same_disk_at_another_place(self):
        ids = [self.record(10 * DAY), self.record(1 * DAY)]
        self.move()
        self.later(700)
        former, self.second = self.second, f"{self.root}/elsewhere"
        self.capacity[self.second] = 1000
        os.rename(former, self.second)
        self.configure()
        self.move()
        self.assertIsNone(self.disk.problem)
        self.assertEqual(self.places(ids), ["second", "first"])

    def test_another_disk_at_another_place(self):
        """What's on the former one stays there."""
        id = self.record(10 * DAY)
        self.move()
        former, self.second = self.second, f"{self.root}/elsewhere"
        self.capacity[self.second] = 1000
        os.mkdir(self.second)
        self.configure()
        new = self.record(9 * DAY)
        self.move()
        self.assertEqual(self.place_of(new), "second")
        self.assertTrue(self.path_of(id).startswith(former))

        # back to the first one, which is still known
        self.second = former
        self.configure()
        self.move()
        self.assertIsNone(self.disk.problem)
        self.assertEqual(self.place_of(id), "second")

    def test_file_with_the_state_is_lost(self):
        ids = [self.record(10 * DAY)]
        self.move()

        for damage in (None, "", "[]", '{"disks": 1}'):
            if damage is None:
                os.unlink(self.state_file)
            else:
                with open(self.state_file, "w") as file:
                    file.write(damage)

            if damage is None:
                self.disk = self.start_frigate()
            else:
                with self.assertLogs("frigate.second_disk.disk", "ERROR"):
                    self.disk = self.start_frigate()

            ids.append(self.record((10 - len(ids)) * DAY + DAY / 2))
            self.move()
            self.assertIsNone(self.disk.problem)
            self.assertEqual(
                self.place_of(ids[-1]), "second" if len(ids) < 5 else "first"
            )

    def test_state_of_a_newer_version(self):
        self.disk.check()

        with open(self.state_file) as file:
            state = json.load(file)

        with open(self.state_file, "w") as file:
            json.dump(state | {"something_new": [1, 2]}, file)

        self.disk = self.start_frigate()
        self.disk.check()
        self.assertIsNone(self.disk.problem)

    def test_marker_is_lost(self):
        id = self.record(10 * DAY)
        self.move()
        os.unlink(f"{self.there}/frigate.txt")
        self.move()
        self.assertIsNone(self.disk.problem)
        self.assertTrue(os.path.exists(f"{self.there}/frigate.txt"))
        self.assertEqual(self.place_of(id), "second")

    def test_state_cant_be_saved(self):
        os.mkdir(self.state_file)
        id = self.record(10 * DAY)

        with self.assertLogs("frigate.second_disk.disk", "ERROR"):
            self.move()

        self.assertEqual(self.place_of(id), "second")

    def test_both_disks_are_the_same_folder(self):
        """The marker shows up on the first disk, too, but maybe not at once."""
        os.symlink(self.first, self.there)
        id = self.record(10 * DAY)

        with patch("frigate.second_disk.folder.read_marker") as read:
            read.side_effect = lambda folder: None if folder == self.first else "a"
            self.disk._state = self.disk._state.model_copy(
                update={"disks": {"a": self.second}}
            )
            self.move()

        self.assertEqual(self.disk.problem, Problem.same_disk)
        self.assertEqual(self.place_of(id), "first")

        with open(f"{self.first}/frigate.txt", "w") as file:
            file.write("id: a")

        with patch("frigate.second_disk.disk.is_same_folder", return_value=False):
            self.move()

        self.assertEqual(self.disk.problem, Problem.same_disk)
        self.assertEqual(self.place_of(id), "first")

    def test_a_disk_that_fails(self):
        id = self.record(10 * DAY)

        with patch("frigate.second_disk.copier.os.fsync", side_effect=EIO):
            self.move()
            self.assertEqual(self.disk.problem, Problem.failed)
            self.assertEqual(self.disk.status()["detail"], "Input/output error")
            self.assertEqual(self.place_of(id), "first")

            # looking at it is all right, but that says nothing
            self.move()
            self.assertEqual(self.disk.problem, Problem.failed)

        self.move()
        self.assertIsNone(self.disk.problem)
        self.assertEqual(self.place_of(id), "second")

    def test_a_disk_that_hangs(self):
        id = self.record(10 * DAY)
        self.move()
        answer = threading.Event()
        self.addCleanup(answer.set)

        with (
            patch("frigate.second_disk.patience.ANSWER_WITHIN", 0.05),
            patch(
                "frigate.second_disk.disk.look_at",
                side_effect=lambda *_: answer.wait(5),
            ),
        ):
            for _ in range(5):
                self.disk.check()
                self.assertEqual(self.disk.problem, Problem.not_answering)

            # it isn't asked again and again
            self.assertEqual(len(self.disk._patience._hanging), 3)

            self.assertEqual(out_of_reach(), [self.there])

            answer.set()

        time.sleep(0.05)
        self.move()
        self.assertIsNone(self.disk.problem)
        self.assertEqual(self.place_of(id), "second")

    def test_a_disk_that_hangs_while_copying(self):
        self.record(10 * DAY)
        go_on = threading.Event()
        self.addCleanup(go_on.set)

        with patch.object(
            self.disk._mover._copier, "copy", side_effect=lambda *_: go_on.wait(5)
        ):
            self.disk.check()
            time.sleep(0.05)
            self.assertIsNone(self.disk.status()["problem"])
            self.disk._mover._copier.alive -= 61
            self.assertEqual(self.disk.status()["problem"], Problem.not_answering)
            self.assertEqual(out_of_reach(), [self.there])
            self.assertFalse(self.disk.is_making_room())
            go_on.set()

    def test_tells_about_problems_that_last(self):
        self.notices["second_disk_problem"] = {"problem": "from before"}
        self.record(10 * DAY)
        self.move()
        self.assertEqual(self.notices, {})

        self.unplug()
        self.disk.check()
        self.assertEqual(self.notices, {})

        self.disk._trouble_since -= 300
        self.disk.check()
        self.assertEqual(self.notices, {"second_disk_problem": {"problem": "missing"}})

        # there are still recordings on it
        self.configure(enabled=False)
        self.disk.check()
        self.assertEqual(len(self.notices), 1)

        self.disk.forget()
        self.assertEqual(self.notices, {})

    def test_looks_at_a_folder_before_its_used(self):
        self.configure(path="", enabled=False)
        self.assertIsNone(self.disk.examine(self.second).problem)
        self.assertEqual(
            self.disk.examine(f"{self.root}/nothing").problem, Problem.not_found
        )
        self.assertEqual(os.listdir(self.second), [])

        write_marker(self.second)
        self.assertEqual(self.disk.examine(self.second).problem, Problem.foreign)


class TestOnceADay(TwoDisks):
    """The disk can sleep for the rest of the day."""

    def setUp(self):
        super().setUp()
        self.hour = (datetime.now() - timedelta(hours=5)).hour
        self.configure(hour=self.hour)
        self.disk.check()
        self.wait()

    def ran(self, hours):
        """The last time was so many hours ago."""
        self.disk._remember(last_run=time.time() - hours * HOUR)

    def test_last_time(self):
        now = datetime(2026, 12, 26, 3, 30)
        self.assertEqual(last_time(3, now), datetime(2026, 12, 26, 3))
        self.assertEqual(last_time(4, now), datetime(2026, 12, 25, 4))

    def test_waits_for_the_hour(self):
        id = self.record(10 * DAY)
        self.move()
        self.assertEqual(self.place_of(id), "first")

        self.ran(8)
        self.move()
        self.assertEqual(self.place_of(id), "second")
        # not twice
        id = self.record(9 * DAY)
        self.move()
        self.assertEqual(self.place_of(id), "first")

        planned = self.disk.status()["next"] - time.time()
        self.assertTrue(18 * HOUR < planned <= 19 * HOUR, planned)

    def test_on_demand(self):
        id = self.record(10 * DAY)
        self.disk.move_now()
        self.move()
        self.assertEqual(self.place_of(id), "second")
        self.assertFalse(self.disk._is_asked_to_move)

    def test_on_demand_without_anything_to_move(self):
        self.disk.move_now()
        self.move()
        self.assertFalse(self.disk._is_asked_to_move)

    def test_makes_room_for_the_whole_day(self):
        """24 hours, and then there should still be room for six."""
        ids = [self.record((6 - i / 10) * DAY, size=1) for i in range(20)]
        self.capacity[self.first] = 40
        self.ran(8)

        with patch("frigate.second_disk.mover.BATCH", 1):
            self.move()

        self.assertEqual(self.places(ids), ["second"] * 10 + ["first"] * 10)

    def test_doesnt_wait_if_the_first_disk_gets_full(self):
        id = self.record(6 * DAY, size=1)
        self.capacity[self.first] = 3
        self.move()
        self.assertEqual(self.place_of(id), "second")

    def test_leaves_the_disk_alone(self):
        self.record(10 * DAY)
        self.ran(4)

        with patch("frigate.second_disk.disk.look_at") as look_at:
            self.move()

            self.assertEqual(out_of_reach(may_wake=False), [self.there])

            look_at.assert_not_called()

        # that can't wait
        self.disk._seen_at = 0

        self.assertEqual(out_of_reach(), [])

    def test_time_to_delete_after_the_move(self):
        self.ran(1)

        self.assertEqual(out_of_reach(may_wake=False), [])

    def test_the_clock_was_wrong(self):
        """Without a battery, a computer may think that it's 2038 until it has asked."""
        self.disk._remember(last_run=time.time() + 4000 * DAY)
        id = self.record(10 * DAY)
        self.move()
        self.assertEqual(self.place_of(id), "second")
        self.assertLessEqual(self.disk._state.last_run, time.time())


class TestThread(TwoDisks):
    """With its own thread, like in real life."""

    def test_everything_by_itself(self):
        ids = [self.record((10 - i / 100) * DAY, size=0.01) for i in range(60)]

        with patch("frigate.second_disk.disk.FIRST_CHECK", 0):
            self.disk.start()
            self.wait_for(lambda: self.places(ids) == ["second"] * 60)

        id = self.record(9 * DAY)
        self.disk.wake()
        self.wait_for(lambda: self.place_of(id) == "second")
        self.stop_event.set()
        self.disk.join(5)
        self.assertFalse(self.disk.is_alive())

    def wait_for(self, condition):
        for _ in range(100):
            if condition():
                return

            time.sleep(0.1)

        self.fail("This takes too long")

    def test_survives_errors(self):
        id = self.record(10 * DAY)

        with (
            patch("frigate.second_disk.disk.FIRST_CHECK", 0),
            self.assertLogs("frigate.second_disk.disk", "ERROR"),
        ):
            with patch.object(self.disk, "check", side_effect=ValueError):
                self.disk.start()
                time.sleep(1.5)

        self.disk.wake()
        self.wait_for(lambda: self.place_of(id) == "second")

    def test_safe_mode(self):
        self.config.safe_mode = True
        self.disk.start()
        self.disk.join(5)
        self.assertFalse(self.disk.is_alive())


if __name__ == "__main__":
    unittest.main()
