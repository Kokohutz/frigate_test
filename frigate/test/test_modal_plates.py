"""Tests for how Modal reads license plates, which has to be like in browsers."""

import json
import os
import tempfile
import unittest
from base64 import b64decode
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import av
import cv2
import numpy as np

from frigate.plates.answers import MAX_PICTURE, PlateBody
from frigate.plates.package import Look, Run, Runs
from frigate.second_look.keyframes import read_keyframes, read_pictures
from frigate.test.fake_modal import plates, sessions

# the same ones as in web/e2e/specs/license-plates.spec.ts
CASES = json.loads((Path(__file__).parent / "fixtures/license_plates.json").read_text())
CPU = "CPUExecutionProvider"
MODELS = {
    "finder": {"file": "plates_finder.onnx", "width": 384, "height": 384},
    "reader": {
        "file": "plates_reader.onnx",
        "width": 128,
        "height": 64,
        "margin": 0.1,
    },
}
CAR = 2
PERSON = 0

# ten pictures a second, and every tenth is a whole one
SIZE = (640, 360)
RATE = 10
# what's read in a picture, which is as bright as this times its number
STEP = 10


def to_rectangle(sides: list[float]) -> Any:
    left, top, right, bottom = sides
    return plates.Rectangle(left, top, right - left, bottom - top)


class TestRules(unittest.TestCase):
    def test_whose_plate_it_is(self) -> None:
        for case in CASES["belongs"]:
            with self.subTest(case["why"]):
                belongs = plates.belongs_to(
                    to_rectangle(case["plate"]),
                    to_rectangle(CASES["car"]),
                    [to_rectangle(other) for other in case["others"]],
                )
                self.assertEqual(belongs, case["belongs"])

    def test_which_vehicle_it_is(self) -> None:
        for case in CASES["picks"]:
            with self.subTest(case["why"]):
                vehicles = [tuple(sides) for sides in case["vehicles"]]
                picked = plates.pick_vehicle(vehicles, case["place"], *CASES["size"])
                self.assertIs(
                    picked, None if case["picked"] is None else vehicles[case["picked"]]
                )

    def test_knows_a_vehicle_only_once(self) -> None:
        names = ["person", "car", "motorcycle", "truck"]
        found = [
            [names.index(each["label"]), each["score"], *each["box"]]
            for each in CASES["found"]
        ]
        self.assertEqual(
            plates.find_vehicles(found, [1, 2, 3]),
            [tuple(sides) for sides in CASES["vehicles"]],
        )


class FakeSession:
    """Sees a plate in the middle of each vehicle, and reads how bright it is."""

    # the sides of each, and how sure it is
    found: list[tuple[float, list[float]]] = []

    def __init__(self, path: str, _: Any, providers: list[str]) -> None:
        self.name = os.path.basename(path)
        self.seen: list[np.ndarray] = []
        sessions_made.append(self)

    def get_inputs(self) -> list[Any]:
        return [SimpleNamespace(name="picture")]

    def run(self, outputs: Any, inputs: dict[str, np.ndarray]) -> list[np.ndarray]:
        picture = inputs["picture"]
        self.seen.append(picture)

        if self.name == "plates_finder.onnx":
            assert outputs == ["scores", "boxes"]
            assert picture.shape == (1, 3, 384, 384) and picture.dtype == np.float32
            boxes = [
                [(a + c) / 2, (b + d) / 2, c - a, d - b]
                for _, (a, b, c, d) in self.found
            ]
            scores = [score for score, _ in self.found]
            return [
                np.array(scores, np.float32).reshape(1, -1, 1),
                np.array(boxes, np.float32).reshape(1, -1, 4),
            ]

        assert outputs == ["plate"]
        assert picture.shape == (1, 64, 128, 3) and picture.dtype == np.uint8
        return [np.full((1, 10, 37), picture.mean() / 255, np.float32)]


sessions_made: list[FakeSession] = []


class ReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        sessions_made.clear()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = folder.name

        with open(os.path.join(self.directory, "plates.json"), "w") as file:
            json.dump(MODELS, file)

        middle = (0.9, [0.4, 0.6, 0.6, 0.7])

        for patcher in (
            patch.object(sessions.onnxruntime, "InferenceSession", FakeSession),
            patch.object(FakeSession, "found", [middle]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.reader = plates.Reader(self.directory, CPU)

    def get_seen(self, name: str) -> np.ndarray:
        """Return what a model has seen last."""
        (session,) = [each for each in sessions_made if name in each.name]
        return session.seen[-1][0]


class TestReader(ReaderTest):
    def read(self, vehicle: list[float], *others: list[float], size=(400, 200)) -> Any:
        """Read a plate in a picture, in which every pixel has another color."""
        width, height = size
        y, x = np.mgrid[:height, :width]
        scale = 400 / width
        # blue, green and red
        self.picture = np.stack([(x + y) * scale / 3, y * scale, x * scale / 2], 2)
        self.picture = self.picture.astype(np.uint8)
        return self.reader.read(
            self.picture,
            to_rectangle(vehicle),
            [to_rectangle(other) for other in others],
        )

    def test_gives_the_models_what_they_expect(self) -> None:
        plate = self.read([0, 0, 400, 200])
        self.assertAlmostEqual(plate.width, 80, 3)

        # red comes first, from left to right, and then green from top to bottom
        red, green, _ = self.get_seen("finder")
        self.assertAlmostEqual(float(red[0, -1]), 199 / 255, 1)
        self.assertAlmostEqual(float(red[-1, 0]), 0, 1)
        self.assertAlmostEqual(float(green[-1, 0]), 199 / 255, 1)

        # a bit more than the plate, which is from 160 to 240 and from 120 to 140
        seen = self.get_seen("reader").astype(int)
        for place, x, y in (((0, 0), 152, 118), ((63, 127), 247, 141)):
            np.testing.assert_allclose(seen[place], [x / 2, y, (x + y) / 3], atol=2)

        self.assertEqual(plate.shares.dtype, np.uint8)
        self.assertEqual(plate.shares.shape, (10, 37))
        np.testing.assert_allclose(plate.shares, seen.mean(), atol=1)
        # the picture for humans has the order of colors that is usual here
        self.assertEqual(plate.picture.shape, (24, 96, 3))
        np.testing.assert_allclose(plate.picture[0, 0], [90, 118, 76], atol=2)

    def test_reads_the_surest_plate_of_the_car(self) -> None:
        FakeSession.found = [
            (0.5, [0.05, 0.1, 0.15, 0.2]),
            # of a car that's closer
            (0.9, [0.75, 0.75, 0.95, 0.85]),
            (0.7, [0.25, 0.1, 0.425, 0.2]),
            (0.6, [0.5, 0.1, 0.7, 0.2]),
        ]
        car, closer = [0, 0, 400, 180], [280, 50, 400, 200]
        # it's shown with a bit around it, which is 185 pixels high
        self.assertAlmostEqual(self.read(car, car, closer).width, 70, 3)

    def test_leaves_out_what_can_not_be_read(self) -> None:
        for score, width, is_readable in (
            (0.29, 100, False),
            (0.31, 29, False),
            (0.31, 31, True),
        ):
            with self.subTest(score=score, width=width):
                FakeSession.found = [(score, [0.25, 0.5, 0.25 + width / 400, 0.6])]
                plate = self.read([0, 0, 400, 200])
                self.assertEqual(plate is not None, is_readable)

        FakeSession.found = []
        self.assertIsNone(self.read([0, 0, 400, 200]))

    def test_large_pictures(self) -> None:
        plate = self.read([0, 0, 3200, 1600], size=(3200, 1600))
        # in pixels of the camera, whatever the model gets to see
        self.assertAlmostEqual(plate.width, 640, 2)
        self.assertEqual(plate.picture.shape[1], 320)

    def test_vehicles_at_the_edge(self) -> None:
        self.assertIsNotNone(self.read([-50, 100, 250, 260]))
        self.assertIsNone(self.read([398, 198, 400, 200]))


class TestPackages(ReaderTest):
    """Whole packages, just as Frigate sends them, with real video."""

    def setUp(self) -> None:
        super().setUp()
        self.path = os.path.join(self.directory, "recording.mp4")
        self.parts: list[np.ndarray] = []
        # two seconds, in which it gets brighter and brighter
        with av.open(self.path, "w") as file:
            stream = file.add_stream("libx264", rate=RATE)
            stream.width, stream.height = SIZE
            stream.pix_fmt = "yuv420p"
            stream.gop_size = RATE
            # so that the order in the file isn't that on screen
            stream.max_b_frames = 2

            for number in range(2 * RATE):
                shade = np.full((*SIZE[::-1], 3), STEP * (number + 1), np.uint8)
                frame = av.VideoFrame.from_ndarray(shade, format="bgr24")
                frame.pts, frame.time_base = number, Fraction(1, RATE)
                file.mux(stream.encode(frame))

            file.mux(stream.encode())

        self.video, self.pictures = read_pictures(self.path)

    def pack(
        self, *runs: tuple[int, list[int]], area=(0.0, 0.0, 1.0, 1.0), place=(0.5, 0.9)
    ) -> bytes:
        """Pack groups of pictures.

        Args:
            runs: With which keyframe each of them starts, and which ones of those on
                screen after it somebody has to look at
            area: Where to search for the vehicle
            place: Where the middle of its lower edge should be
        """
        packed = []

        for first, seconds in runs:
            those = self.pictures[first * RATE : (first + 1) * RATE]
            packed.append(
                Run(
                    read_keyframes(self.path, those),
                    [
                        Look(number, area, place)
                        for number, picture in enumerate(those)
                        if round(picture.time * RATE) in seconds
                    ],
                )
            )

        return Runs(self.video, packed).pack("0")

    def look(self, package: bytes, *found: list[float]) -> Any:
        """Let the program look at it, which finds the same in every picture."""

        def find(parts: list[np.ndarray], min_score: float) -> Any:
            self.assertEqual(min_score, 0.3)
            self.parts += parts
            return [list(found) for _ in parts]

        return plates.look_at_vehicle(find, self.reader, package, [CAR])

    def brightness(self, looks: Any) -> list[int]:
        """Tell in which pictures it has read, by the number on screen."""
        return [round(look.shares.mean() * 255 / STEP) - 1 for look in looks]

    def test_finds_all_pictures_of_a_recording(self) -> None:
        self.assertEqual(len(self.pictures), 20)
        self.assertEqual(
            [i for i, picture in enumerate(self.pictures) if picture.is_keyframe],
            [0, 10],
        )
        times = [round(picture.time * RATE) for picture in self.pictures]
        self.assertEqual(sorted(times), list(range(20)))
        # a decoder needs them in another order
        self.assertNotEqual(times, list(range(20)))
        self.assertEqual(
            [tuple(keyframe) for keyframe in self.video.keyframes],
            [tuple(picture[:3]) for picture in self.pictures if picture.is_keyframe],
        )

    def test_reads_the_plate_in_the_right_pictures(self) -> None:
        answer = self.look(
            self.pack((0, [2, 7]), (1, [10, 14])), [CAR, 0.9, 0.1, 0.1, 0.9, 0.9]
        )
        looks, picture = PlateBody(**answer).unpack()
        self.assertEqual(self.brightness(looks), [2, 7, 10, 14])
        # the part of the picture with the car is 0.8 * 1.06 as wide as all of it
        width = 0.2 * 0.8 * 1.06 * SIZE[0]
        for look in looks:
            self.assertAlmostEqual(look.width, width, delta=0.5)

        shown = cv2.imdecode(np.frombuffer(picture, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(shown.shape[1], round(width * 1.2))

    def test_searches_in_a_part_of_the_picture(self) -> None:
        package = self.pack((0, [3]), area=(0.5, 0, 1, 1), place=(0.75, 1.0))
        answer = self.look(package, [CAR, 0.9, 0.0, 0.0, 1.0, 1.0])
        self.assertEqual([part.shape for part in self.parts], [(640, 640, 3)])
        self.assertEqual(len(answer["looks"]), 1)
        # it's in the other half
        package = self.pack((0, [3]), area=(0.5, 0, 1, 1), place=(0.25, 1.0))
        answer = self.look(package, [CAR, 0.9, 0.0, 0.0, 1.0, 1.0])
        self.assertEqual(answer, {"looks": [], "picture": None})

    def test_only_reads_those_of_vehicles(self) -> None:
        package = self.pack((0, [3]))
        answer = self.look(package, [PERSON, 0.9, 0.1, 0.1, 0.9, 0.9])
        self.assertEqual(answer, {"looks": [], "picture": None})
        self.assertEqual(sessions_made, [])

    def test_a_recording_that_is_damaged(self) -> None:
        for package in (self.pack((0, [3])), self.pack((0, [3]), (1, [12]))):
            size = len(read_keyframes(self.path, self.pictures[:10])[0])
            start = package.index(read_keyframes(self.path, self.pictures[:1])[0])
            broken = (
                package[: start + 5] + b"\xab" * (size - 5) + package[start + size :]
            )

            answer = self.look(broken, [CAR, 0.9, 0.1, 0.1, 0.9, 0.9])

            if package.count(b'"number"') == 1:
                # not being able to look isn't the same as seeing nothing
                self.assertIsNone(answer)
            else:
                looks, _ = PlateBody(**answer).unpack()
                self.assertEqual(self.brightness(looks), [12])

    def test_keeps_the_widest_picture_that_is_not_too_large(self) -> None:
        noise = np.random.default_rng(0).integers(0, 255, (300, 320, 3), np.uint8)

        def make(width: float, picture: np.ndarray) -> Any:
            return plates.Plate(np.zeros((10, 37), np.uint8), width, picture)

        small = np.zeros((10, 20, 3), np.uint8)
        packed = plates._pack([make(60, noise[:5]), make(90, noise), make(80, small)])
        self.assertEqual([look["width"] for look in packed["looks"]], [60, 90, 80])
        picture = b64decode(packed["picture"])
        self.assertLess(len(picture), MAX_PICTURE)
        shown = cv2.imdecode(np.frombuffer(picture, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(shown.shape, small.shape)
        self.assertIsNone(plates._pack([make(90, noise)])["picture"])


if __name__ == "__main__":
    unittest.main()
