"""Tests for learning what usually happens in front of a camera."""

import json
import random
import unittest

from frigate.habits.habits import (
    DAYS,
    MAX_A_DAY,
    MIN_DAYS,
    Accepted,
    Finding,
    Habits,
    Reason,
)

HOUR = 3600.0
DAY = 24 * HOUR
# a day at midnight
START = 20000 * DAY

# the pavement runs from left to right, and a path leads from there to the door
PAVEMENT = [(0.0, 0.4), (1.0, 0.4)]
TO_THE_DOOR = [(0.0, 0.4), (0.5, 0.45), (0.5, 0.95)]
OVER_THE_LAWN = [(1.0, 0.45), (0.9, 0.95)]


def walk(
    start: float, places: list[tuple[float, float]], duration: float = 10.0
) -> list[tuple[tuple[float, float], float]]:
    """Go from place to place in the same time each."""
    step = duration / (len(places) - 1)
    return [(place, start + i * step) for i, place in enumerate(places)]


class Street(unittest.TestCase):
    """A camera with the same visitors every day."""

    def setUp(self) -> None:
        self.habits = Habits()

    def watch(self, day: int, kinds: tuple[str, ...] = ("person", "dog")) -> None:
        for hour in range(24):
            self.habits.watch("front", kinds, START + day * DAY + hour * HOUR)

    def pass_by(
        self,
        day: int,
        hour: float,
        places: list[tuple[float, float]],
        duration: float = 10.0,
        kind: str = "person",
    ) -> None:
        start = START + day * DAY + hour * HOUR
        path = walk(start, places, duration)
        self.habits.learn("front", kind, start, start + duration, path)

    def live(self, days: int, first: int = 0) -> None:
        """Three go to the door every afternoon, and somebody passes by at night."""
        for day in range(first, first + days):
            self.watch(day)
            self.pass_by(day, 2.5, PAVEMENT)

            for hour in (13.0, 14.0, 15.0):
                self.pass_by(day, hour, TO_THE_DOOR, 20.0)

    def judge(
        self,
        day: int,
        hour: float,
        places: list[tuple[float, float]],
        duration: float = 10.0,
        kind: str = "person",
        is_fixed: bool = True,
    ) -> Finding | None:
        start = START + day * DAY + hour * HOUR
        path = walk(start, places, min(duration, 20.0))
        return self.habits.judge("front", kind, start, start + duration, path, is_fixed)

    def assert_unusual(self, finding: Finding | None, reason: Reason) -> None:
        self.assertIsNotNone(finding)
        assert finding is not None
        self.assertEqual(finding.reason, reason)


