"""Tests for finding out what's unusual, also after a restart."""

import io
import os
import stat
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import numpy as np
from peewee import OperationalError, SqliteDatabase

from frigate.config import FrigateConfig
from frigate.habits import keeper
from frigate.habits.habits import DAYS, Accepted, Habits, Reason
from frigate.habits.keeper import HabitKeeper, Visit, days_kept, tell
from frigate.models import Event
from frigate.review.types import SeverityEnum
from frigate.test.const import TEST_DB, TEST_DB_CLEANUPS, TEST_DB_PRAGMAS

HOUR = 3600.0
DAY = 24 * HOUR

# when somebody passes by every day
USUAL = 14

PAVEMENT = [(0.0, 0.4), (0.5, 0.4), (1.0, 0.4)]
OVER_THE_LAWN = [(1.0, 0.45), (0.95, 0.7), (0.9, 0.95)]


def walk(start: float, places: list[tuple[float, float]]) -> list[Any]:
    return [[list(place), start + 5 * i] for i, place in enumerate(places)]


class KeeperTest(unittest.TestCase):
    def setUp(self) -> None:
        self.db = SqliteDatabase(TEST_DB, pragmas=TEST_DB_PRAGMAS)
        self.addCleanup(self._remove_database)
        binding = self.db.bind_ctx([Event])
        binding.__enter__()
        self.addCleanup(binding.__exit__, None, None, None)
        self.db.create_tables([Event])

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "habits.npz")
        self.config = self.make_config()
        # Everything is as if it was noon, no matter when this runs
        self.today = time.time() // DAY * DAY
        self.set_time(self.today + 12 * HOUR)
        self.keeper = self.start()

    def _remove_database(self) -> None:
        self.db.close()

        for path in TEST_DB_CLEANUPS:
            if os.path.exists(path):
                os.remove(path)

    def set_time(self, now: float) -> None:
        patcher = patch.object(keeper.time, "time", lambda: now)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def make_config(camera: dict[str, Any] | None = None, **options: Any) -> Any:
        front = {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}]
            },
            "detect": {"enabled": True, "width": 640, "height": 360, "fps": 5},
            "objects": {"track": ["person", "dog"]},
            "snapshots": {"enabled": True, "retain": {"default": DAYS}},
            **(camera or {}),
        }
        return FrigateConfig(
            **{
                "mqtt": {"enabled": False},
                "cameras": {"front": front, "back": front},
                **options,
            }
        )

    def start(self) -> HabitKeeper:
        """Start Frigate."""
        started = HabitKeeper(lambda: self.config, threading.Event(), self.path)
        started._load()
        return started

    def know(
        self,
        start: float,
        places: list[tuple[float, float]] = PAVEMENT,
        camera: str = "front",
        label: str = "person",
        sub_label: str | None = None,
        **data: Any,
    ) -> None:
        """Have an object in the database."""
        Event.insert(
            id=f"{start}-{label}-{camera}",
            label=label,
            sub_label=sub_label,
            camera=camera,
            start_time=start,
            end_time=start + 10,
            top_score=0,
            score=0,
            false_positive=False,
            zones=[],
            thumbnail="",
            region=[],
            box=[],
            area=0,
            plus_id="",
            model_hash="",
            detector_type="",
            model_type="",
            data={"type": "object", "path_data": walk(start, places), **data},
        ).execute()

    def know_weeks(self, days: int = DAYS, **options: Any) -> None:
        """Somebody has passed by every day at the same time, until yesterday."""
        for day in range(1, days + 1):
            self.know(self.today - day * DAY + USUAL * HOUR, **options)

    def make_object(
        self,
        hour: float = 20,
        places: list[tuple[float, float]] = PAVEMENT,
        camera: str = "front",
        label: str = "person",
        **changes: Any,
    ) -> Any:
        """Have somebody pass by today."""
        start = self.today + hour * HOUR
        return SimpleNamespace(
            **{
                "camera_config": self.config.cameras[camera],
                "obj_data": {
                    "label": label,
                    "start_time": start,
                    "end_time": start + 10,
                    "position_changes": 1,
                    **changes.pop("obj_data", {}),
                },
                "path_data": walk(start, places),
                "false_positive": False,
                "max_severity": SeverityEnum.alert,
                "has_snapshot": True,
                "unusual": None,
                **changes,
            }
        )

    def check(self, obj: Any, of: HabitKeeper | None = None) -> str | None:
        """Get what's unusual about somebody."""
        (of or self.keeper).check(obj, obj.obj_data["end_time"])
        return obj.unusual and obj.unusual["reason"]

    def days_seen(self, hour: int = USUAL, label: str = "person") -> tuple[int, int]:
        """Get on how many days they were seen at an hour, and could have been."""
        known = self.keeper.describe(self.config.cameras["front"])["objects"][label]
        return known["seen"][hour], known["watched"][hour]


