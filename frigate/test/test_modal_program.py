"""Tests for the program that runs on the GPU at Modal, with a tiny model."""

import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import asdict
from typing import Any
from unittest.mock import Mock, patch

import cv2
import numpy as np

from frigate.model_library.kinds import understand
from frigate.model_library.onnx_file import read_outline
from frigate.test.fake_modal import library, program
from frigate.test.onnx_maker import make_model
from frigate.test.test_on_kaggle import pack

PROVIDER = "CPUExecutionProvider"


class FakeSession:
    """Sees the same in every picture, or nonsense."""

    number = 1.0
    providers = [PROVIDER]
    kind = "tensor(float16)"

    def __init__(self, path: str, providers: list[str]) -> None:
        with open(path) as file:
            self.number = float(file.read())

        self.batches: list[np.ndarray] = []

    def get_providers(self) -> list[str]:
        return self.providers

    def get_inputs(self) -> list[Any]:
        entry = Mock(type=self.kind)
        entry.name = "pixels"
        return [entry]

    def run(self, _: Any, inputs: dict[str, np.ndarray]) -> list[np.ndarray]:
        batch = inputs["pixels"]
        self.batches.append(batch)
        logits = np.full((len(batch), 300, 80), -9.0, batch.dtype)
        # the third kind of object is certain, the seventh isn't
        logits[:, 5, 2] = 3 * self.number
        logits[:, 6, 6] = 0
        boxes = np.tile(
            np.array([0.5, 0.5, 0.2, 0.4], batch.dtype), (len(batch), 300, 1)
        )
        return [logits, boxes]


class ProgramTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.add_model("model_fp16.onnx", "1")
        self.add_model("model.onnx", "1")

        for patcher in (
            patch.object(program.onnxruntime, "InferenceSession", FakeSession),
            patch("builtins.print"),
        ):
            self.print = patcher.start()
            self.addCleanup(patcher.stop)

    def add_model(self, name: str, number: str) -> None:
        with open(os.path.join(self.directory, name), "w") as file:
            file.write(number)

    def test_arranges_pictures_for_the_model(self) -> None:
        picture = np.random.default_rng(1).integers(0, 256, (640, 640, 3), np.uint8)

        for kind in (np.float16, np.float32):
            with self.subTest(kind):
                batch = program._to_input([picture, picture[::-1]], kind)

                # red comes first, and everything is from 0 to 1
                expected = picture[..., ::-1].transpose(2, 0, 1).astype(kind) / 255
                self.assertEqual((batch.dtype, batch.shape), (kind, (2, 3, 640, 640)))
                np.testing.assert_allclose(batch[0], expected, atol=1e-3)
                np.testing.assert_allclose(batch[1], expected[:, ::-1], atol=1e-3)

    def test_reads_the_best_first(self) -> None:
        logits = np.full((300, 80), -9.0, np.float32)
        logits[7, 3], logits[250, 79], logits[0, 0] = 1, 3, -1
        boxes = np.tile(np.array([0.5, 0.5, 0.2, 0.4], np.float32), (300, 1))
        boxes[250] = [0.2, 0.3, 0.2, 0.2]

        found = program._read(logits, boxes, 0.5)

        self.assertEqual(
            [(label, score) for label, score, *_ in found], [(79, 0.9526), (3, 0.7311)]
        )
        np.testing.assert_allclose(found[0][2:], [0.1, 0.2, 0.3, 0.4], atol=1e-6)
        # more than there's room for
        self.assertEqual(len(program._read(logits + 20, boxes, 0.5)), program.MAX_FOUND)

    def test_uses_the_exact_model_if_the_fast_one_fails(self) -> None:
        self.add_model("model_fp16.onnx", "nan")
        self.add_model("model.onnx", "2")
        detector = program.Detector(self.directory, PROVIDER)
        self.assertEqual(detector.session.number, 2)

    def test_never_runs_without_a_gpu(self) -> None:
        # Modal would bill it all the same
        with self.assertRaises(RuntimeError):
            program.Detector(self.directory, "CUDAExecutionProvider")

    def test_needs_a_model(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                program.Detector(directory, PROVIDER)

    def test_finds_objects(self) -> None:
        detector = program.Detector(self.directory, PROVIDER)
        blue = np.zeros((program.SIDE, program.SIDE, 3), np.uint8)
        blue[..., 0] = 255
        found = detector.find([blue] * 11, 0.6)
        self.assertEqual(len(found), 11)
        ((label, score, *box),) = found[10]
        self.assertEqual(label, 2)
        self.assertAlmostEqual(score, 0.9526, places=3)
        np.testing.assert_allclose(box, [0.4, 0.3, 0.6, 0.7], atol=0.001)
        self.assertEqual(len(detector.find([blue], 0.4)[0]), 2)

        first, second = detector.session.batches[1:3]
        self.assertEqual((len(first), len(second)), (8, 3))
        self.assertEqual(first.dtype, np.float16)
        # red, green and blue from 0 to 1
        self.assertEqual(first[0, :, 9, 9].tolist(), [0, 0, 1])

    def start(self) -> http.client.HTTPConnection:
        server = program.start(self.directory, PROVIDER, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port)
        self.addCleanup(connection.close)
        return connection

    def test_answers_requests(self) -> None:
        connection = self.start()
        picture = cv2.imencode(".jpg", np.zeros((320, 320, 3), np.uint8))[1].tobytes()

        def ask(method: str, path: str, body: bytes | None = None) -> tuple[int, Any]:
            connection.request(method, path, body)
            response = connection.getresponse()
            return response.status, json.loads(response.read())

        self.assertEqual(ask("GET", "/ready"), (200, {"gpu": program.find_gpu()}))
        # all of this uses the same connection
        socket = connection.sock
        status, answer = ask("POST", "/picture?min_score=0.6", picture)
        self.assertEqual((status, len(answer["found"])), (200, 1))
        self.assertGreater(answer["took"], 0)

        whole, part = (0.0, 0.0, 1.0, 1.0), (0.5, 0.0, 1.0, 0.5)
        package = pack(looks=[whole, part], broken=1)
        status, answer = ask("POST", "/package", package)
        self.assertEqual(status, 200)
        first, second, third = answer["found"]
        self.assertIsNone(second)
        self.assertEqual((len(first), len(third)), (2, 2))
        # places are those in the whole picture
        np.testing.assert_allclose(first[1][0][2:], [0.7, 0.15, 0.8, 0.35], atol=0.01)

        with patch.object(
            program.people, "look_at_somebody", return_value=[{}, None]
        ) as look:
            status, answer = ask("POST", "/people?label=4", b"portraits")

        self.assertEqual((status, answer["found"]), (200, [{}, None]))
        find, describer, *others = look.call_args.args
        self.assertEqual(len(find([np.zeros((640, 640, 3), np.uint8)], 0.6)), 1)
        self.assertEqual(describer.directory, self.directory)
        self.assertEqual(others, [b"portraits", 4])

        with patch.object(program.plates, "look_at_vehicle", return_value=None) as look:
            answer = ask("POST", "/plate?label=2&label=7", b"vehicle")

        self.assertEqual((answer[0], answer[1]["found"]), (200, None))
        find, reader, *others = look.call_args.args
        self.assertEqual(len(find([np.zeros((640, 640, 3), np.uint8)], 0.6)), 1)
        self.assertEqual(reader.directory, self.directory)
        self.assertEqual(others, [b"vehicle", [2, 7]])

        with patch.object(program.parcels, "look_at_visit", return_value=[]) as look:
            answer = ask("POST", "/changes", b"visit")

        self.assertEqual((answer[0], answer[1]["found"]), (200, []))
        judge, *others = look.call_args.args
        self.assertEqual(judge.describer.directory, self.directory)
        self.assertEqual(others, [b"visit"])

        with patch.object(
            program.pictures, "look_at_pictures", return_value=[None]
        ) as look:
            answer = ask("POST", "/pictures", b"small pictures")

        self.assertEqual((answer[0], answer[1]["found"]), (200, [None]))
        describer, *others = look.call_args.args
        # both need the same model, which is only loaded once
        self.assertIs(describer, judge.describer)
        self.assertEqual(others, [b"small pictures"])

        self.print.reset_mock()
        self.assertEqual(ask("POST", "/picture?min_score=0.6", b"what")[0], 422)
        self.assertEqual(ask("POST", "/picture", picture)[0], 422)
        # only the kind of problem ends up in Modal's logs
        self.assertEqual(
            [call.args[1] for call in self.print.call_args_list],
            ["ValueError", "KeyError"],
        )
        self.assertEqual(ask("POST", "/other", b"x")[0], 404)
        self.assertEqual(ask("GET", "/")[0], 404)
        self.assertIs(connection.sock, socket)
        self.assertEqual(ask("POST", "/picture")[0], 413)

    def test_answers_several_at_once(self) -> None:
        connection = self.start()
        address = (connection.host, connection.port)
        picture = cv2.imencode(".jpg", np.zeros((320, 320, 3), np.uint8))[1].tobytes()
        statuses = []

        def ask() -> None:
            own = http.client.HTTPConnection(*address)
            own.request("POST", "/picture?min_score=0.6", picture)
            statuses.append(own.getresponse().status)
            own.close()

        threads = [threading.Thread(target=ask) for _ in range(12)]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertEqual(statuses, [200] * 12)


class TestShelf(unittest.TestCase):
    """Real models, and really tiny ones."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        # sees something in the middle of the upper half
        rows = np.zeros((1, 6, 84), np.float32)
        rows[0, :, 7] = [32, 16, 16, 16, 0.9, 0.1]
        path = os.path.join(self.directory, "fire@1.onnx")

        with open(path, "wb") as file:
            file.write(
                make_model({"out": rows}, metadata={"names": "{0: 'fire', 1: 'smoke'}"})
            )

        spec = understand(read_outline(path), None, None, None)

        with open(os.path.join(self.directory, "fire@1.json"), "w") as text:
            json.dump({"spec": asdict(spec)}, text)

    def look(self, shelf: library.Shelf, name: str = "fire@1") -> Any:
        picture = np.zeros((100, 200, 3), np.uint8)
        body = cv2.imencode(".jpg", picture)[1].tobytes()
        end = time.monotonic() + 10

        while (found := shelf.look(name, body, 0.4)) is None:
            self.assertLess(time.monotonic(), end, "This takes too long")
            time.sleep(0.01)

        return found

    def test_looks(self) -> None:
        shelf = library.Shelf(self.directory, PROVIDER)
        self.assertEqual(shelf.models, {})
        found = self.look(shelf)
        np.testing.assert_allclose(found, [[0, 0.9, 0.375, 0.25, 0.625, 0.75]])

    def test_models_that_can_not_be_used(self) -> None:
        shelf = library.Shelf(self.directory, PROVIDER)

        with self.assertRaises(KeyError):
            self.look(shelf, "../fire@1")

        with open(os.path.join(self.directory, "fire@1.onnx"), "wb") as file:
            file.write(b"nothing")

        with self.assertRaises(Exception):
            self.look(shelf)

    def test_never_leaves_it_all_to_the_cpu(self) -> None:
        with self.assertRaises(RuntimeError):
            self.look(library.Shelf(self.directory, "CUDAExecutionProvider"))

        self.assertEqual(library.Shelf("/dev/null/models", PROVIDER).names, set())


if __name__ == "__main__":
    unittest.main()
