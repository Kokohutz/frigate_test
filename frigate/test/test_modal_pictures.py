"""Tests for how Modal tells what pictures show, which has to be like in browsers."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from frigate.pictures.describer import Pictures
from frigate.test.fake_modal import pictures, sessions

CPU = "CPUExecutionProvider"
SIDE = 64


class FakeSession:
    """Tells the color in the middle and at the edge, and keeps what it has seen."""

    seen: list[np.ndarray] = []

    def __init__(self, path: str, options: object, *providers: str) -> None:
        pass

    def run(self, squares: np.ndarray, outputs: object = None) -> list[np.ndarray]:
        self.seen.append(squares)
        middle = squares[:, :, SIDE // 2, SIDE // 2]
        return [np.concatenate([middle, squares[:, :, 0, SIDE // 2]], 1)]


def encode(kind: str, color: tuple[int, int, int], width: int, height: int) -> bytes:
    # OpenCV has the blue one first
    picture = np.full((height, width, 3), color[::-1], np.uint8)
    return bytes(cv2.imencode(kind, picture)[1])


class TestPictures(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        about = {"file": "pictures.onnx", "side": SIDE}
        Path(directory.name, "pictures.json").write_text(json.dumps(about))
        FakeSession.seen = []
        patcher = patch.object(sessions, "Model", FakeSession)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.describer = pictures.Describer(directory.name, CPU)

    def look(self, *encoded: bytes) -> list[list[int] | None]:
        ids = [str(number) for number in range(len(encoded))]
        package = Pictures(ids, list(encoded)).pack("0")
        return [
            None
            if numbers is None
            else np.frombuffer(base64.b64decode(numbers), np.int8).tolist()
            for numbers in pictures.look_at_pictures(self.describer, package)
        ]

    def test_whole_pictures(self) -> None:
        red, blue = (255, 0, 0), (0, 0, 255)
        wide, high, broken = self.look(
            encode(".webp", red, 160, 80), encode(".jpg", blue, 20, 40), b"nothing"
        )
        self.assertIsNone(broken)
        assert wide and high

        # red counts most, and it's gray above
        for found, color in ((wide, red), (high, blue)):
            for value, expected in zip(found[:3], color):
                self.assertAlmostEqual(value, 127 if expected else -127, delta=4)

        self.assertEqual(wide[3:], [0, 0, 0])
        # that one reaches the upper edge
        self.assertEqual(high[3:], high[:3])

        for square in FakeSession.seen:
            self.assertEqual(square.shape, (1, 3, SIDE, SIDE))

        # half as wide as high, and in the middle
        gray = np.abs(FakeSession.seen[-1][0, :, SIDE // 2]).max(0) < 0.01
        self.assertEqual(np.flatnonzero(~gray).tolist(), list(range(16, 48)))

    def test_thin_ones(self) -> None:
        # there's always something left of them
        (found,) = self.look(encode(".png", (255, 0, 0), 1000, 2))
        self.assertIsNotNone(found)


if __name__ == "__main__":
    unittest.main()
