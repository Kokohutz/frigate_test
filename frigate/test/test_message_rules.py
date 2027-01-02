"""Tests for what people get a message about."""

import unittest
from datetime import UTC, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from frigate.config import MessageRuleConfig
from frigate.messages.places import Line, is_inside, split
from frigate.messages.rules import (
    HOUR,
    MOST_PER_HOUR,
    Quiet,
    Quiets,
    Rule,
    Sighting,
    get_timezone,
)
from frigate.test.message_home import (
    BERLIN,
    MIDDLE,
    NOON,
    RIGHT_HALF,
    across,
    at,
    make_config,
    walk,
)


class RuleTest(unittest.TestCase):
    config = make_config()

    def moments(self, path, camera="front", left=None, sighting=None, **settings):
        """Get when somebody did what a rule is about, in seconds since they came."""
        rule = Rule(MessageRuleConfig(name="Test", **settings), BERLIN)
        start = path[0][0]
        facts = {
            "id": "1",
            "camera": camera,
            "label": "person",
            "name": None,
            "plate": None,
            "start": start,
            "end": path[-1][0] if left is None else start + left,
            "zones": [],
            "unusual": None,
        } | (sighting or {})
        moments = rule.moments_of(
            Sighting(path=path, **facts), self.config.cameras[camera]
        )
        return [round(moment - start, 1) for moment in moments]


class TestWho(RuleTest):
    def test_anything(self):
        """Without any limits, everything counts from the start on, and as it moves."""
        self.assertEqual(self.moments(walk((0.1, 0.1), (0.2, 0.2))), [0, 1])

    def test_only_some_objects(self):
        path = walk((0.1, 0.1))
        self.assertTrue(self.moments(path, objects=["person", "dog"]))
        self.assertFalse(self.moments(path, objects=["car"]))

    def test_only_some_cameras(self):
        path = walk((0.1, 0.1))
        self.assertTrue(self.moments(path, cameras=["front"]))
        self.assertFalse(self.moments(path, cameras=["yard"]))

    def test_only_some_names(self):
        path = walk((0.1, 0.1))
        self.assertFalse(self.moments(path, names=["Sam"]))
        self.assertFalse(self.moments(path, names=["Sam"], sighting={"name": "Kim"}))
        self.assertTrue(
            self.moments(path, names=["Kim", "sam"], sighting={"name": "Sam"})
        )

    def test_only_some_plates(self):
        """However somebody enters one, and whatever looks the same on it."""
        path = walk((0.1, 0.1))

        def is_told(name, plate):
            return bool(self.moments(path, names=[name], sighting={"plate": plate}))

        self.assertTrue(is_told("b-1", "B-1"))
        self.assertTrue(is_told("oyo 9-feu", "0Y09FEU"))
        self.assertFalse(is_told("b-1", "B-12"))
        self.assertFalse(is_told("b-1", None))
        # nothing of it can be on a plate
        self.assertFalse(is_told("Żółć…", None))
        self.assertFalse(is_told("…", "…"))

    def test_only_unusual(self):
        path = walk((0.1, 0.1))
        self.assertFalse(self.moments(path, only_unusual=True))
        self.assertTrue(
            self.moments(
                path,
                only_unusual=True,
                sighting={"unusual": {"reason": "time", "time": NOON + 5}},
            )
        )


class TestSounds(RuleTest):
    def hear(self, label="siren", **settings):
        return self.moments([(NOON, None)], sighting={"label": label}, **settings)

    def test_only_some_sounds(self):
        self.assertEqual(self.hear(sounds=["siren", "bark"]), [0])
        self.assertEqual(self.hear("shatter", sounds=["siren", "bark"]), [])
        self.assertEqual(self.hear(sounds=["siren"], cameras=["yard"]), [])

    def test_only_at_some_time(self):
        self.assertEqual(self.hear(sounds=["siren"], start="11:00", end="13:00"), [0])
        self.assertEqual(self.hear(sounds=["siren"], start="22:00", end="06:00"), [])

    def test_each_has_its_own_pause(self):
        """A dog mustn't be the reason that nobody hears of a smoke alarm."""
        settings = MessageRuleConfig(name="Test", sounds=["bark", "fire_alarm"])
        quiets = Quiets(settings)
        self.assertEqual(quiets.get("bark").ask("front", "1", 1000), 0)
        self.assertEqual(quiets.get("fire_alarm").ask("front", "2", 1010), 0)
        self.assertIsNone(quiets.get("bark").ask("front", "3", 1010))
        self.assertEqual(quiets.get("bark").ask("front", "4", 1300), 1)

        # but it doesn't matter what comes along
        quiets = Quiets(MessageRuleConfig(name="Test", objects=["dog", "cat"]))
        self.assertEqual(quiets.get("dog").ask("front", "1", 1000), 0)
        self.assertIsNone(quiets.get("cat").ask("front", "2", 1010))


