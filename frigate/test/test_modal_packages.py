"""Tests for how Modal finds packages, which has to be like in browsers."""

import base64
import json
import os
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any
from unittest.mock import patch

import av
import numpy as np

from frigate.parcels.answers import PlaceBody
from frigate.parcels.package import Comparison, Side
from frigate.parcels.save import find_changes
from frigate.second_look.keyframes import read_keyframes, read_pictures
from frigate.test.fake_modal import parcels, pictures, sessions

# the same ones as in web/e2e/specs/packages.spec.ts
CASES = json.loads((Path(__file__).parent / "fixtures/packages.json").read_text())
CPU = "CPUExecutionProvider"
# in how many pictures something passes by that isn't there in the others
PASSING = 2
NUMBERS = 8


def draw(cases: dict[str, Any], case: dict[str, Any], side: str) -> list[np.ndarray]:
    """Draw the pictures from before or after somebody was there."""
    width, height = cases["size"]
    x, y = np.arange(width)[None, :], np.arange(height)[:, None]
    ground = 110 + 40 * np.sin(x * 0.11) * np.sin(y * 0.13)
    light = case.get("light", 1) if side == "after" else 1
    pictures = []

    for number in range(5):
        picture = np.repeat(ground[..., None], 3, axis=2)
        passing = case.get("passing", []) if number < PASSING else []

        for left, top, right, bottom, *color in case[side] + passing:
            # OpenCV has the blue one first
            picture[top:bottom, left:right] = color[::-1]

        pictures.append(np.floor(picture * light + 0.5).astype(np.uint8))

    return pictures


class TestPlaces(unittest.TestCase):
    def test_what_has_changed(self) -> None:
        for case in CASES["cases"]:
            with self.subTest(case["why"]):
                (before, was_known), (after, is_known) = (
                    parcels.steady(draw(CASES, case, side))
                    for side in ("before", "after")
                )
                known = was_known & is_known
                places = parcels.find_places(
                    parcels.find_changed(before, after, known),
                    known,
                    [tuple(area) for area in case["areas"]],
                    CASES["height"],
                )
                self.assertEqual([list(place) for place in places], case["places"])

    def test_what_moves_all_the_time(self) -> None:
        pictures = draw(CASES, CASES["cases"][0], "before")

        for number, picture in enumerate(pictures):
            picture[100:140, 100:140] = 50 * number

        _, known = parcels.steady(pictures)
        self.assertFalse(known[100:140, 100:140].any())
        self.assertTrue(known[:90].all())

    def test_squares(self) -> None:
        for case in CASES["squares"]:
            place = parcels.Place(*case["place"])
            self.assertEqual(list(parcels.find_square(place)), case["square"])

    def test_around_the_picture_it_is_gray(self) -> None:
        picture = np.full((360, 640, 3), 200, np.float32)
        part = parcels.cut_out(picture, parcels.Place(600, 320, 640, 360))
        self.assertEqual(part.shape, (60, 60, 3))
        self.assertEqual(part[0, 0].tolist(), [200] * 3)
        self.assertEqual(part[-1, -1].tolist(), [127] * 3)

    def test_how_certain_it_is(self) -> None:
        for case in CASES["judged"]:
            packages, others = (
                parcels._add_up(np.array([case[name]], np.float32))
                for name in ("packages", "others")
            )
            certainty = 1 / (1 + np.exp(others - packages))
            self.assertAlmostEqual(float(certainty[0]), case["certainty"], 4)


class FakeSession:
    """Takes whatever is brown in the middle for a package."""

    shapes: list[tuple[int, ...]] = []

    def __init__(self, path: str, options: Any, *providers: str) -> None:
        pass

    def run(self, pictures: np.ndarray, outputs: Any = None) -> list[np.ndarray]:
        self.shapes.append(pictures.shape)
        middle = pictures.shape[2] // 2
        red, _, blue = pictures[:, :, middle, middle].T
        numbers = np.zeros((len(pictures), NUMBERS), np.float32)
        numbers[:, 0] = red - blue > 0.3
        numbers[:, 1] = red - blue <= 0.3
        return [numbers]


