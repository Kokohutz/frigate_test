"""The parts of the second disk that only deal with files."""

import errno
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, mock_open, patch

from frigate.config import FrigateConfig
from frigate.config.second_disk import SecondDiskConfig
from frigate.second_disk.copier import Copier, Unreadable, is_full
from frigate.second_disk.folder import (
    Mount,
    Problem,
    find_disks,
    get_mounts,
    is_in,
    is_same_folder,
    look_at,
    mount_of,
    read_marker,
    write_marker,
)
from frigate.second_disk.gate import Gate

MOUNTINFO = r"""
23 1 0:22 / / rw,relatime - overlay overlay rw,lowerdir=/a
24 23 0:23 / /proc rw - proc proc rw
25 23 0:24 / /dev/shm rw - tmpfs shm rw
26 23 8:1 /home/me/media /media/frigate rw,relatime master:1 - ext4 /dev/sda1 rw
27 23 8:1 /home/me/config /config rw - ext4 /dev/sda1 rw
28 23 8:17 / /media/big\040disk rw - ext4 /dev/sdb1 rw
29 23 0:50 / /media/nas rw shared:5 - nfs4 nas:/volume1 rw
30 23 0:51 / /media/old rw - cifs //nas/old ro,vers=3
31 23 8:33 / /media/usb ro - vfat /dev/sdc1 rw
damaged line
"""


class TestSettings(unittest.TestCase):
    def config(self, **settings):
        return FrigateConfig(
            mqtt={"enabled": False},
            cameras={
                "front_door": {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1/video", "roles": ["record"]}
                        ]
                    },
                    "detect": {"width": 640, "height": 480},
                }
            },
            **settings,
        ).second_disk

    def test_off_by_default(self):
        self.assertEqual(self.config(), SecondDiskConfig())
        self.assertFalse(self.config().enabled)

    def test_takes_over_the_settings_of_the_former_service(self):
        settings = self.config(
            storage_tiers={
                "enabled": True,
                "hot": {"max_days": 3, "max_gb": 100},
                "cold": {"path": "/mnt/nas/frigate/"},
            }
        )
        self.assertEqual(
            settings,
            SecondDiskConfig(
                enabled=True, path="/mnt/nas/frigate", after_days=3, first_max_gb=100
            ),
        )

    def test_new_settings_win(self):
        settings = self.config(
            storage_tiers={"enabled": True, "cold": {"path": "/mnt/old"}},
            second_disk={"path": "/mnt/new"},
        )
        self.assertEqual((settings.enabled, settings.path), (True, "/mnt/new"))

    def test_takes_over_the_environment_of_the_former_service(self):
        with patch.dict(
            os.environ,
            {"COLD_PATH": "/mnt/cold", "HOT_MAX_DAYS": "2", "HOT_MAX_GB": "lots"},
        ):
            settings = self.config()

        self.assertEqual(
            settings, SecondDiskConfig(enabled=True, path="/mnt/cold", after_days=2)
        )


