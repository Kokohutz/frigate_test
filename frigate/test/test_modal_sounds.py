"""Tests for how Modal listens to recordings, which has to be like in browsers."""

import http.client
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import Mock, patch

import numpy as np
import onnxruntime

from frigate.sounds import aac
from frigate.sounds.kinds import SoundEnum
from frigate.sounds.package import Wanted, pack
from frigate.sounds.track import Sound, read_sound
from frigate.test.fake_modal import sounds
from frigate.test.sounds import make_noise, write_recording

# the same ones as in web/e2e/specs/sound-recognition.spec.ts
CASES = json.loads(
    (Path(__file__).parent / "fixtures/sound_listening.json").read_text()
)


def make_samples(parts: list[list[float]]) -> np.ndarray:
    """Make sound of so many seconds of some value each."""
    return np.concatenate(
        [np.empty(0, np.float32)]
        + [
            np.full(round(seconds * CASES["rate"]), value, np.float32)
            for seconds, value in parts
        ]
    )


def run(pieces: np.ndarray) -> np.ndarray:
    """Pretend to be a model that finds a class the likelier the more there is of it."""
    return np.stack(
        [
            [(piece == value).mean() for value in CASES["values"]]
            for piece in pieces
            # the real one fails
            if CASES["rate"] <= len(piece) <= 10 * CASES["rate"]
        ]
    )


class TestRules(unittest.TestCase):
    def test_covers_everything(self) -> None:
        for case in CASES["pieces"]:
            with self.subTest(case["length"]):
                np.testing.assert_allclose(
                    sounds.find_pieces(case["length"]), case["starts"], atol=1e-6
                )

    def test_tells_how_loud_it_is(self) -> None:
        for case in CASES["loudness"]:
            with self.subTest(case["parts"]):
                self.assertAlmostEqual(
                    sounds.find_loudness(make_samples(case["parts"]), CASES["rate"]),
                    case["level"],
                    3,
                )

    def test_tells_what_can_be_heard_when(self) -> None:
        for case in CASES["recordings"]:
            with self.subTest(case["why"]):
                heard = sounds.listen(
                    run,
                    make_samples(case["parts"]),
                    CASES["rate"],
                    CASES["classes"],
                    case["limits"],
                )["sounds"]
                self.assertEqual(heard.keys(), case["sounds"].keys())

                for label, numbers in case["sounds"].items():
                    np.testing.assert_allclose(heard[label], numbers, atol=1e-5)


class FakeSession:
    """Hears a bark in everything that isn't silent."""

    def __init__(
        self, path: str, options: onnxruntime.SessionOptions, providers: list[str]
    ) -> None:
        assert path.endswith("sounds.onnx") and os.path.exists(path)
        # there's only a part of a core
        assert options.intra_op_num_threads == 1
        assert providers == ["CPUExecutionProvider"]
        self.pieces: list[np.ndarray] = []

    def get_inputs(self) -> list[Any]:
        entry = Mock()
        entry.name = "waveform"
        return [entry]

    def run(self, names: None, inputs: dict[str, np.ndarray]) -> list[np.ndarray]:
        pieces = inputs["waveform"]
        assert pieces.dtype == np.float32
        self.pieces.append(pieces)
        answers = np.zeros((len(pieces), 527), np.float32)
        answers[:, 75] = np.abs(pieces).max(axis=1) > 0.05
        return [answers]


class TestProgram(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(TemporaryDirectory())
        Path(self.directory, "sounds.json").write_text(
            '{"file": "sounds.onnx", "rate": 16000}'
        )
        Path(self.directory, "sounds.onnx").touch()
        self.enterContext(
            patch.object(sounds.onnxruntime, "InferenceSession", FakeSession)
        )
        self.print = self.enterContext(patch("builtins.print"))
        server = sounds.start(self.directory, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
        self.addCleanup(self.connection.close)

    def ask(self, method: str, path: str, body: bytes | None = None) -> tuple[int, Any]:
        self.connection.request(method, path, body)
        response = self.connection.getresponse()
        return response.status, json.loads(response.read())

    def record(self, level: float) -> Sound:
        path = os.path.join(self.directory, "recording.mp4")
        write_recording(path, make_noise(3, level))
        return read_sound(path)

    def pack(self, *recordings: Sound) -> bytes:
        return pack(
            "1",
            [
                Wanted(str(number), "front_door", 1.0, sound, {SoundEnum.bark: 0.3})
                for number, sound in enumerate(recordings)
            ],
        )

    def test_listens_to_everything_that_can_be_decoded(self) -> None:
        self.assertEqual(self.ask("GET", "/ready"), (200, {"gpu": ""}))
        loud, quiet = self.record(0.1), self.record(0.001)
        damaged = Sound(b"no sound", 16000, 1, 1)
        status, answer = self.ask("POST", "/sounds", self.pack(loud, damaged, quiet))
        self.assertEqual(status, 200)
        self.assertGreater(answer["took"], 0)
        first, second, third = answer["found"]
        self.assertIsNone(second)
        self.assertEqual(list(first["sounds"]), ["bark"])
        likelihood, start, end = first["sounds"]["bark"]
        self.assertEqual((likelihood, start), (1, 0))
        self.assertAlmostEqual(end, 3, delta=0.3)
        self.assertEqual(third["sounds"], {})

        for heard, sound in ((first, loud), (third, quiet)):
            samples = aac.decode(sound.data, 16000)
            self.assertAlmostEqual(
                heard["loudness"], sounds.find_loudness(samples, 16000), 5
            )

    def test_tells_nothing_about_what_it_gets(self) -> None:
        self.assertEqual(self.ask("POST", "/sounds", b"\4\0\0\0what")[0], 422)
        # only the kind of problem ends up in Modal's logs
        self.assertEqual(self.print.call_args.args[1], "JSONDecodeError")
        self.assertEqual(self.ask("POST", "/other", b"x")[0], 404)
        self.assertEqual(self.ask("GET", "/")[0], 404)
        self.assertEqual(self.ask("POST", "/sounds")[0], 413)


if __name__ == "__main__":
    unittest.main()
