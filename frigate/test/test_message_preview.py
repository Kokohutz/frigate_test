"""Tests for showing what a rule would have told people about."""

import random
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from peewee import SqliteDatabase

from frigate.config import MessageRuleConfig
from frigate.messages import preview as preview_module
from frigate.messages.history import (
    find_nameless,
    load_sighting,
    load_sightings,
    was_anybody_there,
)
from frigate.messages.preview import preview
from frigate.messages.rules import DAY, HOUR, MINUTE, Rule, Sighting
from frigate.models import Event, KnownName
from frigate.test.message_home import (
    BERLIN,
    MIDDLE,
    NOON,
    RIGHT_HALF,
    Clock,
    WatcherTest,
    across,
    at,
    make_config,
    walk,
)

# seconds until it's certain that something is out of view: 25 pictures, 5 a second
GONE_AFTER = 5


def store(
    path: list[tuple[float, tuple[float, float]]],
    camera: str = "front",
    label: str = "person",
    end: float | None = None,
    is_there: bool = False,
    data: dict[str, Any] | None = None,
    **fields: Any,
) -> str:
    """Have an object in the database."""
    start = path[0][0] if path else NOON
    last = path[-1][0] if path else NOON
    id = f"{start}-{Event.select().count()}"
    Event.insert(
        **{
            "id": id,
            "label": label,
            "sub_label": None,
            "camera": camera,
            "start_time": start,
            "end_time": None if is_there else (end or last) + GONE_AFTER,
            "top_score": 0,
            "score": 0,
            "false_positive": False,
            "zones": [],
            "thumbnail": "",
            "region": [],
            "box": [],
            "area": 0,
            "plus_id": "",
            "model_hash": "",
            "detector_type": "",
            "model_type": "",
            "data": {
                "type": "object",
                "path_data": [[list(place), time] for time, place in path],
                **(data or {}),
            },
            **fields,
        }
    ).execute()
    return id


def set_up_database(test: unittest.TestCase) -> None:
    db = SqliteDatabase(":memory:")
    test.addCleanup(db.close)
    test.enterContext(db.bind_ctx([Event, KnownName]))

    # the migrations allow this as well
    with patch.object(Event.end_time, "null", True):
        db.create_tables([Event, KnownName])