class TestTheFirstStart(KeeperTest):
    def test_knows_what_has_happened_before(self) -> None:
        self.know_weeks()

        self.assertIsNone(self.check(self.make_object()))
        self.keeper.catch_up()

        self.assertEqual(self.days_seen(), (DAYS, DAYS))
        late = self.make_object(hour=20)
        self.assertEqual(self.check(late), "time")
        self.assertEqual(
            late.unusual,
            {
                "reason": "time",
                "time": self.today + 20 * HOUR + 10,
                "days": DAYS,
                "seen": 0,
                "usual": None,
            },
        )
        self.assertIsNone(self.check(self.make_object(hour=USUAL)))

    def test_does_not_count_on_what_was_deleted(self) -> None:
        for camera, days in (
            (
                {
                    "snapshots": {"enabled": True, "retain": {"default": 5}},
                    "record": {"enabled": False},
                },
                5,
            ),
            (
                {
                    "snapshots": {
                        "enabled": True,
                        "retain": {"objects": {"person": 9}},
                    },
                    "record": {"enabled": False},
                },
                9,
            ),
            ({"snapshots": {"enabled": False}, "record": {"enabled": False}}, 0),
            (
                {
                    "snapshots": {"enabled": False},
                    "record": {
                        "enabled": True,
                        "alerts": {"retain": {"days": 12}},
                        "detections": {"retain": {"days": 8}},
                    },
                },
                8,
            ),
        ):
            with self.subTest(camera=camera):
                config = self.make_config(camera).cameras["front"]
                self.assertEqual(days_kept(config, "person"), days)

        # some are kept for longer than others
        self.know_weeks()
        self.config = self.make_config(
            {
                "snapshots": {"enabled": True, "retain": {"default": 5}},
                "record": {"enabled": False},
            }
        )
        self.keeper.catch_up()

        self.assertEqual(self.days_seen(), (5, 5))
        self.assertIsNone(self.check(self.make_object()))

    def test_a_kind_that_was_added_lately(self) -> None:
        self.know_weeks()
        self.know(self.today - 3 * DAY, label="dog")
        self.keeper.catch_up()

        self.assertEqual(self.days_seen(label="dog"), (0, 3))
        self.assertIsNone(self.check(self.make_object(label="dog")))

    def test_was_not_running_on_some_days(self) -> None:
        for day in (27, 26, 20, 3, 2):
            self.know(self.today - day * DAY + USUAL * HOUR)

        # something was seen elsewhere
        self.know(self.today - 10 * DAY, camera="back")
        self.keeper.catch_up()

        self.assertEqual(self.days_seen(), (5, 6))

    def test_leaves_out_what_does_not_tell(self) -> None:
        self.know_weeks()
        evening = self.today - DAY + 20 * HOUR
        self.know(evening, sub_label="Sam")
        self.know(evening + 1, type="audio")
        self.know(evening + 2, label="horse")
        self.know(evening + 3, path_data=[])
        self.keeper.catch_up()

        self.assertEqual(self.days_seen(20), (0, DAYS))

        # that isn't a name
        self.know(evening + 4, sub_label="amazon")
        self.config = self.make_config(
            {"objects": {"track": ["person", "dog", "car"]}},
        )
        with patch.object(type(self.config), "all_attributes", ["amazon"], create=True):
            self.keeper = self.start()
            self.keeper.catch_up()

        self.assertEqual(self.days_seen(20), (1, DAYS))

    def test_who_leaves_while_it_reads(self) -> None:
        self.know_weeks()
        learn = self.keeper.learn

        def leave(*_: Any) -> list[dict[str, Any]]:
            learn(self.make_object(hour=11))
            return []

        with patch.object(keeper, "_load_objects", leave):
            self.keeper.catch_up()

        self.keeper.watch("front", self.today + 11 * HOUR)
        habit = self.keeper.habits.of("front", "person")
        self.assertEqual(habit.on(int(self.today // DAY)).stays.sum(), 1)

    def test_frigate_stops_while_it_reads(self) -> None:
        self.know_weeks()
        self.keeper.stop_event.set()
        self.keeper.catch_up()
        self.assertEqual(self.keeper.ready, set())

        with patch.object(keeper, "is_on", lambda camera: camera.name == "front"):
            self.keeper._get_to_know(self.config.cameras["front"])

        self.assertEqual(self.keeper.ready, set())
        self.keeper.save()

        # and starts again
        self.keeper = self.start()
        self.keeper.catch_up()
        self.assertEqual(self.days_seen(), (DAYS, DAYS))

    def test_the_database_does_not_answer(self) -> None:
        with patch.object(keeper, "_find_objects", side_effect=OperationalError):
            with self.assertLogs(keeper.logger, "ERROR"):
                self.keeper.catch_up()

        self.assertEqual(self.keeper.ready, {"front", "back"})


class TestLater(KeeperTest):
    def setUp(self) -> None:
        super().setUp()
        self.know_weeks()
        self.keeper.catch_up()

    def test_remembers_after_a_restart(self) -> None:
        self.keeper.watch("front", self.today + 12 * HOUR)
        self.keeper.learn(self.make_object(hour=11.5))
        self.keeper.save()
        before = self.keeper.describe(self.config.cameras["front"])
        # this would be gone by now
        Event.delete().execute()

        self.set_time(self.today + 12.5 * HOUR)
        self.keeper = self.start()
        self.assertFalse(self.keeper.can_tell("front", "person", self.today))
        self.keeper.catch_up()

        self.assertEqual(self.keeper.describe(self.config.cameras["front"]), before)
        self.assertEqual(self.check(self.make_object(hour=20)), "time")
        habit = self.keeper.habits.of("front", "person")
        self.assertEqual(habit.on(int(self.today // DAY)).stays.sum(), 1)
        self.assertEqual(sum(day.tried for day in habit.days.values()), 21 + 1)

    def test_reads_what_it_has_missed(self) -> None:
        self.keeper.save()

        # an older version was used for a few days
        self.set_time(self.today + 3 * DAY)
        for day in range(3):
            self.know(self.today + day * DAY + 18 * HOUR)

        self.keeper = self.start()
        self.keeper.catch_up()

        # those from before weren't counted once more
        habit = self.keeper.habits.of("front", "person")
        self.assertEqual({int(day.stays.sum()) for day in habit.days.values()}, {1})
        self.assertEqual(self.days_seen(18), (3, DAYS))

    def test_a_short_break_was_a_break(self) -> None:
        self.keeper.watch("front", self.today + 12 * HOUR)
        self.keeper.save()
        self.set_time(self.today + 22 * HOUR)
        self.know(self.today + 21.9 * HOUR)

        self.keeper = self.start()
        self.keeper.catch_up()

        today = self.keeper.habits.of("front", "person").on(int(self.today // DAY))
        self.assertTrue(today.watched[12])
        self.assertFalse(today.watched[18])
        self.assertEqual(today.stays.sum(), 1)

    def test_a_file_that_cannot_be_read(self) -> None:
        self.keeper.save()

        with open(self.path, "rb") as file:
            content = file.read()

        # the names of what's inside are at the end
        names = content.rindex(b"PK\x01\x02")
        for name, damaged in {
            "empty": b"",
            "something else": b"nothing",
            "cut off": content[:1000],
            "changed data": content[:200] + bytes(40) + content[240:],
            "changed names": content[:names] + bytes(20) + content[names + 20 :],
            "from another version": self.pack_other_version(),
        }.items():
            with self.subTest(name):
                with open(self.path, "wb") as file:
                    file.write(damaged)

                with self.assertLogs(keeper.logger, "WARNING"):
                    self.keeper = self.start()

                self.keeper.catch_up()
                self.assertEqual(self.days_seen(), (DAYS, DAYS))

    @staticmethod
    def pack_other_version() -> bytes:
        file = io.BytesIO()

        with patch.object(keeper, "VERSION", 2):
            np.savez_compressed(file, **keeper._pack(Habits(), {}))

        return file.getvalue()

    def test_nobody_else_can_read_it(self) -> None:
        self.keeper.save()

        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["habits.npz"])

    def test_cannot_be_saved(self) -> None:
        self.keeper.path = "/dev/null/habits.npz"

        with self.assertLogs(keeper.logger, "ERROR"):
            self.keeper.save()

    def test_notes_when_it_watches(self) -> None:
        self.assertFalse(self.keeper.can_tell("nowhere", "person", self.today))
        at = self.today + 13 * HOUR
        day = int(self.today // DAY)
        watched = self.keeper.habits.of("front", "dog").on(day).watched

        self.config.cameras["front"].detect.enabled = False
        self.keeper.watch("front", at)
        self.keeper.watch("somewhere", at)
        self.assertFalse(watched[13])

        self.config.cameras["front"].detect.enabled = True
        self.keeper.watch("front", at)
        self.assertTrue(watched[13])

    def test_can_be_switched_off(self) -> None:
        self.config.cameras["front"].review.unusual.enabled = False
        self.keeper.catch_up()

        obj = self.make_object(unusual={"reason": "time"})
        self.assertIsNone(self.check(obj))
        self.keeper.learn(obj)
        self.assertEqual(self.keeper.waiting, {})
        self.assertFalse(self.keeper.describe(obj.camera_config)["enabled"])

        self.config.cameras["front"].review.unusual.enabled = True
        self.keeper.catch_up()
        self.assertEqual(self.check(self.make_object()), "time")

    def test_not_in_a_replay(self) -> None:
        camera = self.config.cameras["front"].model_copy()
        camera.name = "_replay_front"

        self.assertFalse(keeper.is_on(camera))


class TestObjects(KeeperTest):
    def setUp(self) -> None:
        super().setUp()
        self.know_weeks()
        self.keeper.catch_up()

    def test_some_do_not_count(self) -> None:
        for changes in (
            {"false_positive": True},
            {"obj_data": {"position_changes": 0}},
            {"max_severity": None, "has_snapshot": False},
            {"path_data": []},
            {"obj_data": {"sub_label": ("Sam", 0.9)}},
        ):
            with self.subTest(changes=changes):
                obj = self.make_object(**changes)
                self.assertIsNone(self.check(obj))
                self.keeper.learn(obj)

        self.assertEqual(self.days_seen(20), (0, DAYS))
        self.set_time(self.today + DAY)
        self.assertEqual(self.days_seen(20), (0, DAYS - 1))

    def test_somebody_is_recognized_after_a_while(self) -> None:
        obj = self.make_object()
        self.assertEqual(self.check(obj), "time")

        obj.obj_data["sub_label"] = ("Sam", 0.9)

        self.assertIsNone(self.check(obj))

    def test_stays_unusual(self) -> None:
        obj = self.make_object()
        self.check(obj)
        first = obj.unusual

        obj.obj_data["end_time"] += 100
        self.check(obj)

        self.assertIs(obj.unusual, first)

    def test_learns_from_those_who_leave(self) -> None:
        self.keeper.learn(self.make_object(hour=20))
        self.set_time(self.today + DAY)

        self.assertEqual(self.days_seen(20)[0], 1)

    def test_a_camera_that_follows_people(self) -> None:
        self.know_weeks(places=[(0.0, 0.41), (1.0, 0.41)], label="dog")
        self.keeper = self.start()
        self.keeper.catch_up()
        obj = self.make_object(hour=USUAL, places=OVER_THE_LAWN)
        self.assertEqual(self.check(obj), "place")

        obj.unusual = None
        obj.camera_config.onvif.autotracking.enabled_in_config = True
        self.assertIsNone(self.check(obj))

    def test_somebody_who_was_found_later(self) -> None:
        start = self.today - 2 * DAY + 20 * HOUR
        visit = Visit("person", start, start + 10, walk(start, PAVEMENT))
        camera = self.config.cameras["front"]

        unusual = self.keeper.look_back(camera, visit)

        assert unusual is not None
        self.assertEqual((unusual["reason"], unusual["days"]), ("time", DAYS - 2))
        self.assertEqual(self.days_seen(20), (1, DAYS))

        camera.review.unusual.enabled = False
        self.assertIsNone(self.keeper.look_back(camera, visit))


class TestUsers(KeeperTest):
    def setUp(self) -> None:
        super().setUp()
        self.know_weeks()
        self.keeper.catch_up()
        start = self.today + 9 * HOUR
        self.accepted = Accepted(
            "1", Reason.time, start, 10.0, walk(start + 11 * HOUR, PAVEMENT)
        )

    def test_something_is_normal(self) -> None:
        self.keeper.accept("front", "person", self.accepted)

        self.assertIsNone(self.check(self.make_object(hour=20)))
        self.assertEqual(self.keeper.accepted_ids(), {"1"})
        known = self.keeper.describe(self.config.cameras["front"])["objects"]
        self.assertEqual(
            known["person"]["accepted"],
            [
                {
                    "id": "1",
                    "reason": "time",
                    "until": self.accepted.time + DAYS * DAY,
                }
            ],
        )

        # also after a restart
        self.keeper = self.start()
        self.assertEqual(self.keeper.accepted_ids(), {"1"})
        self.keeper.catch_up()
        self.assertIsNone(self.check(self.make_object(hour=20)))

        self.assertTrue(self.keeper.take_back("1"))
        self.assertFalse(self.keeper.take_back("1"))
        self.assertEqual(self.check(self.make_object(hour=20)), "time")
        self.assertEqual(self.start().accepted_ids(), set())

    def test_something_is_normal_while_it_reads(self) -> None:
        self.keeper = self.start()
        find = keeper._find_objects

        def accept(camera: str, start: float) -> list[str]:
            self.keeper.accept("front", "person", self.accepted)
            return find(camera, start)

        with patch.object(keeper, "_find_objects", accept):
            self.keeper.catch_up()

        self.assertEqual(self.keeper.accepted_ids(), {"1"})
        self.assertEqual(self.days_seen(), (DAYS, DAYS))

    def test_starts_anew(self) -> None:
        self.keeper.start_anew("front")

        self.assertEqual(self.days_seen(), (0, 0))
        self.assertIsNone(self.check(self.make_object()))
        self.assertIsNotNone(self.keeper.habits.habits.get(("back", "person")) or 1)

        # the database still has all of them
        self.set_time(self.today + 12.1 * HOUR)
        self.keeper = self.start()
        self.keeper.catch_up()
        self.assertEqual(self.days_seen(), (0, 0))

    def test_starts_anew_while_it_reads(self) -> None:
        self.keeper = self.start()
        find = keeper._find_objects

        def forget(camera: str, start: float) -> list[str]:
            if camera == "front":
                self.keeper.start_anew(camera)

            return find(camera, start)

        with patch.object(keeper, "_find_objects", forget):
            self.keeper.catch_up()

        self.assertIn("front", self.keeper.ready)
        self.assertEqual(self.days_seen(), (0, 0))

    def test_a_camera_is_deleted(self) -> None:
        self.keeper.remove("front")

        self.assertEqual(self.keeper.ready, {"back"})
        self.assertNotIn("front", self.keeper.known_until)

    def test_a_camera_was_deleted_by_hand(self) -> None:
        self.keeper.save()
        del self.config.cameras["front"]

        self.assertEqual(list(self.start().known_until), ["back"])


class TestWords(unittest.TestCase):
    def test_tells_what_is_unusual(self) -> None:
        for reason, label, words in (
            ("kind", "elephant", "There's hardly ever an elephant here"),
            ("time", "person", "There's hardly ever a person here at this time"),
            ("place", "fire_truck", "There's hardly ever a fire truck at this spot"),
            ("stay", "person", "A person was there for much longer than usual"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(tell({"reason": reason, "label": label}), words)


class TestTheThread(KeeperTest):
    def test_reads_and_saves(self) -> None:
        self.know_weeks()
        self.keeper.start()

        for _ in range(500):
            if self.keeper.ready == {"front", "back"}:
                break

            time.sleep(0.01)

        self.keeper.stop_event.set()
        self.keeper.finish()

        self.assertFalse(self.keeper.is_alive())
        self.keeper = self.start()
        self.assertEqual(self.days_seen(), (DAYS, DAYS))


if __name__ == "__main__":
    unittest.main()
