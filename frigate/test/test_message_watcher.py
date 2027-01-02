"""Tests for applying the rules for messages to what the cameras see right now."""

import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.config import MessageRuleConfig
from frigate.messages.findings import Absence, Finding
from frigate.messages.rules import HOUR, MINUTE, Sighting
from frigate.messages.watcher import (
    LATE_NEWS,
    NOTE_INTERVAL,
    PICTURE_WAIT,
    SOUND_PICTURE_WAIT,
    STILL_NEWS,
)
from frigate.test.message_home import (
    MIDDLE,
    NOON,
    WatcherTest,
    across,
    at,
    make_config,
)

LEFT, MIDDLE_RIGHT, RIGHT = (0.1, 0.5), (0.6, 0.5), (0.9, 0.5)


class TestSomebodyComes(WatcherTest):
    def test_there_is_one_message(self) -> None:
        self.set_rules({"objects": ["person"], "cameras": ["front"]})
        person = self.enter()
        self.go(person, LEFT, MIDDLE_RIGHT, RIGHT)
        self.pass_time(HOUR)
        self.go(person, LEFT)
        self.leave(person)

        [finding] = self.told
        assert isinstance(finding, Finding)
        self.assertEqual(finding.rule.name, "Rule 1")
        self.assertEqual(finding.camera, "front")
        self.assertEqual(finding.object_id, person.obj_data["id"])
        self.assertEqual(finding.label, "person")
        self.assertEqual(finding.time, NOON + 1)
        self.assertEqual(finding.more, 0)
        self.assertIsNone(finding.shot)

    def test_nothing_else_counts(self) -> None:
        self.set_rules({"objects": ["person"], "cameras": ["front"]})
        others = [self.enter(label="car"), self.enter(camera="yard")]
        others.append(self.enter(false_positive=True))
        others.append(self.enter())
        others[-1].obj_data["position_changes"] = 0

        for one in others:
            self.go(one, LEFT, RIGHT)
            self.leave(one)

        self.assertEqual(self.told, [])

    def test_replays_do_not_count(self) -> None:
        self.set_rules({})
        person = self.enter()
        person.camera_config = MagicMock()
        person.camera_config.name = "_replay_front"
        self.go(person, LEFT, RIGHT)

        self.assertEqual(self.told, [])

    def test_it_counts_as_soon_as_it_is_certain(self) -> None:
        self.set_rules({})
        self.pass_time(10)
        person = self.enter(false_positive=True)
        self.go(person, LEFT, RIGHT)
        self.assertEqual(self.told, [])

        person.false_positive = False
        self.go(person, LEFT)
        # but that isn't when they came
        self.assertEqual([one.time for one in self.told], [NOON + 10])

    def test_everybody_after_the_pause_counts(self) -> None:
        self.set_rules({"pause": 10})

        for minutes in (0, 5, 5, 5):
            self.pass_time(minutes * MINUTE)
            person = self.enter()
            self.go(person, LEFT, RIGHT)
            self.leave(person)

        self.assertEqual([finding.more for finding in self.told], [0, 1])

    def test_who_stays_during_the_pause_is_told_later(self) -> None:
        self.set_rules({"pause": 10})
        first, second = self.enter(), self.enter()
        self.go(first, LEFT)
        self.go(second, LEFT)
        self.pass_time(11 * MINUTE)
        # nothing's new until they do something again
        self.assertEqual(len(self.told), 1)

        self.go(second, RIGHT)
        self.assertEqual(self.told[-1].object_id, second.obj_data["id"])
        self.assertEqual(self.told[-1].more, 0)

    def test_two_rules(self) -> None:
        self.set_rules({}, {"objects": ["dog"]}, {"zones": ["gate"]})
        person = self.enter()
        self.go(person, LEFT)
        self.go(person, RIGHT, zones=["gate"])

        self.assertEqual(
            [(one.rule.name, one.time, one.zones) for one in self.told],
            [("Rule 1", NOON + 1, ()), ("Rule 3", NOON + 2, ("gate",))],
        )

    def test_who_crosses_a_line(self) -> None:
        line = {"cameras": ["front"], "line": MIDDLE}
        self.set_rules(
            {**line, "direction": "left"},
            {**line, "direction": "right"},
            {**line, "pause": 0},
        )
        person = self.enter()
        self.go(person, LEFT, MIDDLE_RIGHT)

        # they were on the line shortly before
        self.assertEqual(
            [(one.rule.name, round(one.time - NOON, 2)) for one in self.told],
            [("Rule 1", 1.8), ("Rule 3", 1.8)],
        )

        self.go(person, LEFT)
        self.assertEqual(self.told[-1].rule.name, "Rule 2")

    def test_who_stays(self) -> None:
        self.set_rules({"stays": 60}, {"stays": 60, "zones": ["gate"]})
        person = self.enter()
        self.go(person, LEFT)
        self.pass_time(30)
        self.go(person, RIGHT, zones=["gate"])
        self.assertEqual(self.told, [])

        self.pass_time(28)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 1"])
        self.assertEqual(self.told[0].time, NOON + 60)

        self.pass_time(32)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 1", "Rule 2"])
        self.assertEqual(self.told[1].time, NOON + 32 + 60)

    def test_who_does_not_stay(self) -> None:
        self.set_rules({"stays": 60})
        person = self.enter()
        self.go(person, LEFT)
        self.pass_time(50)
        self.leave(person)
        self.pass_time(50)

        self.assertEqual(self.told, [])

    def test_names_may_come_later(self) -> None:
        """Nothing else tells the watcher that a name was found."""
        self.set_rules({"names": ["Alex"]}, {"names": ["B-XY 123"], "cameras": []})
        person, car = self.enter(), self.enter(label="car")
        self.go(person, LEFT)
        self.go(car, LEFT)
        self.pass_time(20)
        person.obj_data["sub_label"] = ("Sam", 0.9)
        self.pass_time(5)
        self.assertEqual(self.told, [])

        person.obj_data["sub_label"] = ("alex", 0.9)
        car.obj_data["recognized_license_plate"] = ("B-XY 123", 0.9)
        self.pass_time(1)
        self.assertEqual(
            [(one.rule.name, one.label, one.name, one.plate) for one in self.told],
            [
                ("Rule 1", "person", "alex", None),
                ("Rule 2", "car", None, "B-XY 123"),
            ],
        )
        # they came when they came
        self.assertEqual([one.time for one in self.told], [NOON + 1, NOON + 2])

    def test_strangers(self) -> None:
        self.set_rules({"strangers": True, "pause": 0})
        person, other, known = (self.enter() for _ in range(3))
        self.go(person, LEFT, MIDDLE_RIGHT)
        self.go(other, LEFT)
        self.go(known, LEFT)
        # nobody knows yet who they are
        self.assertEqual(self.told, [])

        known.obj_data["sub_label"] = ("Alex", 0.9)
        self.watcher.meet_stranger(known.obj_data["id"], True)
        self.watcher.meet_stranger(other.obj_data["id"], True)
        self.watcher.meet_stranger(other.obj_data["id"], False)
        self.watcher.meet_stranger(person.obj_data["id"], True)
        # they don't have to move for that
        self.pass_time(2)
        [finding] = self.told
        self.assertEqual(finding.object_id, person.obj_data["id"])
        self.assertEqual(finding.time, NOON + 1)

        # nothing else about them is news
        self.go(person, RIGHT)
        self.leave(person)
        self.assertEqual(len(self.told), 1)

    def test_it_is_known_before_they_count(self) -> None:
        self.set_rules({"strangers": True})
        person = self.enter(false_positive=True)
        self.watcher.meet_stranger(person.obj_data["id"], True)
        self.go(person, LEFT)
        self.assertEqual(self.told, [])
        person.false_positive = False
        self.go(person, RIGHT)
        self.assertEqual(len(self.told), 1)

    def test_strange_cars(self) -> None:
        self.set_rules({"strangers": True, "pause": 0})
        car, known = self.enter(label="car"), self.enter(label="car")
        self.go(car, LEFT)
        self.go(known, LEFT)
        known.obj_data["sub_label"] = ("Van", 0.9)
        known.obj_data["recognized_license_plate"] = ("XYZ9", 0.9)
        car.obj_data["recognized_license_plate"] = ("ABC123", 0.9)
        self.pass_time(2)
        self.assertEqual([one.plate for one in self.told], ["ABC123"])

    def test_does_not_remember_every_stranger(self) -> None:
        self.set_rules({"strangers": True})

        with patch("frigate.messages.watcher.MAX_STRANGERS", 2):
            for id in "abac":
                self.watcher.meet_stranger(id, True)

        self.assertEqual(list(self.watcher.strangers), ["a", "c"])

    def test_forgets_whom_it_has_told_about(self) -> None:
        self.set_rules({"strangers": True, "pause": 0})

        for _ in range(3):
            person = self.enter()
            self.watcher.meet_stranger(person.obj_data["id"], True)
            self.go(person, LEFT)
            self.leave(person)
            self.pass_time(13 * HOUR, step=600)

        self.assertEqual(len(self.told), 3)
        self.assertEqual(len(self.watcher.rules[0].told), 2)

    def test_only_what_is_unusual(self) -> None:
        self.set_rules({"only_unusual": True})
        person = self.enter()
        self.go(person, LEFT, RIGHT)
        self.assertEqual(self.told, [])

        unusual = {"reason": "stay", "time": self.clock.now + 5}
        self.pass_time(10)
        person.unusual = unusual
        self.pass_time(1)
        [finding] = self.told
        self.assertEqual(finding.unusual, unusual)
        self.assertEqual(finding.time, unusual["time"])

    def test_only_at_some_time(self) -> None:
        self.set_rules({"start": "12:10", "end": "12:20"})
        early, late = self.enter(), self.enter()
        self.go(early, LEFT)
        self.go(late, LEFT)
        self.pass_time(15 * MINUTE)
        # a car that's parked there isn't news
        self.assertEqual(self.told, [])

        self.go(early, RIGHT)
        self.assertEqual(len(self.told), 1)

        self.pass_time(10 * MINUTE)
        self.go(late, RIGHT)
        self.assertEqual(len(self.told), 1)

    def test_when_somebody_came(self) -> None:
        """It takes a moment until it's certain that it's somebody."""
        self.set_rules({}, {"stays": 60, "pause": 0})
        self.pass_time(100)
        person = self.enter(false_positive=True)
        self.pass_time(4)
        self.go(person, LEFT)
        person.false_positive = False
        self.go(person, MIDDLE_RIGHT, RIGHT)
        self.pass_time(100)

        self.assertEqual([one.time for one in self.told], [NOON + 100, NOON + 160])

    def test_what_was_there_before(self) -> None:
        """A parked car isn't news until it leaves, even if it's only noticed since
        Frigate was started."""
        self.set_rules({}, {"stays": 60}, {"stays": 6000}, {"cameras": ["yard"]})
        self.pass_time(100)
        car = self.enter(label="car")
        car.obj_data["position_changes"] = 0
        self.go(car, LEFT, LEFT)
        self.pass_time(HOUR)
        self.assertEqual(self.told, [])

        car.obj_data["position_changes"] = 1
        self.go(car, RIGHT)
        self.assertEqual(
            [(one.rule.name, one.time) for one in self.told],
            [("Rule 1", self.clock.now), ("Rule 2", self.clock.now)],
        )

        # it's still there for as long as it is
        self.pass_time(HOUR)
        self.assertEqual(self.told[-1].rule.name, "Rule 3")
        self.assertEqual(self.told[-1].time, NOON + 100 + 6000)