class TestHistory(unittest.TestCase):
    def setUp(self) -> None:
        set_up_database(self)
        self.config = make_config()

    def load(self, start: float, end: float, cameras: Any = ("front",)) -> list[str]:
        return [sighting.id for sighting in self.find(start, end, cameras=cameras)]

    def find(self, start: float, end: float, **settings: Any) -> list[Sighting]:
        rule = MessageRuleConfig(name="any", **{"cameras": ["front"], **settings})
        return list(load_sightings(self.config, Rule(rule, BERLIN), start, end))

    def test_what_was_there(self) -> None:
        before = store(across(start=NOON - 100))
        until_then = store(across(start=NOON - 5))
        then = store(across(start=NOON + 20))
        store(across(start=NOON + 30), camera="yard")
        after = store(across(start=NOON + 60))

        self.assertEqual(self.load(NOON, NOON + 60), [then, until_then])
        self.assertEqual(
            self.load(NOON - 200, NOON + 200), [after, then, until_then, before]
        )
        self.assertEqual(self.load(NOON, NOON + 60, cameras=["removed"]), [])

    def test_the_newest_come_first(self) -> None:
        """From all cameras, so that only old ones are missing if there are too many."""
        ids = [
            store(across(start=NOON + i), camera=camera)
            for i, camera in enumerate(("front", "yard", "yard", "front", "yard"))
        ]
        self.assertEqual(
            self.load(NOON, NOON + 60, cameras=("front", "yard")), ids[::-1]
        )

    def test_what_it_was(self) -> None:
        unusual = {"reason": "time", "time": NOON}
        store(
            across(),
            label="car",
            sub_label="amazon",
            zones=["gate"],
            data={"recognized_license_plate": "B-XY 123", "unusual": unusual},
        )

        [car] = self.find(NOON - 1, NOON + 1)
        self.assertEqual(
            (car.label, car.name, car.plate), ("car", "amazon", "B-XY 123")
        )
        self.assertEqual((car.zones, car.unusual), (["gate"], unusual))
        self.assertEqual(car.start, NOON)
        # when it was seen last, not when that was certain
        self.assertEqual(car.end, NOON + 10)
        self.assertEqual(car.path, across())

    def test_only_one(self) -> None:
        store(across(start=NOON - 100))
        id = store(across(), sub_label="Alex", zones=["gate"])

        [expected] = self.find(NOON - 1, NOON + 1)
        self.assertEqual(load_sighting(self.config, id), expected)

        for other in (
            "deleted",
            store(across(), is_there=True),
            store(across(), camera="removed"),
            store([]),
        ):
            self.assertIsNone(load_sighting(self.config, other))

    def test_what_is_still_there(self) -> None:
        store(across(), is_there=True)

        [person] = self.find(NOON - 1, NOON + 60)
        self.assertEqual(person.end, NOON + 60 - GONE_AFTER)

    def test_what_did_not_move_or_is_no_object(self) -> None:
        store([])
        store(across(), data={"type": "audio"})
        store(across(), data={"type": "api"})

        self.assertEqual(self.load(NOON - 1, NOON + 60), [])

    def test_sounds(self) -> None:
        store(across(), data={"type": "audio"}, label="bark")
        store(across(start=NOON + 5), data={"type": "audio"}, label="siren")
        # it has the same name, but that's something to see
        store(across(start=NOON + 6), label="siren")
        store(across(), data={"type": "audio"}, label="siren", camera="yard")

        [siren] = self.find(NOON - 1, NOON + 60, sounds=["siren", "shatter"])
        self.assertEqual((siren.camera, siren.label), ("front", "siren"))
        self.assertEqual((siren.start, list(siren.path)), (NOON + 5, []))

    def test_many(self) -> None:
        """They are read in several parts."""
        ids = [store(walk((0.5, 0.5), start=NOON + i // 3)) for i in range(1200)]

        found = self.load(NOON - 1, NOON + HOUR)
        self.assertEqual(len(found), len(ids))
        self.assertEqual(set(found), set(ids))

    def test_somebody_was_there(self) -> None:
        def ask(start: float, end: float, **settings: Any) -> bool:
            rule = MessageRuleConfig(name="Rule", **settings)
            return was_anybody_there(self.config, Rule(rule, BERLIN), start, end)

        # somebody who sits there for an hour
        store(walk((0.7, 0.5)), end=NOON + HOUR)

        self.assertTrue(ask(NOON + 600, NOON + 660))
        self.assertTrue(ask(NOON + 600, NOON + 660, cameras=["front", "old"]))
        self.assertFalse(ask(NOON + 600, NOON + 660, cameras=["yard"]))
        self.assertFalse(ask(NOON + 600, NOON + 660, objects=["dog"]))
        self.assertFalse(ask(NOON - 600, NOON))
        self.assertFalse(ask(NOON + HOUR + 60, NOON + 2 * HOUR))

    def test_people_who_were_not_recognized(self) -> None:
        def ask(*names: str, **settings: Any) -> list[float]:
            rule = MessageRuleConfig(name="Rule", names=list(names), **settings)
            found = find_nameless(
                self.config, Rule(rule, BERLIN), NOON - HOUR, NOON + HOUR
            )
            return [round((moment - NOON) / MINUTE) for moment in found]

        for id, (kind, name) in enumerate((("people", "Agent 7"), ("vehicles", "Van"))):
            KnownName.insert(id=id, kind=kind, name=name, created_at=NOON).execute()

        store(across(start=NOON + 600))
        store(across(start=NOON + 60))
        # somebody who was there before already
        store(walk((0.1, 0.5), start=NOON - 2 * HOUR), end=NOON, camera="yard")
        # others don't matter
        store(across(start=NOON + 120), sub_label="Sam")
        store(across(start=NOON + 180), label="car")
        store(across(start=NOON + 2 * HOUR))

        self.assertEqual(ask("Alex"), [-60, 1, 10])
        self.assertEqual(ask("agent 7", cameras=["front"]), [1, 10])
        self.assertEqual(ask("Van", "Alex"), [-60, 1, 10])
        # only who was in that part of the picture
        left = {"cameras": ["yard"], "area": "0,0,0.3,0,0.3,1,0,1"}
        self.assertEqual(ask("Alex", **left), [-60])
        right = {"cameras": ["yard"], "area": RIGHT_HALF}
        self.assertEqual(ask("Alex", **right), [])
        self.assertEqual(ask("Alex", objects=["dog"]), [])
        # nobody waits for people
        self.assertEqual(ask("Van"), [])
        self.assertEqual(ask("B-XY 123"), [])
        self.assertEqual(ask(), [])


class PreviewTest(unittest.TestCase):
    now = at("2026-12-23 18:00")

    def setUp(self) -> None:
        set_up_database(self)
        self.clock = Clock(self.now)
        self.enterContext(patch.object(preview_module, "time", self.clock))
        self.config = make_config(messages={"timezone": "Europe/Berlin"})
        self.find_strangers = MagicMock(return_value=set())

    def preview(self, **settings: Any) -> dict[str, Any]:
        rule = MessageRuleConfig(name="Rule", **settings)
        return preview(self.config, rule, self.find_strangers)


class TestPreview(PreviewTest):
    def test_looks(self) -> None:
        kinds = (("red", "pickup"), ("blue", "pickup"), ("red", "car"))
        red_pickup, blue_pickup, red_car = (
            store(
                across(start=self.now - 600 + 100 * i),
                label="car",
                data={"looks": {"vehicle_color": color, "vehicle_type": kind}},
            )
            for i, (color, kind) in enumerate(kinds)
        )
        fox = store(
            across(start=self.now - 200), label="dog", data={"looks": {"animal": "fox"}}
        )
        store(across(start=self.now - 100), label="car")

        for looks, found in (
            (["red"], [red_car, red_pickup]),
            (["red", "blue", "pickup"], [blue_pickup, red_pickup]),
            (["fox"], [fox]),
        ):
            with self.subTest(looks=looks):
                messages = self.preview(looks=looks, pause=0)["messages"]
                self.assertEqual([one["id"] for one in messages], found)

        [message] = self.preview(looks=["fox"])["messages"]
        self.assertTrue(message["text"].startswith("Fox at Front"))

    def test_strangers(self) -> None:
        nobody, known = (
            store(across(start=self.now - ago), sub_label=name)
            for ago, name in ((600, None), (500, "Alex"))
        )
        stranger = store(across(start=self.now - 400))
        plates = {"recognized_license_plate": "ABC123"}
        car = store(across(start=self.now - 300), label="car", data=plates)
        store(across(start=self.now - 200), label="car", data=plates, sub_label="Van")
        store(across(start=self.now - 100), label="car")
        self.find_strangers.return_value = {stranger, known}

        found = self.preview(strangers=True, pause=0)
        self.assertEqual([one["id"] for one in found["messages"]], [car, stranger])
        self.assertEqual(
            [one["text"].split(",")[0] for one in found["messages"]],
            ["Unknown car (ABC123) at Front", "Somebody unknown at Front"],
        )
        # the others have a name, or aren't people
        [call] = self.find_strangers.call_args_list
        self.assertEqual(set(call.args[0]), {nobody, stranger})

        # everybody else doesn't have to be looked up
        self.assertEqual(self.preview(pause=0)["count"], 6)
        self.assertEqual(self.find_strangers.call_count, 1)

    def test_the_last_seven_days(self) -> None:
        store(across(start=at("2026-12-16 23:59")))
        store(across(start=at("2026-12-17 00:01")))

        for minute in (0, 1, 20):
            store(across(start=at("2026-12-23 09:00") + minute * MINUTE))

        found = self.preview()
        self.assertEqual(found["since"], at("2026-12-17 00:00"))
        self.assertEqual(found["known_since"], at("2026-12-16 23:59"))
        self.assertEqual(
            [(day["date"], day["found"], day["messages"]) for day in found["days"]],
            [
                ("2026-12-17", 1, 1),
                ("2026-12-18", 0, 0),
                ("2026-12-19", 0, 0),
                ("2026-12-20", 0, 0),
                ("2026-12-21", 0, 0),
                ("2026-12-22", 0, 0),
                # one of them came right after another one
                ("2026-12-23", 3, 2),
            ],
        )
        self.assertEqual(found["count"], 3)
        self.assertEqual(
            [message["time"] for message in found["messages"]],
            [
                at("2026-12-23 09:20"),
                at("2026-12-23 09:00"),
                at("2026-12-17 00:01"),
            ],
        )

    def test_what_a_message_says(self) -> None:
        id = store(across(start=self.now - 600), label="car", sub_label="amazon")
        store(across(start=self.now - 500), label="car")
        store(across(start=self.now - 200), label="car")

        found = self.preview(cameras=["front"])
        self.assertEqual(
            found["messages"][1],
            {
                "time": self.now - 600,
                "id": id,
                "camera": "front",
                "label": "car",
                "name": "amazon",
                "plate": None,
                "text": "Car (Amazon) at Front, 17:50",
            },
        )
        self.assertEqual(
            found["messages"][0]["text"],
            "Car at Front, 17:56\n1 more since the last message.",
        )

    def test_sounds(self) -> None:
        sound = {"type": "audio"}
        store(across(start=self.now - 900), label="car")
        self.assertIsNone(self.preview(sounds=["bark"])["known_since"])

        for ago, label in ((600, "bark"), (590, "fire_alarm"), (580, "bark")):
            store(across(start=self.now - ago), label=label, data=sound)

        store(across(start=self.now - 700), label="siren", data=sound)
        found = self.preview(sounds=["bark", "fire_alarm"])
        # somebody has listened to them since then
        self.assertEqual(found["known_since"], self.now - 700)
        self.assertEqual(found["days"][-1]["found"], 3)
        self.assertEqual(
            [message["text"] for message in found["messages"]],
            [
                "Smoke alarm heard at Front, 17:50",
                "Barking dog heard at Front, 17:50",
            ],
        )

    def test_nothing_is_stored_yet(self) -> None:
        found = self.preview()
        self.assertIsNone(found["known_since"])
        self.assertEqual((found["count"], found["messages"]), (0, []))
        self.assertEqual(len(found["days"]), 7)

    def test_only_its_cameras_matter(self) -> None:
        store(across(start=self.now - 600))
        store(across(start=self.now - 900), camera="yard")

        self.assertEqual(self.preview(cameras=["front"])["known_since"], self.now - 600)
        self.assertEqual(self.preview()["known_since"], self.now - 900)

        # one that's gone
        found = self.preview(cameras=["old"])
        self.assertEqual((found["count"], found["known_since"]), (0, None))

    def test_somebody_was_there_at_midnight(self) -> None:
        store(across(start=at("2026-12-17 00:00") - 5))

        found = self.preview()
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["messages"][0]["time"], at("2026-12-17 00:00"))

    def test_only_the_last_messages_are_shown(self) -> None:
        for hour in range(60):
            store(across(start=self.now - 600 - hour * HOUR))

        found = self.preview()
        self.assertEqual(found["count"], 60)
        self.assertEqual(len(found["messages"]), preview_module.MOST_SHOWN)
        self.assertEqual(found["messages"][0]["time"], self.now - 600)

    def test_only_so_many_objects_are_looked_at(self) -> None:
        self.enterContext(patch.object(preview_module, "MOST_OBJECTS", 30))

        for hour in range(60):
            store(across(start=self.now - 600 - hour * HOUR))

        found = self.preview()
        self.assertEqual(found["since"], self.now - 600 - 29 * HOUR)
        self.assertEqual(found["count"], 30)

    def test_it_does_not_take_long(self) -> None:
        """A small server has other things to do, too."""
        for hour in range(10):
            store(across(start=self.now - 600 - hour * HOUR))

        def go_on() -> float:
            self.clock.now += 1
            return self.clock.now

        self.enterContext(patch.object(self.clock, "monotonic", go_on))
        found = self.preview()
        self.assertEqual(found["since"], self.now - 600 - 2 * HOUR)
        self.assertEqual(found["count"], 3)

    def test_nobody(self) -> None:
        for day in (18, 19, 20, 22, 23):
            store(across(start=at(f"2026-12-{day} 07:30")))

        # only a dog, and somebody in another place
        store(across(start=at("2026-12-17 07:30")), label="dog")
        store(across(start=at("2026-12-21 07:30")), camera="yard")

        found = self.preview(
            nobody=True,
            objects=["person"],
            cameras=["front"],
            start="06:00",
            end="10:00",
        )
        self.assertEqual(found["count"], 2)
        self.assertEqual(
            found["messages"],
            [
                {
                    "time": at(f"2026-12-{day} 10:00"),
                    "start": at(f"2026-12-{day} 06:00"),
                }
                for day in (21, 17)
            ],
        )
        self.assertEqual([day["found"] for day in found["days"]], [1] * 7)
        self.assertEqual(
            [day["messages"] for day in found["days"]], [1, 0, 0, 0, 1, 0, 0]
        )

    def test_nobody_at_night(self) -> None:
        """What's before the first day isn't known, and the last night isn't over."""
        found = self.preview(nobody=True, start="17:00", end="04:00")
        self.assertEqual(found["count"], 6)
        self.assertEqual(found["messages"][0]["time"], at("2026-12-23 04:00"))
        self.assertEqual(found["messages"][-1]["start"], at("2026-12-17 17:00"))


class TestSameAsLive(WatcherTest):
    """What's shown in advance is what comes."""

    rules: list[dict[str, Any]] = [
        {},
        {"pause": 0},
        {"pause": 30, "cameras": ["front"]},
        {"stays": 45, "pause": 0},
        {"stays": 200},
        {"start": "12:30", "end": "14:00", "pause": 1},
        {"cameras": ["front"], "line": MIDDLE, "pause": 0},
        {"cameras": ["front"], "line": MIDDLE, "direction": "left"},
        {"cameras": ["yard"], "line": "0.2,0.8,0.9,0.3", "direction": "right"},
        {"cameras": ["front"], "area": RIGHT_HALF, "pause": 0},
        {"cameras": ["yard"], "area": "0.3,0.3,0.6,0.2,0.8,0.7,0.4,0.9", "stays": 20},
        {"objects": ["dog"], "pause": 0},
        {"objects": ["cat"]},
    ]

    def test_random_walks(self) -> None:
        set_up_database(self)
        chance = random.Random(7)
        self.set_rules(*self.rules)
        self.pass_time(10)
        ids: dict[str, str] = {}

        for _ in range(100):
            camera = chance.choice(["front", "yard"])
            obj = self.enter(camera, chance.choice(["person", "person", "dog"]))
            obj.obj_data["position_changes"] = 0
            # it takes a while until it's certain what it is
            self.pass_time(chance.choice([0.4, 0.8, 5]), step=0.2)
            place = chance.random(), chance.random()
            count = chance.randint(2, 12)

            for i in range(count):
                obj.path_data.append((place, self.clock.now))

                # the first two places are noted even if it doesn't move
                if i >= min(2, count - 1):
                    obj.obj_data["position_changes"] = 1

                self.watcher.check(self.states[camera], obj)
                self.pass_time(
                    chance.choice([0.4, 1, 2, 2, 60]) if i else 0.2, step=0.2
                )

                if i:
                    place = tuple(
                        min(1.0, max(0.0, one + chance.uniform(-0.3, 0.3)))
                        for one in place
                    )

            id = store(
                [(time, place) for place, time in obj.path_data],
                camera=camera,
                label=obj.obj_data["label"],
                end=self.clock.now,
                start_time=obj.obj_data["start_time"],
            )
            ids[obj.obj_data["id"]] = id
            # it's only certain a while later that it's gone
            self.present.remove(obj)
            self.pass_time(GONE_AFTER, step=0.2)
            obj.obj_data["end_time"] = self.clock.now
            self.watcher.leave(self.states[camera], obj)
            self.pass_time(chance.choice([0, 10, 60, 900]), step=0.2)

        self.enterContext(patch.object(preview_module, "time", self.clock))
        self.enterContext(patch.object(preview_module, "MOST_SHOWN", 1000))
        total = 0

        for rule in self.config.messages.rules:
            with self.subTest(rule.name):
                expected = preview(self.config, rule, lambda _: set())["messages"]
                told = [one for one in self.told if one.rule is rule]
                self.assertEqual(
                    [(ids[one.object_id], round(one.time, 3)) for one in told],
                    [(one["id"], round(one["time"], 3)) for one in reversed(expected)],
                )
                total += len(told)

        # so there was something to compare
        self.assertGreater(total, 200)


class TestSpeed(PreviewTest):
    def test_the_index_is_used(self) -> None:
        """Without one, all objects of the last months would be read."""
        for sounds in ([], ["siren", "bark"]):
            settings = MessageRuleConfig(name="any", cameras=["front"], sounds=sounds)
            rule = Rule(settings, BERLIN)

            with patch("frigate.messages.history.in_pages", return_value=[]) as pages:
                list(load_sightings(self.config, rule, self.now - DAY, self.now))

            sql, params = pages.call_args.args[0].sql()
            plan = Event._meta.database.execute_sql(f"EXPLAIN QUERY PLAN {sql}", params)
            self.assertNotIn("SCAN", " ".join(row[3] for row in plan))


if __name__ == "__main__":
    unittest.main()