class TestMounts(unittest.TestCase):
    def setUp(self):
        with patch("builtins.open", mock_open(read_data=MOUNTINFO)):
            self.mounts = get_mounts()

    def test_reads_what_is_mounted(self):
        self.assertEqual(len(self.mounts), 9)
        self.assertEqual(
            self.mounts[5], Mount("/media/big disk", "8:17", "ext4", False)
        )
        self.assertEqual(
            [mount.point for mount in self.mounts if mount.is_read_only],
            ["/media/old", "/media/usb"],
        )

    def test_finds_the_mount_of_a_path(self):
        def point(path):
            return mount_of(path, self.mounts).point

        self.assertEqual(point("/media/frigate/recordings"), "/media/frigate")
        self.assertEqual(point("/media/frigate2"), "/")
        self.assertEqual(point("/media/big disk"), "/media/big disk")
        self.assertIsNone(mount_of("/media", []))

    def test_the_last_one_is_on_top(self):
        twice = self.mounts + [Mount("/media/nas", "8:49", "xfs", False)]
        self.assertEqual(mount_of("/media/nas/a", twice).kind, "xfs")

    def test_is_in(self):
        self.assertTrue(is_in("/a/b", "/a"))
        self.assertTrue(is_in("/a", "/a/"))
        self.assertTrue(is_in("/a", "/"))
        self.assertFalse(is_in("/ab", "/a"))

    def test_finds_disks_that_could_be_used(self):
        def look(path, recordings, is_main):
            looks = {
                "/media/big disk": MagicMock(problem=None, space="big"),
                "/media/nas": MagicMock(problem=Problem.not_allowed, space="nas"),
            }
            return looks[path]

        with (
            patch("frigate.second_disk.folder.get_mounts", return_value=self.mounts),
            patch("frigate.second_disk.folder.look_at", side_effect=look),
        ):
            self.assertEqual(
                list(find_disks("/config/frigate.db")),
                [("/media/big disk", "big"), ("/media/nas", "nas")],
            )
            # that one has the database on it
            self.assertEqual(
                list(find_disks("/media/nas/db/frigate.db")),
                [("/media/big disk", "big")],
            )