class TestWhatIsUnusual(Street):
    def test_what_happens_every_day_is_not(self) -> None:
        self.live(DAYS)

        for hour, places in (
            (14.5, TO_THE_DOOR),
            (2.4, PAVEMENT),
            # an hour earlier or later is about the same time
            (16.2, TO_THE_DOOR),
            (1.5, PAVEMENT),
            # and the other direction the same way
            (14.0, TO_THE_DOOR[::-1]),
        ):
            with self.subTest(hour=hour):
                self.assertIsNone(self.judge(DAYS, hour, places))

    def test_somebody_at_an_hour_without_anyone(self) -> None:
        self.live(DAYS)

        finding = self.judge(DAYS, 20.0, PAVEMENT)

        self.assert_unusual(finding, Reason.time)
        assert finding is not None
        self.assertEqual(finding.days, DAYS)
        self.assertEqual(finding.time, START + DAYS * DAY + 20 * HOUR + 10)

    def test_somebody_at_the_door_when_others_only_pass_by(self) -> None:
        self.live(DAYS)

        self.assert_unusual(self.judge(DAYS, 2.5, TO_THE_DOOR), Reason.time)

    def test_the_first_one_of_its_kind(self) -> None:
        self.live(DAYS)

        self.assert_unusual(self.judge(DAYS, 14, PAVEMENT, kind="dog"), Reason.kind)

    def test_where_others_do_not_go(self) -> None:
        self.live(DAYS)

        self.assert_unusual(self.judge(DAYS, 14, OVER_THE_LAWN), Reason.place)

    def test_somebody_who_does_not_leave(self) -> None:
        self.live(DAYS)

        self.assertIsNone(self.judge(DAYS, 14, TO_THE_DOOR, duration=50))
        finding = self.judge(DAYS, 14, TO_THE_DOOR, duration=600)

        self.assert_unusual(finding, Reason.stay)
        assert finding is not None and finding.usual is not None
        self.assertGreaterEqual(finding.usual, 20)
        self.assertLess(finding.usual, 40)

    def test_a_short_stay_never_is(self) -> None:
        for day in range(DAYS):
            self.watch(day)
            self.pass_by(day, 14, PAVEMENT, 4.0)

        self.assertIsNone(self.judge(DAYS, 14, PAVEMENT, duration=50))

    def test_once_is_still_unusual_but_not_twice(self) -> None:
        for reason, hour, places, kind in (
            (Reason.kind, 14, PAVEMENT, "dog"),
            (Reason.time, 20, PAVEMENT, "person"),
            (Reason.time, 2.5, TO_THE_DOOR, "person"),
            (Reason.place, 14, OVER_THE_LAWN, "person"),
        ):
            with self.subTest(reason=reason, hour=hour):
                self.setUp()
                self.live(DAYS)

                for days in (0, 1, 2):
                    day = DAYS + days
                    self.watch(day)
                    finding = self.judge(day, hour, places, kind=kind)

                    if days == 2:
                        self.assertIsNone(finding)
                    else:
                        self.assert_unusual(finding, reason)
                        assert finding is not None
                        # it says on how many days there was another
                        self.assertEqual((finding.days, finding.seen), (DAYS, days))
                        json.dumps(finding)

                    self.pass_by(day, hour, places, kind=kind)


class TestBeingSure(Street):
    def test_it_takes_a_week(self) -> None:
        self.live(MIN_DAYS)

        self.assertIsNone(self.judge(MIN_DAYS - 1, 20, PAVEMENT))
        self.assert_unusual(self.judge(MIN_DAYS, 20, PAVEMENT), Reason.time)

    def test_nothing_is_known_about_other_cameras_and_kinds(self) -> None:
        self.live(DAYS)

        self.assertIsNone(self.judge(DAYS, 20, PAVEMENT, kind="horse"))
        self.assertIsNone(self.habits.judge("back", "person", 0, 1, [((0, 0), 1)]))

    def test_only_what_was_watched_counts(self) -> None:
        for day in range(DAYS):
            for hour in range(8, 18):
                self.habits.watch("front", ["person"], START + day * DAY + hour * HOUR)

            self.pass_by(day, 14, PAVEMENT)

        # nobody has ever looked at that hour
        self.assertIsNone(self.judge(DAYS, 20, PAVEMENT))
        self.assert_unusual(self.judge(DAYS, 9, PAVEMENT), Reason.time)

    def test_keeps_quiet_where_people_wander_about(self) -> None:
        rng = random.Random(1)

        def wander() -> list[tuple[float, float]]:
            x, y = rng.random(), rng.random()
            return [(x, y), ((x + 0.2) % 1, y)]

        for day in range(DAYS):
            self.watch(day)
            for _ in range(2):
                self.pass_by(day, 14, wander())

        findings = [self.judge(DAYS, 14, wander()) for _ in range(100)]

        self.assertEqual(findings, [None] * 100)

    def test_not_all_day_long(self) -> None:
        self.live(DAYS)
        self.watch(DAYS)
        found = 0

        for i in range(2 * MAX_A_DAY):
            found += self.judge(DAYS, 20 + i / 10, PAVEMENT) is not None
            self.pass_by(DAYS, 20 + i / 10, PAVEMENT)

        self.assertEqual(found, MAX_A_DAY)

    def test_a_camera_that_turns_has_no_places(self) -> None:
        self.live(DAYS)

        self.assertIsNone(self.judge(DAYS, 14, OVER_THE_LAWN, is_fixed=False))
        self.assert_unusual(
            self.judge(DAYS, 20, OVER_THE_LAWN, is_fixed=False), Reason.time
        )

    def test_what_was_parked_there_all_along(self) -> None:
        self.live(DAYS)

        # it has only been found again after something was in the way
        parked = [(0.5, 0.5), (0.51, 0.5)]
        self.assertIsNone(self.judge(DAYS, 14, parked, kind="dog"))
        self.assertIsNotNone(self.judge(DAYS, 14, PAVEMENT, kind="dog"))
        # somebody at an odd hour doesn't have to walk
        self.assertIsNotNone(self.judge(DAYS, 20, parked))

    def test_forgets_after_four_weeks(self) -> None:
        for day in range(3):
            self.watch(day)
            self.pass_by(day, 20, PAVEMENT)

        self.live(DAYS - 3, first=3)
        self.assertIsNone(self.judge(DAYS, 20, PAVEMENT))

        self.live(3, first=DAYS)
        self.assert_unusual(self.judge(DAYS + 3, 20, PAVEMENT), Reason.time)
        # and today
        self.assertEqual(len(self.habits.of("front", "person").days), DAYS + 1)


