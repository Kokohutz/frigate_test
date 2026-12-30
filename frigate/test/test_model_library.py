"""Tests for models from the internet, from the file to what they're used for."""

import json
import os
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
from pydantic import ValidationError

from frigate.config import FrigateConfig
from frigate.model_library import decode
from frigate.model_library.hubs import HubError, HubName, Problem
from frigate.model_library.hubs.base import (
    Companions,
    Format,
    FoundModel,
    Hub,
    ModelDetails,
    ModelFile,
    Progress,
)
from frigate.model_library.kinds import (
    Family,
    Misfit,
    Unusable,
    find_side,
    to_label,
    understand,
)
from frigate.model_library.library import Job, JobError, ModelLibrary, Step, Trouble
from frigate.model_library.onnx_file import BrokenFile, read_outline
from frigate.model_library.store import ModelStore
from frigate.test.onnx_maker import make_model

NAMES = {"names": "{0: 'Fire', 1: 'Smoke'}"}
# also read by web/e2e/specs/model-library-decode.spec.ts
LOOKS_FILE = Path(__file__).parent / "fixtures" / "library_looks.json"


def zeros(*shape: int) -> np.ndarray:
    return np.zeros(shape, np.float32)


class FileTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def write(self, content: bytes, name: str = "model.onnx") -> Path:
        path = self.directory / name
        path.write_bytes(content)
        return path


class TestKinds(FileTest):
    def understand(
        self,
        outputs: dict[str, np.ndarray],
        config: dict[str, Any] | None = None,
        preprocessor: dict[str, Any] | None = None,
        names: list[str] | None = None,
        **options: Any,
    ) -> Any:
        path = self.write(make_model(outputs, **options))
        return understand(read_outline(path), config, preprocessor, names)

    def test_reads_what_the_file_says(self) -> None:
        model = make_model({"out": zeros(1, 6, 84)}, (1, 3, "h", None), NAMES)
        outline = read_outline(self.write(model))
        (port,) = outline.inputs
        self.assertEqual((port.name, port.shape), ("images", (1, 3, None, None)))
        self.assertEqual(outline.outputs[0].shape, (1, 6, 84))
        self.assertEqual(outline.metadata, NAMES)

    def test_broken_files(self) -> None:
        model = make_model({"out": zeros(1, 6, 84)})

        for content in (b"", b"<!doctype html>", model[:-40], os.urandom(500)):
            with self.subTest(content[:10]), self.assertRaises(BrokenFile):
                read_outline(self.write(content))

    def test_recognizes_the_families(self) -> None:
        for shape, metadata, family in (
            ((1, 6, 84), {}, Family.YOLO),
            ((1, 252, 7), {}, Family.YOLO_V5),
            ((1, 300, 6), {"end2end": "True"}, Family.FINISHED),
            ((1, 300, 6), {"head": "RTDETRDecoder"}, Family.FINISHED_QUERIES),
        ):
            with self.subTest(family):
                spec = self.understand(
                    {"out": zeros(*shape)}, metadata=NAMES | metadata
                )
                self.assertEqual(spec.family, family)
                self.assertEqual(spec.labels, {0: "Fire", 1: "Smoke"})
                self.assertEqual((spec.width, spec.height), (64, 64))

    def test_recognizes_transformers(self) -> None:
        outputs = {"logits": zeros(1, 20, 3), "pred_boxes": zeros(1, 20, 4)}
        config = {"model_type": "d_fine", "id2label": {"0": "a", "1": "b", "2": "c"}}
        spec = self.understand(outputs, config, {"do_normalize": False})
        self.assertEqual((spec.family, spec.max_stretch), (Family.QUERIES, 0))
        self.assertEqual(spec.mean, [0, 0, 0])

        config["model_type"] = "detr"
        config["id2label"] = {"0": "a", "1": "b"}
        spec = self.understand(outputs, config, {"do_normalize": True})
        self.assertEqual((spec.family, spec.max_stretch), (Family.QUERIES_SOFTMAX, 1))
        # the third one stands for nothing
        self.assertEqual(spec.labels, {0: "a", 1: "b"})
        self.assertAlmostEqual(spec.mean[0], 0.485)

    def test_names_come_from_wherever_they_are(self) -> None:
        outputs = {"out": zeros(1, 6, 84)}
        spec = self.understand(outputs, names=["cat", "dog"])
        self.assertEqual((spec.labels, spec.is_named), ({0: "cat", 1: "dog"}, True))
        spec = self.understand(outputs)
        self.assertEqual((len(spec.labels), spec.is_named), (2, False))

    def test_tells_why_a_model_does_not_fit(self) -> None:
        grid = {"out": zeros(1, 6, 84)}

        for reason, outputs, options in (
            (
                Misfit.CLASSIFIES,
                {"out": zeros(1, 9)},
                {"metadata": {"task": "classify"}},
            ),
            (Misfit.OTHER_TASK, grid, {"metadata": {"task": "obb"}}),
            (Misfit.OPERATORS, grid, {"domain": "some.company"}),
            (Misfit.INPUT, grid, {"input_shape": (1, 64, 64, 3)}),
            (Misfit.INPUT, grid, {"input_shape": (4, 3, 64, 64)}),
            # half precision
            (Misfit.INPUT, grid, {"kind": 10}),
            (Misfit.OUTPUT, {"out": zeros(1, 3, 8, 8)}, {}),
        ):
            with self.subTest(reason, **options):
                with self.assertRaises(Unusable) as caught:
                    self.understand(outputs, **options)

                self.assertEqual(caught.exception.reason, reason)

    def test_labels_fit_into_addresses(self) -> None:
        for name, label in (
            ("Fire", "fire"),
            ("Hard Hat / helmet", "hard_hat_helmet"),
            ("  no-vest ", "no-vest"),
            ("a very long name for a small thing", "a_very_long_name_for"),
            ("Löwe", "löwe"),
            ("???", ""),
        ):
            self.assertEqual(to_label(name), label)

    def test_size_for_converting(self) -> None:
        self.assertEqual(find_side({}), 640)
        self.assertEqual(find_side({"size": {"height": 500, "width": 700}}), 704)
        self.assertEqual(find_side({"size": {"height": 1600, "width": 1600}}), 1024)
        self.assertEqual(find_side({"size": {"shortest_edge": 800}}), 640)