class TestWhere(RuleTest):
    def test_across_a_line(self):
        rule = {"cameras": ["front"], "line": MIDDLE}
        self.assertEqual(self.moments(across(), **rule), [5.0])
        self.assertEqual(self.moments(across(), **rule, direction="right"), [])
        self.assertEqual(self.moments(across(), **rule, direction="left"), [5.0])

        # the other way round
        back = across()[::-1]
        back = [(NOON + i, place) for i, (_, place) in enumerate(back)]
        self.assertEqual(self.moments(back, **rule, direction="right"), [5.0])
        self.assertEqual(self.moments(back, **rule, direction="left"), [])

    def test_beside_a_line(self):
        path = across(y=0.8)
        rule = {"cameras": ["front"], "line": "0.5,0,0.5,0.6"}
        self.assertEqual(self.moments(path, **rule), [])

    def test_along_a_line(self):
        """Who only touches it isn't on the other side."""
        places = [(0.499 if i % 2 else 0.501, 0.1 + i / 20) for i in range(15)]
        rule = {"cameras": ["front"], "line": MIDDLE}
        self.assertEqual(self.moments(walk((0.4, 0.05), *places), **rule), [14.5])
        self.assertEqual(
            self.moments(walk((0.4, 0.05), *places, (0.4, 0.9)), **rule), []
        )

    def test_there_and_back(self):
        path = walk((0.4, 0.5), (0.6, 0.5), (0.4, 0.5))
        rule = {"cameras": ["front"], "line": MIDDLE}
        self.assertEqual(self.moments(path, **rule), [0.5, 1.5])

    def test_into_an_area(self):
        rule = {"cameras": ["front"], "area": RIGHT_HALF}
        moments = self.moments(across(), **rule)
        self.assertEqual(moments[0], 5.0)
        # each move in there
        self.assertEqual(moments[-4:], [7, 8, 9, 10])
        self.assertEqual(self.moments(across(y=0.05), **rule), [])

    def test_through_an_area(self):
        """Somebody was in there, even if no place was noted in there."""
        rule = {"cameras": ["front"], "area": "0.45,0.1,0.55,0.1,0.55,0.9,0.45,0.9"}
        self.assertEqual(self.moments(walk((0.3, 0.5), (0.7, 0.5)), **rule), [0.4])

    def test_in_an_area_from_the_start(self):
        rule = {"cameras": ["front"], "area": RIGHT_HALF}
        path = [(NOON + 2, (0.8, 0.5))]
        moments = self.moments(path, sighting={"start": NOON}, left=9, **rule)
        self.assertEqual(moments[0], -2)

    def test_into_a_zone(self):
        rule = {"zones": ["gate"]}
        self.assertEqual(self.moments(across(), **rule), [])
        moments = self.moments(across(), sighting={"zones": ["gate"]}, **rule)
        self.assertEqual(moments[0], 5.0)

        # beside its corners, but it's known to have been in there
        path = walk((0.45, 0.5), (0.4, 0.5))
        moments = self.moments(path, sighting={"zones": ["gate"]}, **rule)
        self.assertEqual(moments[0], 0)

    def test_another_camera_without_that_zone(self):
        moments = self.moments(
            across(), camera="yard", zones=["gate"], sighting={"zones": ["gate"]}
        )
        self.assertEqual(moments, [])