class TestAccepting(Street):
    def accept(
        self,
        day: int,
        hour: float,
        reason: Reason,
        places: list[tuple[float, float]],
        stay: float = 10.0,
    ) -> None:
        start = START + day * DAY + hour * HOUR
        self.habits.of("front", "person").accept(
            Accepted("1", reason, start, stay, walk(start, places))
        )

    def test_the_same_is_normal_from_then_on(self) -> None:
        self.live(DAYS + 2)

        for reason, hour, places in (
            (Reason.time, 20.0, PAVEMENT),
            (Reason.time, 2.5, TO_THE_DOOR),
            (Reason.place, 14.0, OVER_THE_LAWN),
        ):
            with self.subTest(hour=hour):
                day = DAYS + 1
                self.assert_unusual(self.judge(day, hour, places), reason)

                self.accept(day, hour, reason, places)
                self.assertIsNone(self.judge(day, hour, places))
                self.assertIsNone(self.judge(day + 1, hour, places))
                # everything else still isn't
                self.assertIsNotNone(self.judge(day, 9, PAVEMENT))

                self.assertTrue(self.habits.of("front", "person").take_back("1"))
                self.assert_unusual(self.judge(day, hour, places), reason)

    def test_staying_a_bit_longer_is_normal_too(self) -> None:
        self.live(DAYS)
        self.accept(DAYS, 14, Reason.stay, TO_THE_DOOR, stay=600)

        self.assertIsNone(self.judge(DAYS, 14, TO_THE_DOOR, duration=800))
        self.assert_unusual(
            self.judge(DAYS, 14, TO_THE_DOOR, duration=1000), Reason.stay
        )

    def test_is_forgotten_as_well(self) -> None:
        self.live(DAYS)
        self.accept(DAYS, 20, Reason.time, PAVEMENT)
        self.live(DAYS + 1, first=DAYS)

        self.assertIsNone(self.judge(2 * DAYS, 20, PAVEMENT))
        self.assertIsNotNone(self.judge(2 * DAYS + 1, 20, PAVEMENT))

    def test_taking_back_what_nobody_accepted(self) -> None:
        self.assertFalse(self.habits.of("front", "person").take_back("1"))


class TestLateNews(Street):
    def test_what_is_found_later_counts_for_its_day(self) -> None:
        self.live(DAYS)
        self.assertIsNotNone(self.judge(DAYS, 20, PAVEMENT))

        # a second look at the recordings has found somebody
        self.pass_by(DAYS - 5, 20, PAVEMENT)
        self.pass_by(DAYS - 3, 20, PAVEMENT)

        self.assertIsNone(self.judge(DAYS, 20, PAVEMENT))


if __name__ == "__main__":
    unittest.main()
