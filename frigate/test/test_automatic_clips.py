"""Tests for how many of the clips that rules save are kept."""

import datetime
import os
import tempfile
import unittest
from unittest.mock import patch

from peewee import SqliteDatabase

from frigate.assistants import clips
from frigate.assistants.clips import CASE_ID, CASE_NAME, Clips
from frigate.models import Export, ExportCase

NOW = 1_800_000_000
HOUR = 60 * 60
DAY = 24 * HOUR
MB = 1024**2


class TestAutomaticClips(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.enterContext(self.db.bind_ctx([Export, ExportCase]))
        self.db.create_tables([Export, ExportCase])
        self.addCleanup(self.db.close)

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        clips.open_case()

    def add(self, name: str, age: float, size: int = 100, **values) -> None:
        """Save a clip of so many MB. It takes no room on the disk."""
        video_path = os.path.join(self.folder, f"{name}.mp4")
        thumb_path = os.path.join(self.folder, f"{name}.webp")

        with open(video_path, "wb") as file:
            file.truncate(size * MB)

        with open(thumb_path, "wb") as file:
            file.write(b"picture")

        Export.create(
            **{
                "id": name,
                "camera": "front_door",
                "name": f"Person on Front Door ({name})",
                "date": NOW - age,
                "video_path": video_path,
                "thumb_path": thumb_path,
                "in_progress": False,
                "export_case": CASE_ID,
                **values,
            }
        )

    def left(self) -> list[str]:
        """What's still there. The files have to agree with the database."""
        names = sorted(export.id for export in Export.select())
        files = sorted(os.listdir(self.folder))
        self.assertEqual(
            files,
            sorted(f"{name}.{kind}" for name in names for kind in ("mp4", "webp")),
        )
        return names

    def test_enough_room(self):
        self.add("a", 3 * HOUR)
        self.add("b", 2 * HOUR)
        self.assertEqual(clips.tidy(1, None, NOW), Clips(0, 0))
        self.assertEqual(self.left(), ["a", "b"])
        self.assertEqual(clips.measure(), Clips(2, 200 * MB))

    def test_the_oldest_go_first(self):
        # not in the order in which they were saved
        self.add("b", 3 * HOUR, 400)
        self.add("d", 1 * HOUR, 400)
        self.add("a", 4 * HOUR, 10)
        self.add("c", 2 * HOUR, 400)

        self.assertEqual(clips.tidy(1, None, NOW), Clips(2, 410 * MB))
        # there would be room for the small one, but it's older than what had to go
        self.assertEqual(self.left(), ["c", "d"])
        self.assertEqual(clips.measure(), Clips(2, 800 * MB))

    def test_exactly_full(self):
        self.add("a", 2 * HOUR, 512)
        self.add("b", 1 * HOUR, 512)
        self.assertEqual(clips.tidy(1, None, NOW).count, 0)
        self.assertEqual(self.left(), ["a", "b"])

    def test_a_single_clip_that_is_too_large(self):
        self.add("a", 2 * HOUR, 10)
        self.add("b", 1 * HOUR, 3000)
        self.assertEqual(clips.tidy(1, None, NOW).count, 1)
        self.assertEqual(self.left(), ["b"])

    def test_too_old(self):
        self.add("a", 7 * DAY + HOUR)
        self.add("b", 7 * DAY - HOUR)
        self.assertEqual(clips.tidy(1000, 7, NOW).count, 1)
        self.assertEqual(self.left(), ["b"])

        # also the newest one
        self.assertEqual(clips.tidy(1000, 7, NOW + DAY).count, 1)
        self.assertEqual(self.left(), [])

    def test_other_exports_are_never_deleted(self):
        ExportCase.create(
            id="burglary",
            name="Burglary",
            created_at=datetime.datetime.now(),
            updated_at=datetime.datetime.now(),
        )
        self.add("mine", 400 * DAY, 5000, export_case=None)
        self.add("evidence", 400 * DAY, 5000, export_case="burglary")
        self.add("old", 400 * DAY)

        self.assertEqual(clips.measure(), Clips(1, 100 * MB))
        self.assertEqual(clips.tidy(1, 7, NOW).count, 1)
        self.assertEqual(self.left(), ["evidence", "mine"])

    def test_not_while_it_is_being_saved(self):
        self.add("a", 2 * HOUR, 3000, in_progress=True)
        self.add("b", 1 * HOUR, 1000)
        self.assertEqual(clips.measure().count, 1)
        self.assertEqual(clips.tidy(1, 1, NOW).count, 0)
        self.assertEqual(self.left(), ["a", "b"])

    def test_files_that_are_gone_already(self):
        self.add("a", 3 * DAY)
        self.add("b", 2 * DAY)
        os.unlink(os.path.join(self.folder, "a.mp4"))
        self.assertEqual(clips.measure(), Clips(2, 100 * MB))
        self.assertEqual(clips.tidy(1, 1, NOW), Clips(2, 100 * MB))
        self.assertEqual(self.left(), [])

    def test_a_file_that_cannot_be_deleted(self):
        self.add("a", 3 * DAY)
        self.add("b", 2 * DAY)
        unlink = os.unlink

        def refuse(path, *args, **kwargs):
            if str(path).endswith("a.mp4"):
                raise PermissionError("not yours")
            unlink(path, *args, **kwargs)

        with (
            patch("pathlib.Path.unlink", lambda self, missing_ok=False: refuse(self)),
            self.assertLogs("frigate.assistants.clips", "WARNING") as logs,
        ):
            self.assertEqual(clips.tidy(1, 1, NOW).count, 1)

        # it keeps its entry, or nobody would ever find it again
        self.assertEqual(self.left(), ["a"])
        self.assertIn("not yours", logs.output[0])

    def test_without_a_picture(self):
        self.add("a", 2 * DAY, thumb_path="")
        os.unlink(os.path.join(self.folder, "a.webp"))
        self.assertEqual(clips.tidy(1, 1, NOW).count, 1)
        self.assertEqual(self.left(), [])

    def test_the_case_is_made_once(self):
        ExportCase.update(name="Visitors").execute()
        self.assertEqual(clips.open_case(), CASE_ID)
        self.assertEqual([case.name for case in ExportCase.select()], ["Visitors"])

        ExportCase.delete().execute()
        clips.open_case()
        self.assertEqual([case.name for case in ExportCase.select()], [CASE_NAME])


if __name__ == "__main__":
    unittest.main()