class TestSettings(WatcherTest):
    def test_there_are_no_messages_without_rules(self) -> None:
        self.set_rules()
        self.go(self.enter(), LEFT, RIGHT)
        self.assertEqual(self.told, [])
        # and nothing to remember
        self.assertEqual(self.watcher.objects["front"], {})

    def test_rules_can_be_switched_off(self) -> None:
        self.set_rules({"enabled": False})
        self.go(self.enter(), LEFT, RIGHT)
        self.assertEqual(self.told, [])

    def test_a_new_rule_only_tells_what_is_new(self) -> None:
        self.set_rules({"objects": ["dog"]})
        person = self.enter()
        self.go(person, LEFT, RIGHT)

        self.set_rules({"objects": ["dog"]}, {})
        self.pass_time(10)
        self.assertEqual(self.told, [])

        self.go(person, LEFT)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 2"])

    def test_the_other_rules_go_on(self) -> None:
        """Nobody is told twice about the same person since a setting has changed."""
        self.set_rules({"pause": 0}, {"stays": 60})
        person = self.enter()
        self.go(person, LEFT)
        self.pass_time(30)
        self.set_rules({"pause": 0}, {"stays": 60}, {"objects": ["dog"]})
        self.pass_time(20)
        self.go(person, RIGHT)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 1"])

        self.pass_time(10)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 1", "Rule 2"])
        self.assertEqual(self.told[1].time, NOON + 60)

    def test_a_changed_rule_starts_anew(self) -> None:
        self.set_rules({"pause": 0})
        person = self.enter()
        self.go(person, LEFT)
        self.set_rules({"pause": 1})
        self.go(person, RIGHT)

        self.assertEqual([one.time for one in self.told], [NOON + 1, NOON + 2])

    def test_a_camera_that_is_gone_is_forgotten(self) -> None:
        self.set_rules({"objects": ["dog"]})
        self.go(self.enter(), LEFT)
        self.assertIn("front", self.watcher.objects)

        config = make_config(messages={"rules": [{"name": "Any"}]})
        del config.cameras["front"]
        self.config = config
        self.pass_time(10)
        self.assertNotIn("front", self.watcher.objects)

    def test_nothing_is_told_while_there_is_a_break(self) -> None:
        self.set_rules({"pause": 0})
        self.teller.is_paused.return_value = True
        first, second = self.enter(), self.enter()
        self.go(first, LEFT)
        self.go(second, LEFT)
        self.leave(first)
        self.assertEqual(self.told, [])

        self.teller.is_paused.return_value = False
        self.pass_time(10)
        self.assertEqual(self.told, [])

        # who's still there counts as soon as they do something, but nobody else does
        self.go(second, RIGHT)
        [finding] = self.told
        self.assertEqual((finding.time, finding.more), (self.clock.now, 0))

    def test_nobody_is_followed_after_they_have_left(self) -> None:
        self.set_rules({})
        person = self.enter()
        self.go(person, LEFT)
        self.assertEqual(len(self.watcher.objects["front"]), 1)

        self.leave(person)
        self.assertEqual(len(self.watcher.objects["front"]), 0)

    def test_errors_only_concern_the_messages(self) -> None:
        self.set_rules({})
        person = self.enter(path_data=None)
        person.obj_data["position_changes"] = "?"

        with self.assertLogs("frigate.messages.watcher", "ERROR") as logs:
            for _ in range(5):
                self.watcher.check(self.states["front"], person)

        # not once for each picture
        self.assertEqual(len(logs.records), 1)

        self.watcher.objects["front"][person.obj_data["id"]] = MagicMock()
        self.watcher.leave(self.states["front"], person)
        self.assertEqual(self.watcher.objects["front"], {})