class TestLook(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.first = f"{self.root}/first"
        self.path = f"{self.root}/second"
        os.mkdir(self.first)
        os.mkdir(self.path)
        patcher = patch("frigate.recording_place.RECORD_DIR", self.first)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.patch("_is_container", lambda mounts: False)

    def patch(self, name, value):
        patcher = patch(f"frigate.second_disk.folder.{name}", value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def use_two_disks(self):
        self.patch("_is_same_disk", lambda path: False)

    def problem(self, path=None):
        return look_at(self.path if path is None else path, []).problem

    def test_path(self):
        self.use_two_disks()
        self.assertEqual(self.problem(""), Problem.unset)
        self.assertEqual(self.problem("media/disk"), Problem.invalid)
        self.assertEqual(self.problem("//nas/disk"), Problem.invalid)
        self.assertEqual(self.problem("/media/a\nb"), Problem.invalid)
        self.assertEqual(self.problem(f"{self.root}/nothing"), Problem.not_found)
        open(f"{self.root}/file", "w").close()
        self.assertEqual(self.problem(f"{self.root}/file"), Problem.not_found)
        self.assertEqual(self.problem(f"{self.root}/file/a"), Problem.not_found)
        self.assertEqual(self.problem(self.first), Problem.own_folder)
        self.assertEqual(self.problem(f"{self.first}/second"), Problem.own_folder)
        self.assertEqual(self.problem(self.root), Problem.own_folder)
        self.assertEqual(self.problem("/media/frigate/clips"), Problem.own_folder)
        self.assertIsNone(self.problem())

    def test_same_disk(self):
        self.assertEqual(self.problem(), Problem.same_disk)

    def test_parts_of_a_pool(self):
        """They look like disks of their own, but have the same room left."""
        usage = shutil.disk_usage(self.path)
        real = os.stat

        def stat(path, *args, **kwargs):
            info = real(path, *args, **kwargs)

            if path != self.path:
                return info

            return os.stat_result(
                [value + 1 if i == 2 else value for i, value in enumerate(info[:10])]
            )

        with patch("os.stat", stat), patch("shutil.disk_usage") as disk_usage:
            disk_usage.return_value = usage
            self.assertEqual(self.problem(), Problem.same_disk)

            # another disk of the same size isn't the same disk
            disk_usage.side_effect = lambda path: usage._replace(
                free=usage.free - (path == self.first)
            )
            self.assertIsNone(self.problem())

    def test_same_files_under_another_name(self):
        """Such as with mergerfs or unRAID."""
        self.use_two_disks()
        os.symlink(self.first, f"{self.path}/recordings")
        self.assertTrue(is_same_folder(self.path))
        self.assertEqual(os.listdir(self.first), [])

        write_marker(self.path)
        self.assertEqual(self.problem(), Problem.same_disk)

    def test_another_folder(self):
        self.use_two_disks()
        write_marker(self.path)
        self.assertFalse(is_same_folder(self.path))
        self.assertEqual(os.listdir(f"{self.path}/recordings"), ["frigate.txt"])

    def test_nothing_mounted_in_a_container(self):
        self.use_two_disks()
        self.patch("_is_container", lambda mounts: True)

        with patch("os.stat", return_value=os.stat("/")):
            self.assertEqual(self.problem(), Problem.in_container)

    def test_in_memory(self):
        self.use_two_disks()
        self.patch("get_mounts", lambda: [Mount("/", "0:1", "tmpfs", False)])
        self.assertEqual(self.problem(), Problem.in_memory)

    def test_read_only(self):
        self.use_two_disks()

        with patch("os.statvfs", return_value=MagicMock(f_flag=os.ST_RDONLY)):
            with patch("shutil.disk_usage", return_value=MagicMock(total=1)):
                self.assertEqual(self.problem(), Problem.read_only)

    def test_not_allowed(self):
        self.use_two_disks()

        with patch("os.access", return_value=False):
            look = look_at(self.path, [])

        self.assertEqual(look.problem, Problem.not_allowed)
        self.assertFalse(look.is_writable)

        with patch("os.path.isdir", side_effect=PermissionError):
            self.assertEqual(self.problem(), Problem.not_allowed)

    def test_failed(self):
        with patch("os.path.isdir", side_effect=OSError(errno.ESTALE, "Stale")):
            look = look_at(self.path, [])

        self.assertEqual((look.problem, look.detail), (Problem.failed, "Stale"))

    def test_marker(self):
        self.use_two_disks()
        self.assertIsNone(look_at(self.path, []).marker)

        id = write_marker(self.path)
        self.assertEqual(look_at(self.path, []).marker, id)
        self.assertNotEqual(write_marker(self.path), id)

        marker = f"{self.path}/recordings/frigate.txt"

        for damage in (b"", b"\xff\xfe", b"id:", b"id: a b"):
            with open(marker, "wb") as file:
                file.write(damage)

            self.assertEqual(read_marker(f"{self.path}/recordings"), "", damage)

    def test_recordings(self):
        self.use_two_disks()
        open(f"{self.path}/a", "w").close()
        self.assertTrue(look_at(self.path, ["/none", f"{self.path}/a"]).has_recordings)
        self.assertFalse(look_at(self.path, ["/none"]).has_recordings)


class TestCopier(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.stop_event = MagicMock()
        self.copier = Copier(self.stop_event)
        self.source = f"{self.root}/a.mp4"
        self.target = f"{self.root}/second/2026-12-26/05/front_door/a.mp4"
        self.data = os.urandom(3 * 1024 * 1024 + 17)

        with open(self.source, "wb") as file:
            file.write(self.data)

        os.utime(self.source, (1000, 2000))

    def read(self, path):
        with open(path, "rb") as file:
            return file.read()

    def files(self):
        return os.listdir(os.path.dirname(self.target))

    def test_copies(self):
        self.assertEqual(self.copier.copy(self.source, self.target), len(self.data))
        self.assertEqual(self.read(self.target), self.data)
        self.assertEqual(os.stat(self.target).st_mtime, 2000)
        self.assertEqual(self.files(), ["a.mp4"])

    def test_empty_file(self):
        open(self.source, "w").close()
        self.assertEqual(self.copier.copy(self.source, self.target), 0)
        self.assertEqual(self.read(self.target), b"")

    def test_without_the_help_of_the_system(self):
        with patch("os.sendfile", side_effect=OSError(errno.EINVAL, "")) as sendfile:
            self.copier.copy(self.source, self.target)
            self.assertEqual(self.read(self.target), self.data)
            self.copier.copy(self.source, self.target)

        self.assertEqual(sendfile.call_count, 1)

    def test_nothing_to_copy(self):
        self.assertIsNone(self.copier.copy(f"{self.root}/b.mp4", self.target))
        self.assertFalse(os.path.exists(f"{self.root}/second"))

    def test_somebody_deletes_the_source(self):
        real = os.sendfile

        def send(*args):
            os.truncate(self.source, 0)
            return real(*args)

        with patch("os.sendfile", side_effect=send):
            self.assertIsNone(self.copier.copy(self.source, self.target))

        self.assertEqual(self.files(), [])

    def test_source_is_damaged(self):
        error = OSError(errno.EIO, "Input/output error")

        with patch("os.sendfile", side_effect=error):
            with patch("os.pread", side_effect=error):
                with self.assertRaises(Unreadable):
                    self.copier.copy(self.source, self.target)

        self.assertEqual(self.files(), [])

        with patch("os.open", side_effect=PermissionError(errno.EACCES, "No")):
            with self.assertRaises(Unreadable):
                self.copier.copy(self.source, self.target)

    def test_target_is_full(self):
        error = OSError(errno.ENOSPC, "No space left on device")

        with patch("os.sendfile", side_effect=error):
            with patch("os.write", side_effect=error):
                with self.assertRaises(OSError) as raised:
                    self.copier.copy(self.source, self.target)

        self.assertTrue(is_full(raised.exception))
        self.assertEqual(self.files(), [])

    def test_a_file_that_is_there_stays_until_the_copy_is_complete(self):
        self.copier.copy(self.source, self.target)

        with patch("os.fsync", side_effect=OSError(errno.EIO, "")):
            with self.assertRaises(OSError):
                self.copier.copy(self.source, self.target)

        self.assertEqual(self.read(self.target), self.data)
        self.assertEqual(self.files(), ["a.mp4"])

    def test_leaves_time_for_others(self):
        self.copier.rate = 10

        with patch("time.monotonic", return_value=self.copier.alive):
            self.copier.copy(self.source, self.target)

        # one MiB takes a tenth of a second then
        waits = [round(call.args[0], 1) for call in self.stop_event.wait.mock_calls]
        self.assertEqual(waits, [0.2, 0.3, 0.3])


class TestGate(unittest.TestCase):
    def setUp(self):
        self.gate = Gate()
        self.log = []

    def start(self, name, context):
        """Go through the gate in a thread. Returns what lets it leave again."""
        leave = threading.Event()

        def go():
            with context:
                self.log.append(f"{name} in")
                leave.wait(5)
                self.log.append(f"{name} out")

        thread = threading.Thread(target=go)
        thread.start()
        self.addCleanup(thread.join)
        time.sleep(0.05)
        return leave

    def test_nobody_deletes_while_something_moves(self):
        moved = self.start("move", self.gate.moving(lambda: None))
        deleted = self.start("delete", self.gate.deleting())
        self.assertEqual(self.log, ["move in"])

        moved.set()
        time.sleep(0.05)
        deleted.set()
        time.sleep(0.05)
        self.assertEqual(self.log, ["move in", "move out", "delete in", "delete out"])

    def test_many_can_delete_and_moving_waits_for_all(self):
        waits = MagicMock()
        first = self.start("a", self.gate.deleting())
        second = self.start("b", self.gate.deleting())
        moved = self.start("move", self.gate.moving(waits))
        self.assertEqual(self.log, ["a in", "b in"])
        waits.assert_called()

        first.set()
        time.sleep(0.05)
        self.assertEqual(self.log[2:], ["a out"])

        second.set()
        time.sleep(0.05)
        self.assertEqual(self.log[3:], ["b out", "move in"])
        moved.set()

    def test_a_disk_that_hangs_isnt_waited_for(self):
        with patch("frigate.second_disk.gate.WAIT_AT_MOST", 0.01):
            moved = self.start("move", self.gate.moving(lambda: None))
            self.start("delete", self.gate.deleting()).set()

        self.assertEqual(self.log[:2], ["move in", "delete in"])
        moved.set()

    def test_open_again_after_an_error(self):
        for context in (self.gate.moving, lambda _: self.gate.deleting()):
            with self.assertRaises(ValueError), context(lambda: None):
                raise ValueError

        with self.gate.moving(lambda: None):
            pass
        with self.gate.deleting():
            pass
