"""Tests for the colors and types of vehicles, and for kinds of animals."""

import json
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

from frigate.api import picture_search as api
from frigate.models import Event
from frigate.pictures import looks
from frigate.pictures.kinds import ANIMAL, COLOR, GROUPS, LOOKS, TYPE
from frigate.test.http_api.test_http_picture_search import (
    PICTURES,
    PictureSearchTest,
    pack,
)

REPOSITORY = Path(__file__).parents[3]
# what the numbers of a picture can be made of
THINGS = ("red", "blue", "car", "sports car", "pickup", "fox", "person")


def mix(**shares: float) -> bytes:
    """Get the numbers of something that's a bit of everything."""
    direction = np.zeros(768, np.int8)

    for thing, share in shares.items():
        direction[THINGS.index(thing.replace("_", " "))] = round(100 * share)

    return direction.tobytes()


def group(*things: str, labels: list[str] | None = None) -> dict[str, list]:
    numbers = [pack(mix(**{thing.replace(" ", "_"): 1})) for thing in things]
    return {"labels": labels or list(things), "numbers": numbers}


MODEL = {
    **PICTURES,
    "looks": {
        COLOR: group("red", "blue"),
        TYPE: group("car", "sports car", "pickup", labels=["car", "car", "pickup"]),
        ANIMAL: group("fox", "person"),
    },
}


def paint(*color: int) -> bytes:
    """A picture of a single color, given as blue, green and red."""
    return cv2.imencode(".webp", np.full((40, 60, 3), color, np.uint8))[1].tobytes()


RED = paint(30, 20, 200)
# as cameras show it at night, which may have a slight tint
NIGHT = paint(91, 90, 89)


class LooksTest(PictureSearchTest):
    def setUp(self) -> None:
        super().setUp()
        looks._get_words.cache_clear()
        self.addCleanup(looks._get_words.cache_clear)
        self.enterContext(patch.object(looks, "get_picture_model", lambda: MODEL))

    def look(self, id: str, **fields) -> dict[str, str] | None:
        return (Event.get(Event.id == id).data or {}).get("looks")


class TestTelling(LooksTest):
    def test_vehicles(self) -> None:
        red_pickup = mix(red=1, pickup=1)
        self.assertEqual(
            looks.tell("car", red_pickup, RED), {COLOR: "red", TYPE: "pickup"}
        )
        # that's known already
        self.assertEqual(looks.tell("motorcycle", red_pickup, RED), {COLOR: "red"})
        self.assertEqual(looks.tell("bicycle", red_pickup, RED), {})
        self.assertEqual(looks.tell("person", red_pickup, RED), {})

    def test_only_if_it_is_certain(self) -> None:
        either = mix(red=1, blue=0.99, pickup=1)
        self.assertEqual(looks.tell("car", either, RED), {TYPE: "pickup"})

    def test_several_kinds_of_cars(self) -> None:
        """Nobody knows which one it is, but it's a car."""
        self.assertEqual(looks.tell("car", mix(car=1, sports_car=1), RED)[TYPE], "car")

    def test_no_colors_at_night(self) -> None:
        for picture in (NIGHT, None, b"broken"):
            with self.subTest(picture=picture):
                self.assertEqual(
                    looks.tell("car", mix(red=1, pickup=1), picture), {TYPE: "pickup"}
                )

    def test_animals(self) -> None:
        self.assertEqual(looks.tell("dog", mix(fox=1), NIGHT), {ANIMAL: "fox"})
        # the detection was wrong, which isn't a kind of animal
        self.assertEqual(looks.tell("dog", mix(person=1), NIGHT), {})

    def test_without_a_model(self) -> None:
        with patch.object(looks, "get_picture_model", lambda: None):
            self.assertEqual(looks.tell("dog", mix(fox=1), NIGHT), {})

    def test_an_older_model(self) -> None:
        with patch.object(looks, "get_picture_model", lambda: PICTURES):
            self.assertEqual(looks.tell("dog", mix(fox=1), NIGHT), {})

    def test_the_words_of_the_image(self) -> None:
        """All that the model can say is either known or only there to compare with."""
        path = REPOSITORY / "docker" / "main" / "picture_words.json"

        if not path.exists():
            self.skipTest("Only in the repository")

        words = json.loads(path.read_text())["looks"]
        self.assertEqual(set(words), set(LOOKS))

        for name, known in LOOKS.items():
            self.assertEqual(len(words[name]["labels"]), len(words[name]["numbers"]))
            self.assertEqual(
                set(words[name]["labels"]) - set(known),
                {"person", "car"} if name == ANIMAL else set(),
            )
            self.assertEqual(set(known) - set(words[name]["labels"]), set())

        # each of them only says one thing
        self.assertEqual(len(GROUPS), sum(map(len, LOOKS.values())))


class TestKeeping(LooksTest):
    def test_written_down_with_the_numbers(self) -> None:
        self.come("one", picture=RED, label="car", data={"score": 0.7})
        self.come("other", 1, picture=RED, label="car")
        self.come("somebody", 2, picture=RED, label="person")
        self.describer.save(
            ["one", "other", "somebody", "gone"],
            [mix(red=1, pickup=1), None, mix(red=1), mix(red=1)],
        )
        self.assertEqual(self.look("one"), {COLOR: "red", TYPE: "pickup"})
        # nothing else is lost
        self.assertEqual(Event.get(Event.id == "one").data["score"], 0.7)
        self.assertIsNone(self.look("other"))
        self.assertIsNone(self.look("somebody"))
        self.describer.announce.assert_called_once_with(["one"])

    def test_only_what_is_new_is_news(self) -> None:
        now = time.time() - self.start
        self.come("new", now - 60, label="car")
        self.come("old", now - 9 * 3600, label="car")
        updater = MagicMock()
        api.announce(["new", "old"], updater)
        updater.publish.assert_called_once_with("new", "late_look")


class TestFilter(LooksTest):
    def setUp(self) -> None:
        super().setUp()

        for i, (color, kind) in enumerate(
            (("red", "pickup"), ("blue", "pickup"), ("red", "car"), ("green", None))
        ):
            found = {COLOR: color, **({TYPE: kind} if kind else {})}
            self.come(f"{color}-{kind}", i, label="car", data={"looks": found})

        self.come("fox", 5, label="dog", data={"looks": {ANIMAL: "fox"}})
        self.come("somebody", 6)

    def find(self, wanted: str) -> set[str]:
        answer = self.call("GET", "/events", params={"looks": wanted})
        self.assertEqual(answer.status_code, 200)
        return {event["id"] for event in answer.json()}

    def test_one_of_each_group(self) -> None:
        for wanted, found in (
            ("red", {"red-pickup", "red-car"}),
            ("red,blue", {"red-pickup", "red-car", "blue-pickup"}),
            ("red,blue,pickup", {"red-pickup", "blue-pickup"}),
            ("fox", {"fox"}),
            # nothing is both
            ("fox,red", set()),
        ):
            with self.subTest(wanted=wanted):
                self.assertEqual(self.find(wanted), found)

        self.assertEqual(len(self.find("all")), 6)
