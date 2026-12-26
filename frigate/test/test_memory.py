"""What keeps Frigate small, and its database quick."""

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from peewee import SqliteDatabase
from peewee_migrate import Router
from playhouse.sqliteq import SqliteQueueDatabase

from frigate.db.pragmas import get_pragmas
from frigate.db.statistics import Statistics
from frigate.models import Event
from frigate.util.memory import give_back_free_memory, give_back_large_blocks

EVENTS = '"main"."event"'

LATEST_OF_TWO_CAMERAS = (
    "SELECT id FROM event WHERE camera IN ('front', 'back')"
    " ORDER BY start_time DESC LIMIT 100"
)


def run_python(code: str) -> str:
    """What this prints in a Python of its own, which hasn't loaded anything yet."""
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=True,
        text=True,
        timeout=60,
    ).stdout.strip()


class TestLoadedModules(unittest.TestCase):
    def test_nothing_is_loaded_before_the_manager(self):
        """The process of the manager would keep a copy of it."""
        loaded = run_python(
            "import sys, frigate.__main__;"
            "print(*(m for m in sys.modules if m.startswith(('frigate', 'numpy', 'cv2'))))"
        )

        self.assertEqual(loaded.split(), ["frigate", "frigate.__main__"])

    def test_the_main_process_does_without_large_libraries(self):
        loaded = run_python(
            "import sys, frigate.app;"
            "print(*({'pandas', 'scipy', 'norfair'} & sys.modules.keys()))"
        )

        self.assertEqual(loaded, "")

    def test_text_models_only_load_their_library_when_they_are_used(self):
        loaded = run_python(
            "import sys, frigate.embeddings.maintainer;"
            "print('transformers' in sys.modules)"
        )

        self.assertEqual(loaded, "False")

    def test_shared_objects_are_left_alone(self):
        kept = run_python(
            "import gc, frigate.camera; before = len(gc.get_objects());"
            "import frigate.util.keep_shared;"
            "print(before <= gc.get_freeze_count(), len(gc.get_objects()) < before / 2)"
        )

        self.assertEqual(kept, "True True")


class TestFreeMemory(unittest.TestCase):
    def test_free_memory_is_given_back(self):
        """Even if it lies between things that are still needed."""
        before, after = run_python(
            "import re\n"
            "from frigate.util.memory import give_back_free_memory\n"
            "def used():\n"
            "    return int(re.search(r'RssAnon:\\s+(\\d+)', open('/proc/self/status').read())[1])\n"
            "blocks = [bytearray(10000) for _ in range(10000)]\n"
            "del blocks[:-1]\n"
            "before = used(); give_back_free_memory(); print(before // 1000, used() // 1000)"
        ).split()

        self.assertGreater(int(before), 90)
        self.assertLess(int(after), 40)

    def test_another_c_library_is_no_problem(self):
        with patch("ctypes.CDLL", return_value=object()):
            give_back_large_blocks()
            give_back_free_memory()


class TestDatabase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "frigate.db")

        self.count = 0
        self.statistics = Statistics(self.path)

        # with all the indexes that Frigate has
        with closing(SqliteDatabase(self.path)) as db:
            Router(db).run()

        self.statistics.refresh()

    def run_sql(self, sql: str) -> list[tuple]:
        with closing(SqliteDatabase(self.path)) as db:
            return db.execute_sql(sql).fetchall()

    def add_events(self, count: int) -> None:
        columns = {
            "label": "person",
            "top_score": 0.8,
            "score": 0.8,
            "false_positive": 0,
            "zones": "[]",
            "thumbnail": "",
            "region": "[]",
            "box": "[]",
            "area": 1,
            "plus_id": "",
            "model_hash": "",
            "detector_type": "",
            "model_type": "",
            "data": "{}",
        }

        with closing(SqliteDatabase(self.path)) as db, db.bind_ctx([Event]):
            with db.atomic():
                for i in range(self.count, self.count + count):
                    Event.insert(
                        id=str(i),
                        camera=("front", "back", "gate")[i % 3],
                        start_time=i,
                        end_time=i + 5,
                        **columns,
                    ).execute()

        self.count += count

    def get_plan(self) -> str:
        rows = self.run_sql(f"EXPLAIN QUERY PLAN {LATEST_OF_TWO_CAMERAS}")
        return "; ".join(row[3] for row in rows)

    def test_each_connection_gets_settings_of_its_own(self):
        """The database adds something to those that it's given."""
        db = SqliteQueueDatabase(self.path, pragmas=get_pragmas())
        self.addCleanup(db.stop)

        self.assertEqual(db.pragma("cache_size"), -2000)
        self.assertNotIn("journal_mode", get_pragmas())

    def test_the_latest_events_are_found_without_reading_all(self):
        self.add_events(3000)
        self.assertIn("TEMP B-TREE", self.get_plan())
        before = self.run_sql(LATEST_OF_TWO_CAMERAS)

        self.assertEqual(self.statistics.refresh(), [EVENTS])

        self.assertNotIn("TEMP B-TREE", self.get_plan())
        self.assertIn("event_start_time_end_time", self.get_plan())
        self.assertEqual(self.run_sql(LATEST_OF_TWO_CAMERAS), before)

    def test_it_counts_again_only_when_much_has_changed(self):
        self.assertEqual(self.statistics.refresh(), [])

        self.add_events(300)
        self.assertEqual(self.statistics.refresh(), [EVENTS])
        self.assertEqual(self.statistics.refresh(), [])

        self.add_events(300)
        self.assertEqual(self.statistics.refresh(), [])

        self.add_events(6000)
        self.assertEqual(self.statistics.refresh(), [EVENTS])
        self.assertEqual(self.statistics.refresh(), [])

    def test_tables_of_an_extension_are_no_problem(self):
        """The embeddings are in a table that only connections with sqlite-vec can read."""
        self.add_events(300)

        with closing(SqliteDatabase(self.path)) as db:
            db.execute_sql("PRAGMA writable_schema=1")
            db.execute_sql(
                "INSERT INTO sqlite_master (type, name, tbl_name, rootpage, sql) VALUES"
                " ('table', 'vec_thumbnails', 'vec_thumbnails', 0,"
                " 'CREATE VIRTUAL TABLE vec_thumbnails USING vec0(id)')"
            )

        self.assertEqual(self.statistics.refresh(), [EVENTS])
        self.assertNotIn("TEMP B-TREE", self.get_plan())

    def test_it_gives_up_before_others_wait_too_long(self):
        self.add_events(3000)

        with patch("frigate.db.statistics.LONGEST", -1):
            self.assertEqual(self.statistics.refresh(), [])

        # nobody is locked out, and it isn't tried again
        self.add_events(1)
        self.assertTrue(self.statistics.is_too_slow)
        self.assertEqual(self.statistics.refresh(), [])
        self.assertIn("TEMP B-TREE", self.get_plan())

        # only after the next start
        self.assertEqual(Statistics(self.path).refresh(), [EVENTS])


if __name__ == "__main__":
    unittest.main()