class TestDecode(unittest.TestCase):
    SPEC = {
        "width": 100,
        "height": 100,
        "mean": [0, 0, 0],
        "deviation": [1, 1, 1],
        "max_stretch": 1.0,
        "scores": "out",
        "boxes": "out",
        "labels": {"0": "a", "1": "b"},
    }

    def test_same_results_as_in_the_browser(self) -> None:
        for case in json.loads(LOOKS_FILE.read_text()):
            with self.subTest(case["spec"]["family"], picture=case["picture"]):
                spec = case["spec"]
                size = case["picture"]
                room = decode.find_room(spec, size["width"], size["height"])
                self.assertEqual(list(room), case["room"])
                values = {
                    name: np.array(output["values"], np.float32).reshape(output["dims"])
                    for name, output in case["outputs"].items()
                }
                found = decode.decode(
                    spec,
                    values,
                    case["min_score"],
                    (room[0] / spec["width"], room[1] / spec["height"]),
                )
                np.testing.assert_allclose(found, case["found"], atol=2e-4)

    def test_only_one_box_for_each_thing(self) -> None:
        rows = [
            # the center and size, and the scores of two labels
            [50, 50, 20, 40, 0.9, 0.1],
            [51, 50, 20, 40, 0.8, 0.1],
            [50, 50, 20, 40, 0.1, 0.7],
            [20, 20, 10, 10, 0.3, 0.2],
            [np.nan, 20, 10, 10, 0.9, 0.2],
        ]
        spec = self.SPEC | {"family": "yolo"}
        values = {"out": np.array(rows, np.float32).T[None]}
        found = decode.decode(spec, values, 0.4)
        self.assertEqual([number for number, *_ in found], [0, 1])
        np.testing.assert_allclose(found[0], [0, 0.9, 0.4, 0.3, 0.6, 0.7], atol=1e-6)

    def test_boxes_are_shares_of_the_picture(self) -> None:
        # the picture only fills the upper half
        rows = np.array([[0, 0, 100, 50, 0.9, 1]], np.float32)
        spec = self.SPEC | {"family": "finished"}
        found = decode.decode(spec, {"out": rows[None]}, 0.4, (1.0, 0.5))
        np.testing.assert_allclose(found, [[1, 0.9, 0, 0, 1, 1]], atol=1e-6)

    def test_prepares_pictures(self) -> None:
        picture = np.full((50, 100, 3), (0, 0, 255), np.uint8)
        spec = self.SPEC | {"family": "yolo", "mean": [0.5, 0, 0]}
        values, room = decode.prepare(spec, picture)
        self.assertEqual((values.shape, room), ((1, 3, 100, 100), (1.0, 0.5)))
        # red goes first
        np.testing.assert_allclose(values[0, :, 10, 10], [0.5, 0, 0])
        np.testing.assert_allclose(values[0, 1, 90, 10], 114 / 255, rtol=1e-6)


