"""Test that Frigate finds out how far a recording is behind live detection."""

import json
import math
import os
import tempfile
import unittest

from frigate.second_look.objects import FoundObject, KnownObject, Sighting
from frigate.second_look.time_shift import MAX_SIGHTINGS, TimeShifts

ASPECT = 16 / 9
SIZE = (0.05, 0.2)
START = 1000.0


def place_at(time: float, way: int) -> tuple[float, float]:
    """Where somebody is that walks to and fro, each of them in another place."""
    return 0.5 + 0.3 * math.sin(time / 5 + way), 0.5 + 0.1 * way % 0.4


def known(way: int = 0, **changes) -> KnownObject:
    path = [(START + i / 2, *place_at(i / 2, way)) for i in range(60)]
    return KnownObject("person", START, START + 30, path, f"known-{way}", **changes)


def found(shift: float, way: int = 0, count: int = 12) -> FoundObject:
    sightings = []

    for i in range(count):
        x, y = place_at(5 + i, way)
        box = (x - SIZE[0] / 2, y - SIZE[1], x + SIZE[0] / 2, y)
        sightings.append(Sighting(START + 5 + i + shift, 0.8, box))

    return FoundObject("person", sightings)


class TestTimeShift(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = os.path.join(directory.name, "time_shift.json")
        self.shifts = TimeShifts(self.file)

    def learn(self, shift: float, times: int = 3, **changes) -> None:
        for way in range(times):
            self.shifts.learn(
                "front", [found(shift, way)], [known(way, **changes)], ASPECT
            )

    def test_finds_the_shift(self) -> None:
        for shift in (0.0, 0.35, -1.2, 2.4):
            with self.subTest(shift):
                self.shifts = TimeShifts(f"{self.file}{shift}")
                self.learn(shift)
                measured = self.shifts.get("front")
                assert measured is not None
                self.assertAlmostEqual(measured.seconds, shift, delta=0.06)
                self.assertEqual(measured.objects, 3)

    def test_several_people_at_once(self) -> None:
        for _ in range(2):
            self.shifts.learn(
                "front",
                [found(0.8, way) for way in range(3)],
                [known(way) for way in range(4)],
                ASPECT,
            )

        measured = self.shifts.get("front")
        assert measured is not None
        self.assertAlmostEqual(measured.seconds, 0.8, delta=0.06)

    def test_takes_some_people_to_be_sure(self) -> None:
        self.assertIsNone(self.shifts.get("front"))
        self.learn(0.5, times=2)
        self.assertIsNone(self.shifts.get("front"))
        self.assertIsNone(self.shifts.get("back"))

    def test_says_nothing_if_nobody_moves(self) -> None:
        still = found(0.5)
        still.sightings = [
            s._replace(box=still.sightings[0].box) for s in still.sightings
        ]

        for _ in range(9):
            self.shifts.learn("front", [still], [known()], ASPECT)

        self.assertIsNone(self.shifts.get("front"))

    def test_ignores_what_was_found_in_recordings(self) -> None:
        self.learn(0.5, times=5, found_by="second_look")
        self.assertIsNone(self.shifts.get("front"))

    def test_ignores_others(self) -> None:
        for way in range(5):
            obj = found(0.5, way)
            obj.label = "dog"
            self.shifts.learn("front", [obj], [known(way)], ASPECT)

        self.assertIsNone(self.shifts.get("front"))

    def test_remembers_it(self) -> None:
        self.learn(0.35)
        self.assertEqual(TimeShifts(self.file).get("front"), self.shifts.get("front"))

    def test_a_broken_file_does_no_harm(self) -> None:
        for content in ("", "[]", '{"version": 1}', json.dumps({"version": 9})):
            with open(self.file, "w") as file:
                file.write(content)

            with self.subTest(content):
                self.assertIsNone(TimeShifts(self.file).get("front"))

    def test_notices_when_it_changes(self) -> None:
        self.learn(0.35, times=30)
        self.learn(-1.0, times=60)
        measured = self.shifts.get("front")
        assert measured is not None
        self.assertAlmostEqual(measured.seconds, -1.0, delta=0.06)
        self.assertLessEqual(self.shifts.evidence["front"].sightings, MAX_SIGHTINGS + 1)
