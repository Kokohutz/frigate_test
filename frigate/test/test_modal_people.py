"""Tests for how Modal describes people, which has to be like in browsers."""

import json
import math
import os
import unittest
from base64 import b64decode
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import av
import cv2
import numpy as np

from frigate.people.package import Portrait, Portraits
from frigate.people.store import Stage
from frigate.second_look.keyframes import Video
from frigate.second_look.looks import WHOLE_PICTURE, Area
from frigate.second_look.moments import Place
from frigate.test.fake_modal import people, sessions
from frigate.test.test_on_kaggle import SIZE, VIDEOS

# the same ones as in web/e2e/specs/people-recognition.spec.ts
CASES = json.loads(
    (Path(__file__).parent / "fixtures/people_portraits.json").read_text()
)
CPU = "CPUExecutionProvider"
GPU = "CUDAExecutionProvider"
PERSON = 5
CAT = 6

# all numbers of the clothes and of the face, and how wide the face is
CLOTHES = 0.5
FACE = -2.0
FACE_WIDTH = 24.0


def draw_waves() -> np.ndarray:
    """Draw a smooth picture, in which it doesn't matter how exactly one calculates."""
    width, height = CASES["picture"]
    return np.array(
        [
            [
                [
                    # like browsers round it
                    math.floor(128.5 + 100 * math.sin(x / 9 + c) * math.cos(y / 7 - c))
                    for c in range(3)
                ]
                for x in range(width)
            ]
            for y in range(height)
        ],
        np.float32,
    )


class TestRules(unittest.TestCase):
    def assert_values(self, picture: np.ndarray, values: list[list[float]]) -> None:
        for color, row, column, value in values:
            self.assertAlmostEqual(
                float(picture[int(row), int(column), int(color)]), value, delta=0.6
            )

    def test_scales(self) -> None:
        for case in CASES["scaled"]:
            with self.subTest(case["part"]):
                person = people.Person(*case["part"])
                scaled = people.scale(draw_waves(), person, tuple(case["size"]))
                self.assertEqual(scaled.shape[1::-1], tuple(case["size"]))
                self.assert_values(scaled, case["values"])

    def test_scales_what_is_at_the_edge(self) -> None:
        picture = draw_waves()

        for place in ((59.9, 39.8, 0.05, 0.1), (-3.0, -3.0, 2.0, 2.0)):
            with self.subTest(place):
                scaled = people.scale(picture, people.Person(*place), (4, 8))
                self.assertEqual(scaled.shape, (8, 4, 3))

    def test_turns_faces_upright(self) -> None:
        case = CASES["face"]
        face = people.cut_out_face(draw_waves(), np.array(case["points"]))
        self.assertEqual(face.shape, (112, 112, 3))
        self.assert_values(face, case["values"])

    def test_tells_how_much_can_be_seen(self) -> None:
        y, x = np.mgrid[:112, :112]

        for case in CASES["details"]:
            with self.subTest(case["why"]):
                gray = sum(
                    height * np.sin(x / across) * np.cos(y / down)
                    for height, across, down in case["waves"]
                )
                # blue, green, and red
                face = np.stack([128 + share * gray for share in (0.6, 0.8, 1)], 2)
                detail = people.measure_detail(face.round().astype(np.uint8))
                self.assertAlmostEqual(detail, case["detail"], 3)

    def test_reads_what_the_finder_says(self) -> None:
        case = CASES["finder"]
        found = people.read_faces(
            make_answers(*case["size"], case["cells"]), case["size"][0]
        )
        self.assertEqual(len(found), len(case["faces"]))

        for face, expected in zip(found, case["faces"]):
            self.assertAlmostEqual(face.score, expected["score"], 3)
            np.testing.assert_allclose(face[1:5], expected["box"], atol=0.05)
            np.testing.assert_allclose(face.points, expected["points"], atol=0.05)

    def test_searches_for_faces_where_they_should_be(self) -> None:
        for case in CASES["face_areas"]:
            with self.subTest(case["person"]):
                area = people.find_face_area(
                    people.Person(*case["person"]), *case["size"]
                )
                self.assertEqual(list(area), case["area"])

    def test_chooses_the_face_of_somebody(self) -> None:
        for case in CASES["own_faces"]:
            with self.subTest(case["why"]):
                faces = [
                    people.Face(1, *face, points=np.zeros((5, 2)))
                    for face in case["faces"]
                ]
                picked = people.pick_face(
                    faces,
                    people.Person(*case["person"]),
                    [people.Person(*sides) for sides in case["everybody"]],
                )
                self.assertIs(
                    picked, None if case["picked"] is None else faces[case["picked"]]
                )

    def test_chooses_who_is_at_a_place(self) -> None:
        for case in CASES["people"]:
            with self.subTest(case["why"]):
                boxes = [tuple(box) for box in case["boxes"]]
                picked = people.pick_person(boxes, tuple(case["place"]), *case["size"])
                self.assertIs(
                    picked, None if case["picked"] is None else boxes[case["picked"]]
                )