class TestPictures(WatcherTest):
    def setUp(self) -> None:
        super().setUp()
        self.set_rules({"picture": True})
        self.person = self.enter()

    def show_best(self, ago: float = 0) -> np.ndarray:
        """There's a new best picture of the person."""
        time = self.clock.now - ago
        frame = np.full(6, 100)
        self.person.frame_cache[time] = {"frame": frame}
        self.person.thumbnail_data = {"frame_time": time, "box": (5, 6, 7, 8)}
        return frame

    def test_it_waits_for_a_better_one(self) -> None:
        self.go(self.person, LEFT)
        self.pass_time(PICTURE_WAIT / 2)
        self.assertEqual(self.told, [])
        frame = self.show_best()

        self.pass_time(PICTURE_WAIT / 2)
        [finding] = self.told
        self.assertIs(finding.shot.frame, frame)
        self.assertEqual(finding.shot.box, (5, 6, 7, 8))
        # they came earlier
        self.assertEqual(finding.time, NOON + 1)

    def test_an_old_one_shows_something_else(self) -> None:
        self.person.obj_data["position_changes"] = 0
        self.go(self.person, LEFT)
        self.pass_time(60)
        self.show_best(ago=30)
        self.person.obj_data["position_changes"] = 1
        self.go(self.person, RIGHT)
        newest = self.states["front"].newest_frame = np.full(6, 50)
        # somebody has told where they went after that
        self.person.obj_data["box"] = (3, 2, 5, 4)
        self.pass_time(PICTURE_WAIT)

        [finding] = self.told
        self.assertIs(finding.shot.frame, newest)
        self.assertEqual(finding.shot.box, (1, 2, 3, 4))

    def test_who_leaves_at_once_is_still_in_the_picture(self) -> None:
        self.go(self.person, LEFT)
        first = self.states["front"].newest_frame
        self.states["front"].newest_frame = np.full(6, 50)
        self.leave(self.person)

        # without waiting any longer
        [finding] = self.told
        self.assertIs(finding.shot.frame, first)

    def test_there_may_be_none(self) -> None:
        for what, nothing in (("newest_frame", None), ("newest_places", {})):
            with self.subTest(what=what):
                self.setUp()
                setattr(self.states["front"], what, nothing)
                self.go(self.person, LEFT)
                self.pass_time(PICTURE_WAIT)

                [finding] = self.told
                self.assertIsNone(finding.shot)

    def test_nothing_is_lost_when_frigate_stops(self) -> None:
        self.go(self.person, LEFT)
        self.assertEqual(self.told, [])

        self.watcher.finish()
        self.assertEqual(len(self.told), 1)

        self.watcher.finish()
        self.assertEqual(len(self.told), 1)


