"""Tests for what messages say, and for their pictures."""

import unittest
from typing import Any

import cv2
import numpy as np

from frigate.config import FrigateConfig, MessageRuleConfig
from frigate.messages.findings import Absence, Finding
from frigate.messages.picture import LARGEST_WIDTH, Shot, draw
from frigate.messages.rules import HOUR
from frigate.messages.texts import (
    format_duration,
    format_time,
    tell_absence,
    tell_finding,
)
from frigate.test.message_home import MIDDLE, RIGHT_HALF, at, make_config

EVENING = at("2026-12-23 23:04")


def set_up(**settings: Any) -> FrigateConfig:
    config = make_config(messages={"timezone": "Europe/Berlin"}, **settings)
    config.cameras["yard"].friendly_name = "Garden"
    config.cameras["front"].zones["gate"].friendly_name = "Front gate"
    return config


class TestTimes(unittest.TestCase):
    def test_the_way_people_are_used_to(self) -> None:
        config = set_up()
        self.assertEqual(format_time(config, EVENING), "23:04")
        self.assertEqual(format_time(config, at("2026-07-01 06:30")), "06:30")

        config = set_up(ui={"time_format": "12hour"})
        self.assertEqual(format_time(config, EVENING), "11:04 PM")
        self.assertEqual(format_time(config, at("2026-07-01 00:30")), "12:30 AM")

    def test_durations(self) -> None:
        for seconds, text in (
            (1, "1 second"),
            (45, "45 seconds"),
            (60, "1 minute"),
            (90, "90 seconds"),
            (120, "2 minutes"),
            (3600, "1 hour"),
            (5400, "90 minutes"),
            (3 * HOUR + 60, "3 hours"),
            (24 * HOUR, "1 day"),
            (30 * HOUR, "30 hours"),
            (72 * HOUR, "3 days"),
        ):
            with self.subTest(seconds):
                self.assertEqual(format_duration(seconds), text)


class TestFindings(unittest.TestCase):
    def tell(self, rule: dict[str, Any] | None = None, **facts: Any) -> str:
        finding = Finding(
            **{
                "rule": MessageRuleConfig(name="Rule", **(rule or {})),
                "camera": "front",
                "object_id": "1",
                "label": "person",
                "name": None,
                "plate": None,
                "time": EVENING,
                **facts,
            }
        )
        return tell_finding(set_up(), finding)

    def test_who_and_where(self) -> None:
        for facts, text in (
            ({}, "Person at Front, 23:04"),
            ({"label": "package_left"}, "Package left at Front, 23:04"),
            ({"label": "package_taken"}, "Package taken at Front, 23:04"),
            ({"camera": "yard"}, "Person at Garden, 23:04"),
            ({"zones": ("gate",)}, "Person at Front (Front gate), 23:04"),
            # one that was deleted meanwhile
            ({"zones": ("gate", "old", "path")}, "Person at Front (Front gate, Path)"),
            ({"label": "license_plate"}, "License Plate at Front, 23:04"),
            ({"name": "Alex"}, "Alex at Front, 23:04"),
            ({"label": "car", "name": "amazon"}, "Car (Amazon) at Front, 23:04"),
            ({"label": "car", "plate": "B-XY 1"}, "Car (B-XY 1) at Front, 23:04"),
            # the car's name is known since the plate is
            (
                {"label": "car", "name": "Mum's car", "plate": "B-XY 1"},
                "Mum's car (B-XY 1) at Front, 23:04",
            ),
            ({"label": "car", "name": "B-XY 1", "plate": "b-xy 1"}, "B-XY 1 at Front"),
            (
                {
                    "label": "truck",
                    "plate": "B-XY 1",
                    "looks": {"vehicle_color": "red", "vehicle_type": "pickup"},
                },
                "Red pickup (B-XY 1) at Front, 23:04",
            ),
            (
                {"label": "motorcycle", "looks": {"vehicle_color": "red"}},
                "Red motorcycle at Front, 23:04",
            ),
            ({"label": "dog", "looks": {"animal": "fox"}}, "Fox at Front, 23:04"),
            (
                {"label": "car", "name": "Mum", "looks": {"vehicle_color": "red"}},
                "Mum at Front, 23:04",
            ),
        ):
            with self.subTest(text):
                self.assertTrue(self.tell(**facts).startswith(text), self.tell(**facts))

    def test_unknown_ones(self) -> None:
        looks = {"vehicle_color": "red", "vehicle_type": "pickup"}
        rule = {"strangers": True}

        for seen, text in (({}, "car"), (looks, "red pickup")):
            self.assertEqual(
                self.tell(rule, label="car", plate="B-XY 1", looks=seen),
                f"Unknown {text} (B-XY 1) at Front, 23:04",
            )

    def test_what_could_be_heard(self) -> None:
        rule = {"sounds": ["fire_alarm", "bark"]}
        self.assertEqual(
            self.tell(rule, label="fire_alarm", camera="yard"),
            "Smoke alarm heard at Garden, 23:04",
        )
        self.assertEqual(
            self.tell(rule, label="bark", more=2),
            "Barking dog heard at Front, 23:04\n2 more since the last message.",
        )

    def test_more_about_it(self) -> None:
        self.assertEqual(
            self.tell(
                {"stays": 120},
                unusual={"reason": "time", "time": EVENING},
                more=3,
            ),
            "Person at Front for 2 minutes, 23:04\n"
            "There's hardly ever a person here at this time.\n"
            "3 more since the last message.",
        )