class FakeHub(Hub):
    """A site with a few models."""

    name = HubName.HUGGING_FACE
    content = make_model({"out": zeros(1, 6, 84)}, metadata=NAMES)
    problem: Problem | None = None
    # called before the second half of a file arrives
    on_half: Callable[[], None] = staticmethod(lambda: None)

    def search(self, words: str, page: int) -> tuple[list[FoundModel], bool]:
        return [], False

    def describe(self, id: str) -> ModelDetails:
        if self.problem is not None:
            raise HubError(self.problem, "No")

        return ModelDetails(
            FoundModel(self.name, id, "Fire & Smoke", "me", "https://x", "mit"),
            [
                ModelFile("best.onnx", Format.ONNX, len(self.content)),
                ModelFile("best.pt", Format.PYTORCH, 100),
                ModelFile("model.safetensors", Format.TRANSFORMERS, 100),
            ],
            revision="abc",
        )

    def get_file(
        self, details: ModelDetails, file: ModelFile, target: Path, progress: Progress
    ) -> None:
        half = len(self.content) // 2
        progress(half, len(self.content))
        self.on_half()
        progress(len(self.content), len(self.content))
        target.write_bytes(self.content)

    def get_companions(self, details: ModelDetails, file: ModelFile) -> Companions:
        return Companions({"model_type": "detr"}, {"size": {"shortest_edge": 512}})


class FakeConverter:
    """Has the result already."""

    def __init__(self) -> None:
        self.trouble: Trouble | None = None
        self.result: bytes | None = FakeHub.content
        self.jobs: list[dict[str, Any]] = []

    def find_trouble(self) -> Trouble | None:
        return self.trouble

    def convert(
        self, source: Path, results: Path, may_go_on: Callable[[], bool]
    ) -> None:
        job = json.loads((source / "job.json").read_text())
        self.jobs.append(job | {"files": sorted(os.listdir(source))})

        if self.result is None:
            raise JobError(Trouble.CONVERSION, "It's not a model")

        (results / "model.onnx").write_bytes(self.result)


def make_config(**library: Any) -> FrigateConfig:
    return FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "model_library": library,
            "cameras": {
                name: {
                    "ffmpeg": {
                        "inputs": [{"path": "rtsp://10.0.0.1/1", "roles": ["detect"]}]
                    },
                    "detect": {"width": 1280, "height": 720},
                }
                for name in ("yard", "door")
            },
        }
    )