class TestHowLong(RuleTest):
    def test_somewhere_in_the_picture(self):
        path = walk((0.1, 0.1), (0.2, 0.2))
        self.assertEqual(self.moments(path, stays=60, left=59), [])
        self.assertEqual(self.moments(path, stays=60, left=61), [60])

    def test_in_an_area(self):
        rule = {"cameras": ["front"], "area": RIGHT_HALF, "stays": 30}
        self.assertEqual(self.moments(across(), left=34, **rule), [])
        self.assertEqual(self.moments(across(), left=36, **rule), [35])

        # it left after a while
        path = [*across(), (NOON + 40, (0.9, 0.5)), (NOON + 41, (0.1, 0.5))]
        self.assertEqual(self.moments(path, left=60, **rule), [35, 40])
        path = [*across(), (NOON + 30, (0.9, 0.5)), (NOON + 31, (0.1, 0.5))]
        self.assertEqual(self.moments(path, left=60, **rule), [])

    def test_with_a_short_absence(self):
        rule = {"cameras": ["front"], "area": RIGHT_HALF, "stays": 30}

        def come_back(after: float):
            away = [(NOON + 20, (0.6, 0.5)), (NOON + 20.1, (0.4, 0.5))]
            back = [(NOON + 20 + after, (0.4, 0.5)), (NOON + 20.1 + after, (0.6, 0.5))]
            return [*walk((0.6, 0.5)), *away, *back]

        self.assertEqual(self.moments(come_back(2), left=31, **rule), [30])
        self.assertEqual(self.moments(come_back(8), left=31, **rule), [])

    def test_moves_after_that(self):
        """A parked car isn't news when the time begins, but it is when it leaves."""
        path = walk((0.6, 0.5), start=at("2026-12-23 18:00"))
        rule = {"objects": ["car"], "start": "22:00", "end": "06:00"}
        sighting = {"label": "car"}
        self.assertEqual(
            self.moments(path, left=8 * HOUR, sighting=sighting, **rule), []
        )

        leaves = [*path, (at("2026-12-23 23:00"), (0.7, 0.5))]
        self.assertEqual(self.moments(leaves, sighting=sighting, **rule), [5 * HOUR])
        self.assertEqual(
            self.moments(leaves, sighting=sighting, stays=60, **rule), [5 * HOUR]
        )


class TestPresence(RuleTest):
    """To tell that nobody came, it matters who was there without moving, too."""

    def was_there(self, path, start, end, left, **settings):
        rule = Rule(MessageRuleConfig(name="Test", **settings), BERLIN)
        sighting = Sighting(
            id="1",
            camera="front",
            label="person",
            name=None,
            plate=None,
            start=NOON,
            end=NOON + left,
            zones=[],
            unusual=None,
            path=path,
        )
        return rule.was_there(
            sighting, self.config.cameras["front"], NOON + start, NOON + end
        )

    def test_somebody_who_sits_there(self):
        path = walk((0.1, 0.1))
        self.assertTrue(self.was_there(path, 100, 200, left=1000))
        self.assertTrue(self.was_there(path, 900, 1100, left=1000))
        self.assertFalse(self.was_there(path, 1001, 1100, left=1000))
        self.assertFalse(self.was_there(path, -100, 0, left=1000))

    def test_only_who_stays(self):
        path = walk((0.1, 0.1))
        self.assertFalse(self.was_there(path, 0, 60, left=1000, stays=60))
        self.assertTrue(self.was_there(path, 0, 61, left=1000, stays=60))
        self.assertFalse(self.was_there(path, 0, 61, left=59, stays=60))

    def test_only_in_an_area(self):
        path = [*across(), (NOON + 40, (0.9, 0.5)), (NOON + 41, (0.1, 0.5))]
        path += [(NOON + 80, (0.1, 0.5)), (NOON + 81, (0.9, 0.5))]
        rule = {"cameras": ["front"], "area": RIGHT_HALF, "left": 100}
        self.assertFalse(self.was_there(path, 0, 5, **rule))
        self.assertTrue(self.was_there(path, 20, 30, **rule))
        self.assertFalse(self.was_there(path, 50, 80, **rule))
        self.assertTrue(self.was_there(path, 90, 95, **rule))

    def test_across_a_line(self):
        rule = {"cameras": ["front"], "line": MIDDLE, "left": 100}
        self.assertTrue(self.was_there(across(), 0, 6, **rule))
        self.assertFalse(self.was_there(across(), 6, 90, **rule))