class TestAbsences(unittest.TestCase):
    def tell(self, gap: float = 0, nameless: tuple[str, ...] = (), **rule: Any) -> str:
        settings = MessageRuleConfig(
            **{
                "name": "Rule",
                "nobody": True,
                "start": "06:00",
                "end": "10:00",
                "cameras": ["yard"],
                **rule,
            }
        )
        start, end = at("2026-12-23 06:00"), at("2026-12-23 10:00")
        came = tuple(at(f"2026-12-23 {time}") for time in nameless)
        return tell_absence(set_up(), Absence(settings, start, end, gap, came))

    def test_who_did_not_come(self) -> None:
        time = "between 06:00 and 10:00."

        for rule, text in (
            ({}, f"Nobody was seen at Garden {time}"),
            ({"objects": ["person"]}, f"Nobody was seen at Garden {time}"),
            ({"objects": ["dog"]}, f"No dog was seen at Garden {time}"),
            (
                {"objects": ["dog", "cat", "polar_bear"]},
                f"No dog, cat or polar bear was seen at Garden {time}",
            ),
            ({"names": ["Alex"]}, f"Alex wasn't seen at Garden {time}"),
            (
                {"names": ["Alex", "Sam"], "objects": ["person"]},
                f"Neither Alex nor Sam was seen at Garden {time}",
            ),
            (
                {"cameras": ["front"], "zones": ["gate"], "stays": 60},
                f"Nobody was seen at Front (Front gate) for 1 minute {time}",
            ),
            ({"cameras": []}, f"Nobody was seen {time}"),
            (
                {"cameras": ["yard", "front"]},
                f"Nobody was seen at Garden or Front {time}",
            ),
            # one is gone
            ({"cameras": ["yard", "old"]}, f"Nobody was seen at Garden {time}"),
            ({"line": MIDDLE}, f"Nobody crossed the line at Garden {time}"),
            (
                {"line": MIDDLE, "names": ["Alex"]},
                f"Alex didn't cross the line at Garden {time}",
            ),
            (
                {"area": RIGHT_HALF, "objects": ["car"]},
                f"No car was in the marked area at Garden {time}",
            ),
        ):
            with self.subTest(text):
                self.assertEqual(self.tell(**rule), text)

    def test_somebody_was_not_recognized(self) -> None:
        when = "recognized at Garden between 06:00 and 10:00.\nSomebody without a name"
        self.assertEqual(
            self.tell(names=["Alex"], nameless=("07:10",)),
            f"Alex wasn't {when} was there, at 07:10.",
        )
        self.assertEqual(
            self.tell(names=["Alex", "Sam"], nameless=("07:10", "08:00")),
            f"Neither Alex nor Sam was {when} was there twice, the last time at 08:00.",
        )
        self.assertEqual(
            self.tell(names=["Alex"], nameless=("07:10", "08:00", "09:30")),
            f"Alex wasn't {when} was there 3 times, the last time at 09:30.",
        )

    def test_the_camera_did_not_work(self) -> None:
        first = "Nobody was seen at Garden between 06:00 and 10:00."
        self.assertEqual(self.tell(gap=60), first)
        self.assertEqual(
            self.tell(gap=2 * HOUR),
            f"{first}\nThe camera was off for 2 hours of that time.",
        )
        self.assertEqual(
            self.tell(gap=1800, cameras=[]),
            "Nobody was seen between 06:00 and 10:00.\n"
            "Cameras were off for 30 minutes of that time.",
        )