class LibraryTest(FileTest):
    def setUp(self) -> None:
        super().setUp()
        self.config = make_config()
        self.converter = FakeConverter()
        self.library = self.open_library()
        self.addCleanup(lambda: self.library.close())

        for name, value in (("problem", None), ("on_half", staticmethod(lambda: None))):
            patcher = patch.object(FakeHub, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        patcher = patch(
            "frigate.model_library.library.open_hub", lambda name, login: FakeHub(login)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def open_library(self) -> ModelLibrary:
        return ModelLibrary(
            lambda: self.config,
            self.converter,
            ModelStore(str(self.directory / "library")),
        )

    def finish(self, job: Job) -> Job:
        end = time.monotonic() + 10

        while not job.is_over:
            self.assertLess(time.monotonic(), end, "This takes too long")
            time.sleep(0.005)

        return job

    def download(self, file: str = "best.onnx") -> Job:
        return self.finish(
            self.library.download(HubName.HUGGING_FACE, "me/fire-smoke", file)
        )

    def files(self) -> list[str]:
        return sorted(os.listdir(self.directory / "library"))


class TestDownloads(LibraryTest):
    def test_downloads_a_model(self) -> None:
        job = self.download()
        self.assertEqual((job.step, job.problem), (Step.DONE, None), job.detail)
        self.assertEqual((job.done, job.total), (len(FakeHub.content),) * 2)
        model = self.library.store.get("fire_smoke")
        self.assertIsNotNone(model)
        self.assertEqual(model.license, "mit")
        self.assertEqual(model.spec["labels"], {"0": "Fire", "1": "Smoke"})
        self.assertFalse(model.is_converted)
        self.assertEqual(self.files(), ["fire_smoke"])
        # it's still there after a restart
        self.assertEqual(self.open_library().store.list(), [model])

    def test_second_one_with_the_same_name(self) -> None:
        self.download()
        self.assertEqual(self.download().model, "fire_smoke-2")
        self.assertEqual(self.files(), ["fire_smoke", "fire_smoke-2"])

    def test_converts_if_necessary(self) -> None:
        self.assertEqual(self.download("best.pt").step, Step.DONE)
        self.assertEqual(self.download("model.safetensors").step, Step.DONE)
        first, second = self.converter.jobs
        self.assertEqual(first["format"], "pytorch")
        self.assertEqual(first["files"], ["job.json", "model.pt"])
        self.assertEqual((second["format"], second["side"]), ("transformers", 512))
        self.assertEqual(
            second["files"], ["config.json", "job.json", "model.safetensors"]
        )
        self.assertTrue(self.library.store.get("fire_smoke").is_converted)

    def test_never_opens_what_it_can_not_convert(self) -> None:
        self.converter.trouble = Trouble.NO_CONVERTER
        job = self.download("best.pt")
        self.assertEqual(job.problem, Trouble.NO_CONVERTER)
        self.assertEqual((job.done, self.converter.jobs), (0, []))

    def test_tells_what_went_wrong(self) -> None:
        def fail(problem: str, file: str = "best.onnx") -> None:
            job = self.download(file)
            self.assertEqual((job.step, job.problem), (Step.FAILED, problem))
            self.assertEqual(self.files(), [])

        self.library.store.directory.mkdir()

        with patch.object(FakeHub, "problem", Problem.LOGIN):
            fail("login")

        with patch.object(FakeHub, "content", b"<html>"):
            fail("broken")

        with patch.object(
            FakeHub, "content", make_model({"o": zeros(1, 6, 84)}, domain="x")
        ):
            fail("operators")

        with patch("frigate.model_library.library.MIN_FREE_SPACE", 10**18):
            fail("disk_full")

        self.converter.result = None
        fail("conversion", "best.pt")
        fail("unknown", "gone.onnx")

        self.config = make_config()
        self.config.local_mode = True
        fail("local_mode")

    def test_can_be_cancelled(self) -> None:
        jobs: list[Job] = []
        cancel = lambda: self.library.cancel(self.library.jobs[-1].id)  # noqa: E731

        with patch.object(FakeHub, "on_half", staticmethod(cancel)):
            jobs.append(self.download())

        self.assertEqual(jobs[0].problem, Trouble.CANCELLED)
        self.assertEqual(self.files(), [])
        # forgets about it
        self.assertTrue(self.library.cancel(jobs[0].id))
        self.assertEqual(self.library.describe_jobs(), [])
        self.assertFalse(self.library.cancel(jobs[0].id))

    def test_no_id_is_a_number(self) -> None:
        # it would mean the position in a list where settings are saved
        for title, id in (("2024", "model_2024"), ("9" * 60, "model_" + "9" * 30)):
            self.assertEqual(self.library.store._find_id(title), id)

    def test_takes_uploads(self) -> None:
        path = self.write(FakeHub.content, "upload")
        job = self.finish(self.library.upload(path, "My Model.onnx"))
        self.assertEqual((job.step, job.model), (Step.DONE, "my_model"), job.detail)
        self.assertFalse(path.exists())
        self.assertEqual(self.library.store.get("my_model").source, "upload")

    def test_removes_leftovers(self) -> None:
        self.download()
        store = self.library.store
        (store.directory / ".work-abc").mkdir()
        (store.directory / ".work-upload-x").write_text("")
        (store.directory / "broken").mkdir()
        (store.directory / "broken" / "model.json").write_text("{}")
        store.models = None

        with self.assertLogs("frigate.model_library.store", "WARNING"):
            self.assertEqual(len(store.list()), 1)

        store.clean_up()
        self.assertEqual(self.files(), ["broken", "fire_smoke"])
        self.assertTrue(store.remove("fire_smoke"))
        self.assertFalse(store.remove("../library"))
        self.assertEqual(self.files(), ["broken"])


class TestLending(LibraryTest):
    def test_lends_models_to_the_cameras_that_use_them(self) -> None:
        self.assertEqual(self.library.models_for("yard"), [])
        self.download()
        self.assertEqual(self.library.models_for("yard"), [])
        use = {
            "things": [
                {"number": 0, "label": "fire"},
                {"number": 1, "label": "person"},
            ],
            "cameras": ["yard"],
        }
        self.config = make_config(models={"fire_smoke": use, "gone": use})
        (model,) = self.library.models_for("yard")
        # people are found without it
        self.assertEqual((model.id, model.labels), ("fire_smoke", {0: "fire"}))
        self.assertEqual(self.library.models_for("door"), [])
        self.assertIs(self.library.models_for("yard")[0], model)

        ((key, place),) = self.library.find_used().items()
        self.assertEqual(key, model.key)
        self.assertTrue((place / "model.onnx").exists())

        self.library.store.remove("fire_smoke")
        self.assertEqual(self.library.models_for("yard"), [])


class TestConfig(unittest.TestCase):
    MODEL = {
        "things": [{"number": 0, "label": "fire"}, {"number": 3, "label": "person"}],
        "min_score": 0.4,
    }

    def test_cameras_track_what_it_finds(self) -> None:
        config = make_config(models={"fire": self.MODEL | {"cameras": ["yard"]}})
        yard, door = config.cameras["yard"], config.cameras["door"]
        self.assertEqual(yard.objects.track, ["person", "fire"])
        self.assertEqual(door.objects.track, ["person"])
        fire = yard.objects.filters["fire"]
        self.assertEqual((fire.min_score, fire.threshold), (0.4, 0.4))
        self.assertIn("fire", yard.review.alerts.labels)
        self.assertNotIn("fire", door.review.alerts.labels)
        self.assertIn("fire", config.all_labels)
        # nothing changes for what is known anyway
        self.assertEqual(yard.objects.filters["person"].threshold, 0.7)

    def test_without_alerts_or_turned_off(self) -> None:
        config = make_config(models={"fire": self.MODEL | {"alerts": False}})
        self.assertIn("fire", config.cameras["door"].objects.track)
        self.assertNotIn("fire", config.cameras["door"].review.alerts.labels)
        config = make_config(models={"fire": self.MODEL | {"enabled": False}})
        self.assertNotIn("fire", config.cameras["door"].objects.track)

    def test_refuses_what_can_not_be_used(self) -> None:
        for models in (
            {"X y": {}},
            {"a": {"things": [{"number": 0, "label": "a/b"}]}},
            {"../a": {}},
        ):
            with self.subTest(models), self.assertRaises(ValidationError):
                make_config(models=models)


if __name__ == "__main__":
    unittest.main()