def encode(*numbers: int) -> str:
    return base64.b64encode(np.array(numbers, np.int8).tobytes()).decode()


class TestVisits(unittest.TestCase):
    """Whole visits, just as Frigate sends them, with real video."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        FakeSession.shapes = []
        about = {
            **{"file": "pictures.onnx", "side": 64, "scale": 100},
            "packages": {
                "numbers": [encode(127, *[0] * 7), encode(127, 0, 9, *[0] * 5)],
                "numbers_of_others": [encode(0, 127, *[0] * 6)],
            },
        }
        Path(self.directory, "pictures.json").write_text(json.dumps(about))
        patcher = patch.object(sessions, "Model", FakeSession)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.judge = parcels.Judge(pictures.Describer(self.directory, CPU))

    def film(self, pictures: list[np.ndarray], scale: int = 1) -> tuple[Any, Side]:
        path = os.path.join(self.directory, "film.mp4")

        with av.open(path, "w") as file:
            stream = file.add_stream("libx264", rate=1)
            stream.width, stream.height = (side * scale for side in CASES["size"])
            stream.pix_fmt = "yuv420p"
            stream.gop_size = 1

            for number, picture in enumerate(pictures):
                large = np.ascontiguousarray(picture.repeat(scale, 0).repeat(scale, 1))
                frame = av.VideoFrame.from_ndarray(large, format="bgr24")
                frame.pts, frame.time_base = number, Fraction(1, 1)
                file.mux(stream.encode(frame))

            file.mux(stream.encode())

        video, found = read_pictures(path)
        return video, Side(read_keyframes(path, found), [0.0] * len(found))

    def look(self, why: str, scale: int = 1, count: int = 5) -> Any:
        case = next(case for case in CASES["cases"] if case["why"] == why)
        video, before = self.film(draw(CASES, case, "before"), scale)
        _, after = self.film(draw(CASES, case, "after")[:count], scale)
        areas = [tuple(area) for area in case["areas"]]
        package = Comparison(video, before, after, areas, CASES["height"])
        return case, parcels.look_at_visit(self.judge, package.pack("0"))

    def test_left_and_taken(self) -> None:
        for why, label in (
            ("somebody has left a box", "package_left"),
            ("somebody has taken it", "package_taken"),
        ):
            # larger pictures are made smaller first
            for scale in (1, 3):
                with self.subTest(why, scale=scale):
                    case, found = self.look(why, scale)
                    (place,) = [PlaceBody.model_validate(one) for one in found]
                    (change,) = find_changes([place])
                    self.assertEqual(change.label, label)
                    sides = [
                        side * size for side, size in zip(change.box, [640, 360] * 2)
                    ]
                    np.testing.assert_allclose(sides, case["places"][0], atol=4)

    def test_nothing(self) -> None:
        self.assertEqual(self.look("nothing has changed")[1], [])
        # so nobody needs the model
        self.assertEqual(FakeSession.shapes, [])

    def test_too_few_pictures(self) -> None:
        self.assertIsNone(self.look("somebody has left a box", count=2)[1])
        self.assertIsNotNone(self.look("somebody has left a box", count=3)[1])

    def test_what_is_no_video(self) -> None:
        video, side = self.film(draw(CASES, CASES["cases"][0], "before"))
        broken = Side([b"\0\0\0\4abcd"] * 5, side.times)
        package = Comparison(video, side, broken, [(0, 0, 1, 1)], 0.5)
        self.assertIsNone(parcels.look_at_visit(self.judge, package.pack("0")))

    def test_shape_for_the_model(self) -> None:
        self.look("two things, the larger one first")
        self.assertEqual(FakeSession.shapes[-1], (4, 3, 64, 64))