class TestRecognizedLater(WatcherTest):
    """Somebody only gets a name after they have left."""

    def setUp(self) -> None:
        super().setUp()
        self.sightings: dict[str, Sighting] = {}
        history = "frigate.messages.watcher"
        self.enterContext(
            patch(f"{history}.load_sighting", lambda _, id: self.sightings.get(id))
        )
        self.enterContext(patch(f"{history}.load_picture", lambda id: id.encode()))

    def recognize(
        self,
        id: str,
        name: str | None,
        ago: float,
        camera: str = "front",
        plate: str | None = None,
        looks: dict[str, str] | None = None,
    ) -> None:
        start = self.clock.now - ago
        self.sightings[id] = Sighting(
            id=id,
            camera=camera,
            label="car" if plate or looks else "person",
            name=name,
            plate=plate,
            start=start,
            end=start + 10,
            zones=["path", "gate"],
            unusual=None,
            path=across(start=start),
            looks=looks or {},
        )
        self.watcher.recognize(id)

    def test_it_is_still_news(self) -> None:
        self.set_rules(
            {"names": ["Alex"], "picture": True},
            {"names": ["Alex"]},
            {"names": ["Sam"]},
            {"objects": ["person"]},
        )
        self.pass_time(HOUR, step=60)
        self.recognize("a", "alex", 0.5 * HOUR)

        first, second = self.told
        assert isinstance(first, Finding) and isinstance(second, Finding)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 1", "Rule 2"])
        self.assertEqual(
            (first.camera, first.object_id, first.label, first.name, first.zones),
            ("front", "a", "person", "alex", ("path", "gate")),
        )
        # when they came, and not when somebody found out who it was
        self.assertAlmostEqual(first.time, NOON + 0.5 * HOUR, delta=1)
        self.assertEqual((first.picture, second.picture), (b"a", None))
        self.assertIsNone(first.shot)

    def test_only_where_they_were_last_is_news(self) -> None:
        self.set_rules({"names": ["Alex", "Sam"], "pause": 5})
        self.pass_time(HOUR, step=60)
        # those who came last are looked at first
        self.recognize("a3", "Alex", 10 * MINUTE)
        self.recognize("a2", "Alex", 20 * MINUTE)
        self.recognize("a1", "Alex", 30 * MINUTE)
        self.recognize("yard", "Alex", 30 * MINUTE, "yard")
        self.recognize("sam", "Sam", 40 * MINUTE)
        # so close to somebody else, it doesn't tell about them live either
        self.recognize("close", "Sam", 9 * MINUTE)
        self.recognize("later", "Alex", MINUTE)
        self.assertEqual(
            [one.object_id for one in self.told], ["a3", "yard", "sam", "later"]
        )
        self.assertEqual([one.more for one in self.told], [0, 0, 0, 1])

    def test_each_plate_is_news(self) -> None:
        """Two cars without a name aren't the same one."""
        self.set_rules({"names": ["ABC 123", "XYZ-9"], "pause": 0})
        self.pass_time(HOUR, step=60)
        self.recognize("new", None, 10 * MINUTE, plate="XYZ9")
        self.recognize("other", None, 20 * MINUTE, plate="A8C123")
        self.recognize("before", None, 30 * MINUTE, plate="XYZ9")
        self.recognize("neither", None, MINUTE, plate="KLM5")
        self.assertEqual([one.object_id for one in self.told], ["new", "other"])

    def test_it_was_told_already(self) -> None:
        self.set_rules({"names": ["Alex"], "pause": 0})
        person = self.enter()
        person.obj_data["sub_label"] = ("Alex", 0.9)
        self.go(person, LEFT)
        self.assertEqual(len(self.told), 1)
        self.leave(person)
        self.pass_time(10 * MINUTE, step=10)
        # the name was only taken away and given again
        self.recognize(person.obj_data["id"], "Alex", 10 * MINUTE - 5)
        self.recognize("before", "Alex", 11 * MINUTE)
        self.assertEqual(len(self.told), 1)
        self.recognize("again", "Alex", 5 * MINUTE)
        self.assertEqual(len(self.told), 2)

    def test_it_is_no_news_any_more(self) -> None:
        self.set_rules({"names": ["Alex"]})
        # that was before there was a rule
        self.recognize("before", "Alex", HOUR)
        self.pass_time(LATE_NEWS + HOUR, step=300)
        self.recognize("old", "Alex", LATE_NEWS + MINUTE)
        self.recognize("gone", "Alex", HOUR)
        self.assertEqual([one.object_id for one in self.told], ["gone"])
        self.watcher.recognize("deleted")
        self.assertEqual(len(self.told), 1)

    def test_nobody_wants_to_know_it_now(self) -> None:
        self.set_rules({"names": ["Alex"]})
        self.pass_time(HOUR, step=60)
        self.teller.is_paused.return_value = True
        self.recognize("a", "Alex", MINUTE)
        self.assertEqual(self.told, [])

    def test_strangers(self) -> None:
        self.set_rules({"strangers": True, "picture": True}, {"objects": ["person"]})
        self.pass_time(HOUR, step=60)
        # who sent this may have been too late to know who it is
        self.recognize("somebody", None, 50 * MINUTE)
        self.recognize("alex", "Alex", 40 * MINUTE)
        self.assertEqual(self.told, [])

        self.recognize("first", None, 30 * MINUTE)
        self.watcher.meet_stranger("first", True)
        # another one who came before is news as well
        self.recognize("second", None, 40 * MINUTE)
        self.watcher.meet_stranger("second", True)
        self.recognize("car", None, 20 * MINUTE, plate="ABC123")
        self.recognize("known car", "Van", 10 * MINUTE, plate="XYZ9")
        self.assertEqual(
            [(one.object_id, one.picture) for one in self.told],
            [("first", b"first"), ("second", b"second"), ("car", b"car")],
        )
        self.assertTrue(all(one.rule.name == "Rule 1" for one in self.told))

        # it's found out once more, or it has turned out that somebody knows them
        self.watcher.meet_stranger("first", True)
        self.recognize("second", "Sam", 40 * MINUTE)
        self.assertEqual(len(self.told), 3)

    def test_looks(self) -> None:
        """They are only known after it has left."""
        self.set_rules({"looks": ["red", "pickup"]}, {"objects": ["car"]})
        car = self.enter(label="car")
        self.go(car, LEFT)
        self.leave(car)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 2"])
        self.pass_time(HOUR, step=60)

        for id, kind in (("van", "van"), ("car", "pickup"), ("car", "pickup")):
            looks = {"vehicle_color": "red", "vehicle_type": kind}
            self.recognize(id, None, 10 * MINUTE, looks=looks)

        # once, and nothing new for who wants to know of every car
        self.assertEqual(
            [(one.rule.name, one.object_id, one.looks) for one in self.told[1:]],
            [("Rule 1", "car", looks)],
        )

    def test_somebody_did_come(self) -> None:
        rule = {"nobody": True, "names": ["Alex"], "start": "13:00", "end": "14:00"}
        self.set_rules(rule)
        self.pass_time(1.75 * HOUR, step=60)
        self.recognize("a", "Alex", 0.5 * HOUR)
        self.pass_time(HOUR, step=60)
        self.assertEqual(self.told, [])

    def find(self, label: str, ago: float) -> None:
        start = self.clock.now - ago
        id = f"{label} {ago}"
        self.sightings[id] = Sighting(
            id=id,
            camera="front",
            label=label,
            name=None,
            plate=None,
            start=start,
            end=start + 15,
            zones=["gate"],
            unusual=None,
            path=[(start, (0.7, 0.8))],
        )
        self.watcher.find(id)

    def test_packages(self) -> None:
        self.set_rules(
            {"objects": ["package_left"]},
            {"objects": ["package_taken", "person"]},
            # that's about those who come by
            {},
            {"objects": ["person"]},
            {"names": ["Alex"]},
        )
        self.pass_time(HOUR, step=60)
        self.find("package_left", 10 * MINUTE)
        (left,) = self.told
        self.assertEqual((left.label, left.camera), ("package_left", "front"))
        self.assertEqual(left.time, self.clock.now - 10 * MINUTE)
        self.find("package_taken", 5 * MINUTE)
        self.assertEqual(
            [one.label for one in self.told], ["package_left", "package_taken"]
        )

    def test_a_package_that_is_gone_soon(self) -> None:
        self.set_rules({"objects": ["package_left", "package_taken"], "pause": 30})
        self.pass_time(HOUR, step=60)
        self.find("package_left", 10 * MINUTE)
        self.find("package_taken", 7 * MINUTE)
        self.assertEqual(
            [one.label for one in self.told], ["package_left", "package_taken"]
        )
        # the pause is about the same kind of news
        self.find("package_left", 5 * MINUTE)
        self.assertEqual(len(self.told), 2)

    def test_packages_of_long_ago(self) -> None:
        self.set_rules({"objects": ["package_left"]})
        self.pass_time(4 * HOUR, step=60)
        self.find("package_left", 3.5 * HOUR)
        self.assertEqual(self.told, [])