def make_answers(
    width: int, height: int, cells: list[dict[str, Any]]
) -> list[np.ndarray]:
    """Say what the model for faces says, in the order in which it does."""
    answers: list[np.ndarray] = []

    for name in ("is_face", "is_thing", "box", "points"):
        for stride in people.STRIDES:
            columns = width // stride
            size = {"box": 4, "points": 10}.get(name, 1)
            values = np.zeros((columns * (height // stride), size), np.float32)

            for cell in cells:
                if cell["stride"] == stride:
                    values[cell["row"] * columns + cell["column"]] = cell[name]

            answers.append(values)

    return answers


class FakeSession:
    """Sees a face where somebody's should be, and the same in everybody."""

    # how wrong the GPU is, which may also not know what to do
    gpu_error = 0.0
    is_gpu_broken = False
    sessions: list["FakeSession"] = []

    def __init__(self, path: str, _: Any, providers: list[str]) -> None:
        self.name = os.path.basename(path)
        self.is_gpu = providers[0] == GPU
        self.shapes: list[tuple[int, ...]] = []
        self.sessions.append(self)

        if self.is_gpu and self.is_gpu_broken:
            raise RuntimeError("Out of memory")

    def get_inputs(self) -> list[Any]:
        return [SimpleNamespace(name="picture")]

    def run(self, _: Any, inputs: dict[str, np.ndarray]) -> list[np.ndarray]:
        ((name, picture),) = inputs.items()
        assert name == "picture" and picture.dtype == np.float32
        self.shapes.append(picture.shape)
        _, _, height, width = picture.shape

        if self.name == "people_finder.onnx":
            # it's as large as FACE_WIDTH there, in the middle and close to the top
            cell = {
                **{"stride": 8, "row": 5, "column": width // 16},
                **{"is_face": 1, "is_thing": 1},
                "box": [0, 0, *[math.log(FACE_WIDTH / 8)] * 2],
                "points": [-1, -1, 1, -1, 0, 0, -1, 1, 1, 1],
            }
            return [answer[None] for answer in make_answers(width, height, [cell])]

        count, value = {"face": (128, FACE), "body": (256, CLOTHES)}[
            self.name.removeprefix("people_").removesuffix(".onnx")
        ]
        values = np.full((1, count), value, np.float32)

        if self.is_gpu:
            values[0, ::2] *= 1 - self.gpu_error

        return [values]


class DescriberTest(unittest.TestCase):
    def setUp(self) -> None:
        FakeSession.sessions = []

        for patcher in (
            patch.object(sessions.onnxruntime, "InferenceSession", FakeSession),
            patch.object(FakeSession, "gpu_error", 0.0),
            patch.object(FakeSession, "is_gpu_broken", False),
            patch("builtins.print"),
        ):
            self.print = patcher.start()
            self.addCleanup(patcher.stop)

    def get_used(self) -> list[str]:
        """Tell which models are there, and what calculates them."""
        return sorted(
            f"{session.name.removeprefix('people_').removesuffix('.onnx')}"
            f" {'GPU' if session.is_gpu else 'CPU'}"
            for session in FakeSession.sessions
        )


class TestDescriber(DescriberTest):
    def describe(self, *place: float, provider: str = CPU) -> Any:
        picture = np.zeros((360, 640, 3), np.uint8)
        describer = people.Describer("/models", provider)
        return describer.describe(picture, people.Person(*place), [])

    def test_describes_clothes_and_face(self) -> None:
        clothes, portrait = self.describe(100, 50, 100, 300)
        np.testing.assert_array_equal(clothes, np.full(256, CLOTHES))
        np.testing.assert_array_equal(portrait.numbers, np.full(128, FACE))
        # the part has 120 pixels, and was shown twice as large
        self.assertAlmostEqual(portrait.face.width, FACE_WIDTH / 2, 3)
        # it's all black
        self.assertEqual(portrait.detail, 0)
        shapes = {session.name: session.shapes for session in FakeSession.sessions}
        self.assertEqual(
            shapes,
            {
                "people_body.onnx": [(1, 3, 256, 128)],
                "people_finder.onnx": [(1, 3, 256, 256)],
                "people_face.onnx": [(1, 3, 112, 112)],
            },
        )

    def test_leaves_out_what_is_too_small(self) -> None:
        self.assertEqual(self.describe(100, 50, 35, 39), (None, None))
        # it doesn't even load anything for that
        self.assertEqual(FakeSession.sessions, [])

        clothes, portrait = self.describe(100, 50, 35, 40)
        self.assertIsNotNone(clothes)
        self.assertIsNone(portrait)

    def test_uses_the_gpu_if_it_calculates_the_same(self) -> None:
        for error, is_broken, used in (
            (0.01, False, "body GPU"),
            (0.9, False, "body CPU"),
            (0.0, True, "body CPU"),
        ):
            with self.subTest(error=error, is_broken=is_broken):
                FakeSession.sessions = []
                FakeSession.gpu_error = error
                FakeSession.is_gpu_broken = is_broken
                describer = people.Describer("/models", GPU)
                picture = np.zeros((360, 640, 3), np.uint8)

                for _ in range(3):
                    describer.describe(picture, people.Person(0, 0, 30, 90), [])

                # both are tried once
                self.assertEqual(self.get_used(), ["body CPU", "body GPU"])
                counts = {
                    "body GPU" if session.is_gpu else "body CPU": len(session.shapes)
                    for session in FakeSession.sessions
                }
                self.assertEqual(max(counts, key=lambda name: counts[name]), used)


class TestPackages(DescriberTest):
    """Whole packages, just as Frigate sends them."""

    CODEC = "avc1.64100a"
    # somebody who fills the picture, which is tiny
    FEET = Place(0.5, 1.0, 1.0)
    SOMEBODY = [PERSON, 0.6, 0.0, 0.0, 1.0, 1.0]

    def look(
        self,
        pictures: list[bytes],
        looks: list[Area] | None = None,
        places: list[Place] | None = None,
        found: list[list[list[float]]] | None = None,
    ) -> Any:
        description = b64decode(VIDEOS[self.CODEC][0])
        looks = looks or [WHOLE_PICTURE] * len(pictures)
        places = places or [self.FEET] * len(pictures)
        package = Portraits(
            Video(self.CODEC, description, *SIZE, []),
            [
                Portrait(data, look, place, None)
                for data, look, place in zip(pictures, looks, places)
            ],
            Stage.EVERYTHING,
        ).pack("0")
        self.parts: list[np.ndarray] = []

        def find(parts: list[np.ndarray], min_score: float) -> Any:
            self.assertEqual(min_score, people.MIN_SCORE)
            self.parts = parts
            return found or [[self.SOMEBODY]] * len(parts)

        return people.look_at_somebody(
            find, people.Describer("/models", CPU), package, PERSON
        )

    def test_looks_at_keyframes(self) -> None:
        dark, grey, bright = (b64decode(data) for data in VIDEOS[self.CODEC][1])
        broken = grey[:5] + bytes([0xAB]) * (len(grey) - 5)
        results = self.look([dark, broken, bright])

        # the detector gets those that can be decoded, in the size it wants
        self.assertEqual([part.shape for part in self.parts], [(640, 640, 3)] * 2)
        self.assertLess(self.parts[0].mean(), 40)
        self.assertGreater(self.parts[1].mean(), 190)
        self.assertEqual([result is None for result in results], [False, True, False])

        for result in (results[0], results[2]):
            self.assertEqual(set(result), {"box", "clothes", "face"})
            self.assertEqual(result["box"], self.SOMEBODY[2:])
            clothes = np.frombuffer(b64decode(result["clothes"]), "<f4")
            numbers = np.frombuffer(b64decode(result["face"]["numbers"]), "<f4")
            np.testing.assert_array_equal(clothes, np.full(256, CLOTHES))
            np.testing.assert_array_equal(numbers, np.full(128, FACE))
            self.assertEqual(result["face"]["width"], FACE_WIDTH / 2)
            self.assertIsInstance(result["face"]["detail"], float)
            left, top, right, bottom = result["face"]["box"]
            self.assertAlmostEqual(right - left, FACE_WIDTH / 2 / SIZE[0], 3)
            self.assertAlmostEqual(bottom - top, FACE_WIDTH / 2 / SIZE[1], 3)
            self.assertGreater(left, 0)
            self.assertGreater(top, 0)

    def test_only_describes_who_is_there(self) -> None:
        pictures = [b64decode(data) for data in VIDEOS[self.CODEC][1]]
        cat = [CAT, 0.9, *self.SOMEBODY[2:]]
        elsewhere = [PERSON, 0.9, 0.0, 0.0, 0.2, 0.3]
        results = self.look(pictures, found=[[cat], [elsewhere], [cat, self.SOMEBODY]])
        self.assertEqual(results[:2], [{}, {}])
        self.assertIn("clothes", results[2])

    def test_finds_them_in_a_part_of_the_picture(self) -> None:
        pictures = [b64decode(VIDEOS[self.CODEC][1][0])]
        # they stand in the right half, and only that is looked at
        looks, places = [(0.5, 0.0, 1.0, 1.0)], [Place(0.75, 1.0, 1.0)]
        (result,) = self.look(pictures, looks, places)
        self.assertIn("clothes", result)
        # the person is 32 pixels wide, which isn't enough for a face
        self.assertNotIn("face", result)

        # that isn't somebody who should be much further left
        places = [Place(0.1, 1.0, 1.0)]
        self.assertEqual(self.look(pictures, looks, places), [{}])

    def test_the_saved_picture_only_tells_what_they_wear(self) -> None:
        """Whoever wears the same in the keyframes is the one it's about."""
        picture = np.full((2000, 1000, 3), 128, np.uint8)
        saved = cv2.imencode(".webp", picture)[1].tobytes()
        box = (0.1, 0.0, 0.9, 1.0)
        description, keyframes = VIDEOS[self.CODEC]
        parts: list[np.ndarray] = []

        def find(all_parts: list[np.ndarray], _: float) -> Any:
            parts.extend(all_parts)
            return [[self.SOMEBODY]] * len(all_parts)

        for data, is_readable in ((saved, True), (b"nothing", False)):
            with self.subTest(is_readable=is_readable):
                parts.clear()
                package = Portraits(
                    Video(self.CODEC, b64decode(description), *SIZE, []),
                    [
                        Portrait(data, None, None, box),
                        *(
                            Portrait(b64decode(data), WHOLE_PICTURE, self.FEET, None)
                            for data in keyframes[1:]
                        ),
                    ],
                    Stage.EVERYTHING,
                )
                self.assertTrue(package.has_saved)
                describer = people.Describer("/models", CPU)
                first, *others = people.look_at_somebody(
                    find, describer, package.pack("0"), PERSON
                )
                # nobody has to be found in it
                self.assertEqual(len(parts), 2)
                self.assertEqual(
                    [set(result) for result in others], [{"box", "clothes", "face"}] * 2
                )

                if is_readable:
                    self.assertEqual(set(first), {"box", "clothes"})
                    self.assertEqual(first["box"], list(box))
                else:
                    self.assertIsNone(first)

    def test_looks_at_saved_pictures(self) -> None:
        picture = np.full((2000, 1000, 3), 128, np.uint8)
        data = cv2.imencode(".webp", picture)[1].tobytes()
        box = (0.1, 0.0, 0.9, 1.0)
        package = Portraits(
            None,
            [Portrait(data, None, None, box), Portrait(b"nothing", None, None, box)],
            Stage.SNAPSHOT,
        ).pack("0")
        parts: list[np.ndarray] = []

        def look(*others: list[float]) -> Any:
            def find(all_parts: list[np.ndarray], _: float) -> Any:
                parts.extend(all_parts)
                return [others] * len(all_parts)

            describer = people.Describer("/models", CPU)
            return people.look_at_somebody(find, describer, package, PERSON)

        result, broken = look([PERSON, 0.8, *box], [CAT, 0.9, 0.3, 0, 0.7, 0.4])
        self.assertEqual([part.shape for part in parts], [(640, 640, 3)])
        self.assertIsNone(broken)
        # they are 800 pixels wide, of which 1280 / 2000 are left. That makes a square of
        # 615 of which every other pixel is shown to the finder
        width = FACE_WIDTH * 960 / 320
        self.assertAlmostEqual(result["face"]["width"], width, delta=0.5)
        # where it is doesn't depend on that
        left, top, right, bottom = result["face"]["box"]
        self.assertAlmostEqual(right - left, width / 1000, 3)
        self.assertAlmostEqual(bottom - top, width / 2000, 3)
        self.assertEqual(result["box"], list(box))

        # it's certain where they are, but the face may be that of somebody else
        result, _ = look([PERSON, 0.4, 0.3, 0.02, 0.7, 1])
        self.assertEqual(set(result), {"box", "clothes"})
        # it doesn't matter if nobody else is found, not even them
        result, _ = look()
        self.assertEqual(set(result), {"box", "clothes", "face"})

    def test_colors(self) -> None:
        for height, kind in ((360, 5), (1080, 1)):
            with self.subTest(height):
                picture = np.zeros((height, 640, 3), np.uint8)
                picture[:] = (40, 180, 220)
                frame = av.VideoFrame.from_ndarray(picture, format="bgr24").reformat(
                    format="yuv420p",
                    dst_colorspace="ITU601" if kind == 5 else "ITU709",
                )
                # most cameras don't tell
                frame.colorspace = 2
                np.testing.assert_allclose(people.to_picture(frame), picture, atol=4)