class TestWhen(RuleTest):
    def is_on(self, moment: str, timezone: ZoneInfo = BERLIN, **settings) -> bool:
        rule = Rule(MessageRuleConfig(name="Test", **settings), timezone)
        return rule.hours.cover(at(moment, timezone))

    def test_always(self):
        self.assertTrue(self.is_on("2026-12-23 00:00"))
        self.assertTrue(self.is_on("2026-12-23 23:59:59"))

    def test_by_day(self):
        hours = {"start": "08:00", "end": "17:30"}
        self.assertFalse(self.is_on("2026-12-23 07:59:59", **hours))
        self.assertTrue(self.is_on("2026-12-23 08:00", **hours))
        self.assertTrue(self.is_on("2026-12-23 17:29:59", **hours))
        self.assertFalse(self.is_on("2026-12-23 17:30", **hours))

    def test_at_night(self):
        hours = {"start": "22:00", "end": "06:00"}
        self.assertFalse(self.is_on("2026-12-23 21:59", **hours))
        self.assertTrue(self.is_on("2026-12-23 22:00", **hours))
        self.assertTrue(self.is_on("2026-12-24 05:59", **hours))
        self.assertFalse(self.is_on("2026-12-24 06:00", **hours))

    def test_until_midnight(self):
        hours = {"start": "20:00", "end": "00:00"}
        self.assertTrue(self.is_on("2026-12-23 23:59", **hours))
        self.assertFalse(self.is_on("2026-12-24 00:00", **hours))

    def test_on_some_days(self):
        # the 23rd is a Wednesday
        self.assertTrue(self.is_on("2026-12-23 12:00", days=["wednesday"]))
        self.assertFalse(self.is_on("2026-12-24 12:00", days=["wednesday"]))

        night = {"start": "22:00", "end": "06:00", "days": ["wednesday"]}
        self.assertFalse(self.is_on("2026-12-23 02:00", **night))
        self.assertTrue(self.is_on("2026-12-23 23:00", **night))
        # that's still the night from Wednesday to Thursday
        self.assertTrue(self.is_on("2026-12-24 02:00", **night))
        self.assertFalse(self.is_on("2026-12-24 23:00", **night))

    def test_in_the_right_time_zone(self):
        hours = {"start": "22:00", "end": "06:00"}
        rule = Rule(MessageRuleConfig(name="Test", **hours), BERLIN)
        self.assertTrue(rule.hours.cover(at("2026-12-23 21:30", ZoneInfo("UTC"))))
        self.assertFalse(rule.hours.cover(at("2026-07-23 19:30", ZoneInfo("UTC"))))
        self.assertTrue(rule.hours.cover(at("2026-07-23 20:30", ZoneInfo("UTC"))))

    def between(self, since: str, until: str, **settings) -> list[tuple[str, str]]:
        rule = Rule(MessageRuleConfig(name="Test", **settings), BERLIN)
        return [
            tuple(
                datetime.fromtimestamp(moment, BERLIN).strftime("%d. %H:%M")
                for moment in times
            )
            for times in rule.hours.between(at(since), at(until))
        ]

    def test_each_time(self):
        self.assertEqual(
            self.between(
                "2026-12-21 09:00", "2026-12-24 08:00", start="06:00", end="10:00"
            ),
            [
                ("21. 06:00", "21. 10:00"),
                ("22. 06:00", "22. 10:00"),
                ("23. 06:00", "23. 10:00"),
            ],
        )
        self.assertEqual(
            self.between(
                "2026-12-21 09:00",
                "2026-12-24 08:00",
                start="22:00",
                end="06:00",
                days=["monday", "wednesday"],
            ),
            [("21. 22:00", "22. 06:00"), ("23. 22:00", "24. 06:00")],
        )

    def test_each_time_only_once(self):
        """What ended at the start of the time was told about before."""
        times = {"start": "06:00", "end": "10:00"}
        self.assertEqual(
            self.between("2026-12-21 10:00", "2026-12-22 10:00", **times),
            [("22. 06:00", "22. 10:00")],
        )

    def test_when_the_clocks_change(self):
        # in the night to the 29th of March, there's no time from 2 to 3
        rule = Rule(MessageRuleConfig(name="Test", start="01:00", end="04:00"), BERLIN)
        [(begin, end)] = rule.hours.between(
            at("2026-03-28 12:00"), at("2026-03-29 12:00")
        )
        self.assertEqual(end - begin, 2 * HOUR)