def film(width: int, height: int, light: int = 120) -> np.ndarray:
    """A gray picture with some noise, as cameras deliver it."""
    noise = np.random.default_rng(1).integers(-9, 9, (height, width, 3))
    image = np.clip(light + noise, 0, 255).astype(np.uint8)
    return cv2.cvtColor(image, cv2.COLOR_BGR2YUV_I420)


class TestPictures(unittest.TestCase):
    def draw(self, frame: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
        picture = draw(Shot(frame, box))
        assert picture is not None
        return cv2.imdecode(np.frombuffer(picture, np.uint8), cv2.IMREAD_COLOR)

    def test_the_size(self) -> None:
        for size, expected in (
            ((640, 480), (640, 480)),
            ((1280, 720), (1280, 720)),
            ((2560, 1440), (LARGEST_WIDTH, 720)),
            # a camera that's mounted sideways
            ((720, 1280), (720, 1280)),
        ):
            with self.subTest(size):
                image = self.draw(film(*size), (10, 10, 50, 90))
                self.assertEqual(image.shape[1::-1], expected)

    def test_there_is_a_frame(self) -> None:
        image = self.draw(film(640, 480), (300, 200, 500, 460))
        # blue, green and red just beside the person
        color = image[330, 298].astype(int)
        self.assertGreater(color[0] - color[2], 80)
        # nothing is drawn over somebody who's large enough
        self.assertLess(np.abs(image[210:450, 310:490].astype(int) - 120).max(), 30)
        self.assertLess(np.abs(image[:150, :150].astype(int) - 120).max(), 30)

    def test_somebody_small_is_enlarged(self) -> None:
        frame = film(640, 480)
        # they wear white
        frame[60:100, 40:60] = 235
        image = self.draw(frame, (40, 60, 60, 100))
        # in the corner that's farthest away
        corner = image[240:, 320:]
        self.assertGreater((corner > 200).all(axis=2).mean(), 0.05)
        self.assertLess((image[240:, :250] > 200).all(axis=2).mean(), 0.001)

    def test_it_gets_brighter_at_night(self) -> None:
        image = self.draw(film(640, 480, light=30), (40, 60, 60, 100))
        self.assertGreater(image[380, 560].mean(), 90)
        self.assertLess(image[380, 100].mean(), 50)

    def test_boxes_may_be_strange(self) -> None:
        for box in (
            (0, 0, 640, 480),
            (-20, -20, 30, 30),
            (600, 400, 700, 500),
            (100, 100, 100, 100),
            (200, 200, 100, 100),
            (700, 500, 800, 600),
            (320, 240, 321, 241),
        ):
            with self.subTest(box):
                self.assertEqual(self.draw(film(640, 480), box).shape, (480, 640, 3))


if __name__ == "__main__":
    unittest.main()