class TestSounds(WatcherTest):
    def setUp(self) -> None:
        super().setUp()
        self.load = MagicMock(side_effect=lambda camera, id: f"{camera} {id}".encode())
        self.enterContext(patch("frigate.messages.watcher.load_snapshot", self.load))

    def hear(
        self, label: str, id: str = "1", ago: float = 20, camera: str = "front"
    ) -> None:
        self.watcher.hear(camera, label, id, self.clock.now - ago)

    def test_there_is_one_message(self) -> None:
        self.set_rules(
            {"sounds": ["siren", "bark"], "picture": True},
            {"sounds": ["bark"]},
            {"sounds": ["siren"]},
            {"sounds": ["siren"], "cameras": ["yard"]},
            {"sounds": ["siren"], "start": "22:00", "end": "06:00"},
            # that's about something to see
            {},
        )
        self.pass_time(MINUTE)
        self.hear("siren")
        # it takes a moment until there's a picture
        self.pass_time(SOUND_PICTURE_WAIT - 1)
        self.assertEqual(self.told, [])
        self.load.assert_not_called()

        self.pass_time(1)
        first, second = self.told
        assert isinstance(first, Finding) and isinstance(second, Finding)
        self.assertEqual([one.rule.name for one in self.told], ["Rule 1", "Rule 3"])
        self.assertEqual(
            (first.camera, first.object_id, first.label, first.time, first.more),
            ("front", "1", "siren", NOON + MINUTE - 20, 0),
        )
        self.assertEqual((first.picture, second.picture), (b"front 1", None))
        self.pass_time(HOUR, step=60)
        self.assertEqual(len(self.told), 2)

    def test_each_has_its_own_pause(self) -> None:
        self.set_rules({"sounds": ["fire_alarm", "bark"], "pause": 5})
        self.pass_time(MINUTE)
        self.hear("bark", "1", 20)
        self.hear("fire_alarm", "2", 10)
        self.hear("bark", "3", 5)
        self.pass_time(10 * MINUTE, step=10)
        self.hear("bark", "4")
        self.pass_time(10)
        self.assertEqual(
            [(one.object_id, one.more) for one in self.told],
            [("1", 0), ("2", 0), ("4", 1)],
        )

    def test_it_is_no_news_any_more(self) -> None:
        self.set_rules({"sounds": ["siren"]})
        # that was before there was a rule
        self.hear("siren", "before", MINUTE)
        self.pass_time(LATE_NEWS + HOUR, step=300)
        self.hear("siren", "old", LATE_NEWS + MINUTE)
        self.hear("siren", "late", LATE_NEWS - MINUTE)
        self.pass_time(10)
        self.assertEqual([one.object_id for one in self.told], ["late"])

    def test_nobody_wants_to_know_it_now(self) -> None:
        self.set_rules({"sounds": ["siren"]})
        self.pass_time(MINUTE)
        self.teller.is_paused.return_value = True
        self.hear("siren")
        self.hear("siren", camera="removed")
        self.pass_time(10)
        self.assertEqual(self.told, [])

    def test_nothing_is_lost_when_frigate_stops(self) -> None:
        self.set_rules({"sounds": ["siren"], "picture": True})
        self.pass_time(MINUTE)
        self.load.side_effect = None
        self.load.return_value = None
        self.hear("siren")
        self.watcher.finish()
        [finding] = self.told
        self.assertEqual((finding.object_id, finding.picture), ("1", None))