class TestQuiet(unittest.TestCase):
    def test_pause_for_each_camera(self):
        quiet = Quiet(300)
        self.assertEqual(quiet.ask("front", "1", 1000), 0)
        self.assertIsNone(quiet.ask("front", "2", 1010))
        self.assertIsNone(quiet.ask("front", "2", 1020))
        self.assertIsNone(quiet.ask("front", "3", 1299))
        self.assertEqual(quiet.ask("yard", "4", 1010), 0)
        # the others were missed
        self.assertEqual(quiet.ask("front", "3", 1300), 1)
        self.assertEqual(quiet.ask("front", "5", 1600), 0)

    def test_without_a_pause(self):
        quiet = Quiet(0)
        self.assertEqual(quiet.ask("front", "1", 1000), 0)
        self.assertEqual(quiet.ask("front", "2", 1000), 0)
        # who was there earlier may be recognized later
        self.assertEqual(quiet.ask("front", "3", 990), 0)

    def test_who_is_recognized_late(self):
        quiet = Quiet(300)
        self.assertEqual(quiet.ask("front", "1", 1000), 0)
        self.assertIsNone(quiet.ask("front", "2", 701))
        self.assertEqual(quiet.ask("front", "3", 700), 1)
        # it's told by now that somebody was there at that time
        self.assertIsNone(quiet.ask("front", "4", 690))
        self.assertIsNone(quiet.ask("front", "5", 1299))
        self.assertEqual(quiet.ask("front", "6", 1300), 2)

    def test_not_too_many(self):
        quiet = Quiet(0)

        for i in range(MOST_PER_HOUR):
            self.assertEqual(quiet.ask("front", str(i), 1000 + i), 0)

        self.assertIsNone(quiet.ask("front", "x", 1000 + HOUR - 1))
        self.assertIsNone(quiet.ask("yard", "y", 1000 + HOUR - 1))
        self.assertEqual(quiet.ask("front", "z", 1000 + HOUR), 1)


class TestPlaces(unittest.TestCase):
    def test_inside(self):
        area = [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]
        self.assertTrue(is_inside((0.5, 0.5), area))
        self.assertFalse(is_inside((0.5, 0.9), area))
        # a corner that goes in
        self.assertFalse(is_inside((0.5, 0.7), [*area[:3], (0.5, 0.5), area[3]]))

    def test_split_a_way(self):
        area = [(0.2, 0.2), (0.4, 0.2), (0.4, 0.8), (0.2, 0.8)]
        other = [(0.6, 0.2), (0.7, 0.2), (0.7, 0.8), (0.6, 0.8)]
        parts = list(split((0, 0.5), (1, 0.5), [area, other]))
        self.assertEqual(
            [(round(share, 3), is_in) for share, is_in in parts],
            [(0, False), (0.2, True), (0.4, False), (0.6, True), (0.7, False)],
        )
        self.assertEqual(list(split((0.3, 0.3), (0.3, 0.3), [area])), [(0, True)])

    def test_line_in_a_wide_picture(self):
        """What's far enough depends on the picture's height."""
        line = Line([(0.5, 0), (0.5, 1)], 16 / 9)
        self.assertIsNone(line.move(1, (0.4, 0.5)))
        self.assertIsNone(line.move(2, (0.51, 0.5)))
        crossed = line.move(3, (0.512, 0.5))
        self.assertIsNotNone(crossed)
        self.assertTrue(crossed[1])


class TestTimezone(unittest.TestCase):
    def get(self, messages: str = "", ui: str | None = None) -> str:
        config = make_config(messages={"timezone": messages})
        # the web app takes more names than Python knows
        config.ui.timezone = ui

        with patch("frigate.messages.rules.get_localzone", return_value=UTC):
            return str(get_timezone(config))

    def test_the_first_one_that_is_known(self):
        self.assertEqual(self.get("Europe/Berlin", "Asia/Tokyo"), "Europe/Berlin")
        self.assertEqual(self.get("", "Asia/Tokyo"), "Asia/Tokyo")
        self.assertEqual(self.get("", "Mars/Olympus"), "UTC")
        self.assertEqual(self.get(), "UTC")

    def test_the_server_has_none(self):
        with patch(
            "frigate.messages.rules.get_localzone", side_effect=ZoneInfoNotFoundError
        ):
            self.assertEqual(get_timezone(make_config()), UTC)


if __name__ == "__main__":
    unittest.main()
