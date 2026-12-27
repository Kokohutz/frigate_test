"""A home with two disks for tests. The files are real, the size of the disks isn't."""

import logging
import os
import shutil
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from threading import Event as ThreadEvent
from typing import Any
from unittest.mock import MagicMock, patch

from peewee import SqliteDatabase
from peewee_migrate import Router
from playhouse.sqliteq import SqliteQueueDatabase

from frigate.config import FrigateConfig
from frigate.models import (
    Event,
    Export,
    Previews,
    Recordings,
    RecordingsToDelete,
    Regions,
    ReviewSegment,
    Timeline,
    Trigger,
    UserReviewStatus,
)
from frigate.second_disk import set_second_disk
from frigate.second_disk.disk import SecondDisk
from frigate.second_disk.folder import Mount, Space
from frigate.storage import StorageMaintainer
from frigate.test.const import TEST_DB, TEST_DB_CLEANUPS, TEST_DB_PRAGMAS

KIB = 1024
MIB = 1024 * KIB
DAY = 24 * 3600
HOUR = 3600


class TwoDisks(unittest.TestCase):
    """The first disk is at self.first, the second one at self.second."""

    # in MiB
    HOURLY = 1.0

    @classmethod
    def setUpClass(cls) -> None:
        """An empty database, which takes a while to make."""
        folder = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, folder)
        cls.empty_db = f"{folder}/empty.db"
        database = SqliteDatabase(cls.empty_db)
        del logging.getLogger("peewee_migrate").handlers[:]
        Router(database).run()
        database.close()

    def setUp(self) -> None:
        shutil.copy(self.empty_db, TEST_DB)
        self.db = SqliteQueueDatabase(TEST_DB, pragmas=TEST_DB_PRAGMAS)
        self.db.bind(
            [
                Event,
                Export,
                Previews,
                Recordings,
                RecordingsToDelete,
                Regions,
                ReviewSegment,
                Timeline,
                Trigger,
                UserReviewStatus,
            ]
        )

        self.root = tempfile.mkdtemp()
        self.first = f"{self.root}/first/recordings"
        self.second = f"{self.root}/second"
        self.state_file = f"{self.root}/second_disk.json"
        os.makedirs(self.first)
        os.makedirs(self.second)

        # in MiB
        self.capacity = {self.first: 10_000.0, self.second: 10_000.0}
        self.stop_event = ThreadEvent()
        self.notices: dict[str, dict[str, Any]] = {}

        for name, value in {
            "frigate.second_disk.folder.RECORD_DIR": self.first,
            "frigate.second_disk.mover.RECORD_DIR": self.first,
            "frigate.second_disk.disk.RECORD_DIR": self.first,
            "frigate.storage.RECORD_DIR": self.first,
            "frigate.record.cleanup.RECORD_DIR": self.first,
            "frigate.util.camera_cleanup.RECORD_DIR": self.first,
            "frigate.util.media.RECORD_DIR": self.first,
            "frigate.second_disk.disk.STATE_FILE": self.state_file,
            # in here, it's all one disk, which may even be a container's
            "frigate.second_disk.folder.get_mounts": lambda: [
                Mount("/", "0:1", "ext4", False),
                Mount(self.second, "0:2", "ext4", False),
            ],
            "frigate.second_disk.folder._is_same_disk": lambda path: False,
            "frigate.second_disk.folder._is_container": lambda mounts: False,
            "frigate.second_disk.folder.space_of": self.space_of,
            "frigate.second_disk.mover.space_of": self.space_of,
            "frigate.second_disk.disk.space_of": self.space_of,
            "frigate.second_disk.mover.RESERVE": 1.0,
            "frigate.second_disk.disk.raise_notice": self._raise_notice,
            "frigate.second_disk.disk.resolve_notice": self._resolve_notice,
            "frigate.storage.CameraConfigUpdateSubscriber": MagicMock(),
        }.items():
            patcher = patch(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.config = self.make_config()
        self.storage = StorageMaintainer(self.config, self.stop_event)
        self.storage.expected_hourly_bandwidth = lambda: self.HOURLY  # type: ignore[method-assign]
        self.disk = self.start_frigate()

    def tearDown(self) -> None:
        self.stop_event.set()
        self.disk.finish()
        set_second_disk(None)

        if not self.db.is_closed():
            self.db.close()

        self.db.stop()
        shutil.rmtree(self.root)

        for file in TEST_DB_CLEANUPS:
            Path(file).unlink(missing_ok=True)

    @property
    def there(self) -> str:
        """Where the recordings on the second disk are."""
        return f"{self.second}/recordings"

    def make_config(self, record: dict | None = None, **second_disk: Any) -> Any:
        return FrigateConfig(
            mqtt={"enabled": False},
            record={"enabled": True} | (record or {}),
            second_disk={"enabled": True, "path": self.second} | second_disk,
            cameras={
                name: {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1/video", "roles": ["record"]}
                        ]
                    },
                    "detect": {"width": 640, "height": 480},
                }
                for name in ("front_door", "back_door")
            },
        )

    def configure(self, **changes: Any) -> None:
        """Save other settings, with the second disk's as arguments."""
        self.config = self.make_config(**changes)

    def start_frigate(self) -> SecondDisk:
        """The second disk as it is after a restart, but without its thread."""
        disk = SecondDisk(lambda: self.config, self.storage, self.stop_event)
        set_second_disk(disk)
        return disk

    def space_of(self, path: str, kind: str = "") -> Space:
        total = self.capacity[path]
        used = sum(
            os.path.getsize(os.path.join(folder, file))
            for folder, _, files in os.walk(path)
            for file in files
        )
        return Space(total, used / MIB, total - used / MIB, kind)

    def _raise_notice(self, kind: str, params: dict[str, Any] | None = None) -> None:
        self.notices[kind] = params or {}

    def _resolve_notice(self, kind: str) -> None:
        self.notices.pop(kind, None)

    # What happens in this home

    def record(
        self,
        age: float,
        size: float = 0.1,
        camera: str = "front_door",
        **fields: Any,
    ) -> str:
        """A recording of ten seconds that is so many seconds old. Returns its id."""
        start = (time.time() - age) // 10 * 10
        at = datetime.fromtimestamp(start, UTC)
        path = f"{self.first}/{at:%Y-%m-%d/%H}/{camera}/{at:%M.%S}.mp4"
        id = f"{start}-{camera}"
        os.makedirs(os.path.dirname(path), exist_ok=True)

        with open(path, "wb") as file:
            file.write((id.encode() * MIB)[: int(size * MIB)])

        Recordings.insert(
            {
                "id": id,
                "camera": camera,
                "path": path,
                "start_time": start,
                "end_time": start + 10,
                "duration": 10,
                "motion": 1,
                "objects": 1,
                "dBFS": 0,
                "segment_size": size,
                "stream_type": "main",
            }
            | fields
        ).execute()
        return id

    def move(self) -> None:
        """Check the second disk, and wait until everything has moved."""
        self.disk.check()
        self.wait()

    def wait(self) -> None:
        if thread := self.disk._mover._thread:
            thread.join(timeout=20)
            self.assertFalse(thread.is_alive())

    def later(self, seconds: float) -> None:
        """So much time goes by for the originals."""
        originals = self.disk._mover._originals

        for _ in range(len(originals)):
            at, path, size = originals.popleft()
            originals.append((at - seconds, path, size))

        self.disk._mover.tidy_up()

    def unplug(self) -> None:
        """Where the second disk was, there's an empty folder now."""
        os.rename(self.second, f"{self.root}/unplugged")
        os.mkdir(self.second)

    def plug_in(self) -> None:
        shutil.rmtree(self.second)
        os.rename(f"{self.root}/unplugged", self.second)

    # What it looks like afterwards

    def path_of(self, id: str) -> str:
        return Recordings.get(Recordings.id == id).path

    def place_of(self, id: str) -> str:
        """Which disk the database says, once the file has proved to be all right."""
        path = self.path_of(id)

        with open(path, "rb") as file:
            self.assertTrue(file.read().startswith(id.encode()), path)

        self.assertFalse(os.path.exists(f"{path}.new"))
        return "second" if path.startswith(f"{self.there}/") else "first"

    def exists(self, id: str) -> bool:
        """Whether the database knows a recording."""
        return Recordings.select().where(Recordings.id == id).exists()

    def places(self, ids: list[str]) -> list[str]:
        return [self.place_of(id) for id in ids]

    def files(self, folder: str) -> list[str]:
        """The names of all recordings in a folder."""
        return sorted(
            str(path.relative_to(folder))
            for path in Path(folder).rglob("*")
            if path.is_file() and path.name != "frigate.txt"
        )