class TestNobodyComes(WatcherTest):
    """Rules that tell if nobody has come."""

    rule = {
        "nobody": True,
        "objects": ["person"],
        "cameras": ["front"],
        "start": "13:00",
        "end": "14:00",
    }

    def setUp(self) -> None:
        super().setUp()
        self.was_there = self.enterContext(
            patch("frigate.messages.watcher.was_anybody_there", return_value=False)
        )
        self.find_nameless = self.enterContext(
            patch("frigate.messages.watcher.find_nameless", return_value=())
        )

    def restart_at(self, time: str, watched_until: str | None = None) -> None:
        until = at(f"2026-12-23 {watched_until}") if watched_until else None
        self.start_at(at(f"2026-12-23 {time}"), until)

    def get_questions(self) -> list[tuple[float, float]]:
        """Get for which times the database was asked, as minutes after 13:00."""
        start = at("2026-12-23 13:00")
        return [
            (round((call.args[2] - start) / 60), round((call.args[3] - start) / 60))
            for call in self.was_there.call_args_list
        ]

    def test_nobody_was_there(self) -> None:
        self.set_rules(self.rule)
        self.go(self.enter(label="dog"), LEFT, RIGHT)
        self.go(self.enter(camera="yard"), LEFT, RIGHT)
        person = self.enter()
        self.go(person, LEFT)
        self.leave(person)
        self.pass_time(2 * HOUR - 10, step=5)
        self.assertEqual(self.told, [])

        self.pass_time(10)
        [absence] = self.told
        assert isinstance(absence, Absence)
        self.assertEqual(absence.start, at("2026-12-23 13:00"))
        self.assertEqual(absence.end, at("2026-12-23 14:00"))
        self.assertEqual(absence.gap, 0)
        # everything's known without the database
        self.was_there.assert_not_called()

        # and only once a day
        self.pass_time(22 * HOUR, step=30)
        self.assertEqual(len(self.told), 1)
        self.pass_time(3 * HOUR, step=30)
        self.assertEqual(len(self.told), 2)

    def test_somebody_else_may_have_been_them(self) -> None:
        self.find_nameless.return_value = (at("2026-12-23 13:20"),)
        self.set_rules({**self.rule, "names": ["Alex"]})
        self.pass_time(2 * HOUR, step=5)
        [absence] = self.told
        assert isinstance(absence, Absence)
        self.assertEqual(absence.nameless, (at("2026-12-23 13:20"),))
        [call] = self.find_nameless.call_args_list
        self.assertEqual(
            call.args[2:], (at("2026-12-23 13:00"), at("2026-12-23 14:00"))
        )

    def test_somebody_was_there(self) -> None:
        self.set_rules(self.rule)
        self.pass_time(1.5 * HOUR, step=5)
        person = self.enter()
        self.go(person, LEFT)
        self.leave(person)
        self.pass_time(HOUR, step=5)

        self.assertEqual(self.told, [])

    def test_somebody_was_just_sitting_there(self) -> None:
        self.set_rules(self.rule)
        self.go(self.enter(), LEFT)
        self.pass_time(3 * HOUR, step=5)

        self.assertEqual(self.told, [])

    def test_only_who_stays_counts(self) -> None:
        self.set_rules({**self.rule, "stays": 60})
        self.pass_time(1.5 * HOUR, step=5)
        person = self.enter()
        self.go(person, LEFT)
        self.pass_time(30)
        self.leave(person)
        self.pass_time(HOUR, step=5)

        self.assertEqual(len(self.told), 1)

    def test_only_who_is_known_counts(self) -> None:
        self.set_rules({**self.rule, "names": ["Alex"]})
        self.pass_time(1.5 * HOUR, step=5)
        person = self.enter()
        self.go(person, LEFT)
        self.pass_time(HOUR, step=5)
        self.assertEqual(len(self.told), 1)

    def test_somebody_was_recognized_later(self) -> None:
        self.set_rules({**self.rule, "names": ["Alex"]})
        self.pass_time(1.5 * HOUR, step=5)
        person = self.enter()
        self.go(person, LEFT)
        self.pass_time(5)
        person.obj_data["sub_label"] = ("Alex", 0.9)
        self.pass_time(5)
        self.leave(person)
        self.pass_time(HOUR, step=5)

        self.assertEqual(self.told, [])

    def test_a_rule_that_came_later(self) -> None:
        self.pass_time(1.5 * HOUR, step=30)
        self.set_rules(self.rule)
        self.pass_time(HOUR, step=5)

        # who came before that is only in the database
        self.assertEqual(self.get_questions(), [(0, 30)])
        self.assertEqual(len(self.told), 1)
        self.assertEqual(self.told[0].gap, 0)

        self.was_there.return_value = True
        self.set_rules({**self.rule, "end": "14:45"})
        self.pass_time(HOUR, step=5)
        self.assertEqual(len(self.told), 1)

    def test_the_time_ended_while_frigate_was_off(self) -> None:
        self.restart_at("15:00", watched_until="13:30")
        self.set_rules(self.rule)

        [absence] = self.told
        self.assertEqual(absence.gap, 30 * MINUTE)
        # Whoever was there then only got an end at the start, so that doesn't count
        self.assertEqual(self.get_questions(), [(0, 35)])

        self.was_there.return_value = True
        self.restart_at("15:00", watched_until="13:30")
        self.set_rules(self.rule)
        self.assertEqual(self.told, [])

    def test_frigate_was_off_for_a_part_of_the_time(self) -> None:
        self.restart_at("13:40", watched_until="13:20")
        self.set_rules(self.rule)
        self.pass_time(5)
        # somebody has changed it since
        self.pass_time(10 * MINUTE, step=5)
        self.set_rules({**self.rule, "stays": 10})
        self.pass_time(HOUR, step=5)

        [absence] = self.told
        self.assertEqual(absence.gap, 20 * MINUTE)
        self.assertEqual(self.get_questions(), [(0, 25), (41, 50)])

    def test_the_time_ended_long_ago(self) -> None:
        self.start_at(at("2026-12-23 14:00") + STILL_NEWS + 60, at("2026-12-23 12:00"))
        self.set_rules(self.rule)
        self.assertEqual(self.told, [])

    def test_it_was_told_before_the_restart(self) -> None:
        self.restart_at("15:00", watched_until="14:01")
        self.set_rules(self.rule)
        self.assertEqual(self.told, [])

    def test_a_camera_had_no_picture(self) -> None:
        self.set_rules(self.rule)
        self.pass_time(1.25 * HOUR, step=5)
        front = self.states.pop("front")
        self.pass_time(15 * MINUTE, step=5)
        self.states["front"] = front
        self.pass_time(HOUR, step=5)

        [absence] = self.told
        self.assertAlmostEqual(absence.gap, 15 * MINUTE, delta=20)

    def test_a_camera_was_not_watched(self) -> None:
        """Without detection, nobody can tell that nobody has come."""
        self.set_rules(self.rule)
        self.pass_time(1.75 * HOUR, step=5)
        self.config.cameras["front"].detect.enabled = False
        self.pass_time(HOUR, step=5)

        [absence] = self.told
        self.assertAlmostEqual(absence.gap, 15 * MINUTE, delta=20)

    def test_only_cameras_that_are_used_can_fail(self) -> None:
        self.set_rules({**self.rule, "cameras": []})
        del self.states["yard"]
        self.pass_time(2.5 * HOUR, step=5)

        [absence] = self.told
        self.assertEqual(absence.gap, 0)

    def test_there_is_a_break(self) -> None:
        self.set_rules(self.rule)
        self.pass_time(1.5 * HOUR, step=5)
        self.teller.is_paused.return_value = True
        self.pass_time(HOUR, step=5)
        self.teller.is_paused.return_value = False
        self.pass_time(HOUR, step=5)

        self.assertEqual(self.told, [])

    def test_it_remembers_until_when_it_watched(self) -> None:
        """But only if a rule needs that, since it writes to the disk."""
        self.set_rules({})
        self.pass_time(HOUR, step=5)
        self.teller.set_watched.assert_not_called()

        self.set_rules({**self.rule, "start": "20:00", "end": "21:00"})
        self.teller.set_watched.reset_mock()
        self.pass_time(HOUR, step=5)
        self.assertAlmostEqual(
            self.teller.set_watched.call_count, HOUR / NOTE_INTERVAL, delta=1
        )

    def test_what_a_rule_is(self) -> None:
        self.set_rules(self.rule)
        self.pass_time(2.5 * HOUR, step=5)
        self.assertIsInstance(self.told[0].rule, MessageRuleConfig)


if __name__ == "__main__":
    unittest.main()
