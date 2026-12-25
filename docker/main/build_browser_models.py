"""Prepare the models that browsers run.

With browser detection, the phone or computer that has the UI open runs the object
detection. It gets one of two models:

- With a GPU, D-FINE nano, which finds much more than the default CPU model. It is
  published as ONNX for any input size. Fixing the size turns three quarters of its
  steps into constants, some of which browsers couldn't run otherwise. GPUs that can
  calculate with half precision get a version for that.
- Without one, the elastic CPU model as it is. Browsers can't change the input size
  of a TFLite model though, so they have to write it into the file themselves.

The manifest tells how to use both, and the answers to a known picture. Browsers
compare their GPU's answers with those before they rely on it, since some drivers
calculate wrong results.

web/src/lib/browser-detection has the other side of all this.

Usage: build_browser_models.py <dfine.onnx> <cpu_model_elastic.tflite> <photos directory>
    <output directory>
"""

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import NamedTuple

import numpy as np
import onnx
import onnxruntime
from ai_edge_litert import schema_py_generated as schema
from onnxruntime.transformers.float16 import convert_float_to_float16
from PIL import Image

# the input size D-FINE was trained with
SIZE = 640

# how many values of each output browsers compare with
CHECK_SAMPLES = 48

# how far browsers let a device be off with the known picture, relative to how much
# the values vary (see gpuDetector.ts). Half precision must leave room for the rest
MAX_DEVIATION = 0.1

# what counts as an object in a photo, and as the same one in another answer
MIN_SCORE = 0.5
MAX_SCORE_CHANGE = 0.1
MIN_OVERLAP = 0.8

# the photos show many people, vehicles and animals. A model that finds less than this
# in all of them together is broken, and so is one that disagrees on more than this
MIN_OBJECTS = 40
MIN_AGREEMENT = 0.95


def simplify(source: str, path: str) -> onnx.ModelProto:
    """Fix the input size and precalculate everything that follows from it."""
    model = onnx.load(source)
    shape = model.graph.input[0].type.tensor_type.shape

    for dimension, value in zip(shape.dim, (1, 3, SIZE, SIZE)):
        dimension.dim_value = value

    options = onnxruntime.SessionOptions()
    # anything beyond this level is meant for the CPU it happens on
    options.graph_optimization_level = (
        onnxruntime.GraphOptimizationLevel.ORT_ENABLE_BASIC
    )
    options.optimized_model_filepath = path
    onnxruntime.InferenceSession(
        model.SerializeToString(), options, providers=["CPUExecutionProvider"]
    )
    return onnx.load(path)


def check_picture() -> np.ndarray:
    """The picture from gpuDetector.ts, as (1, 3, height, width) from 0 to 1."""
    color, y, x = np.meshgrid(
        np.arange(3), np.arange(SIZE), np.arange(SIZE), indexing="ij"
    )
    pattern = (x * (color + 2) * 3 + y * (5 - color)) ^ ((x * y) >> (3 + color))
    return (pattern & 255)[np.newaxis].astype(np.float32) / 255


class Found(NamedTuple):
    label: int
    score: float
    # center x, center y, width and height, as shares of the picture
    box: np.ndarray


class Model:
    def __init__(self, path: str) -> None:
        self.session = onnxruntime.InferenceSession(
            path, providers=["CPUExecutionProvider"]
        )

    def run(self, picture: np.ndarray) -> dict[str, np.ndarray]:
        outputs = self.session.run(None, {self.session.get_inputs()[0].name: picture})
        names = [output.name for output in self.session.get_outputs()]
        return dict(zip(names, outputs))

    def answers(self, picture: np.ndarray) -> dict[str, np.ndarray]:
        """All values that come out.

        They are sorted, because devices may put equally good results in another order.
        """
        return {
            name: np.sort(values.ravel()) for name, values in self.run(picture).items()
        }

    def find(self, picture: np.ndarray, min_score: float) -> list[Found]:
        """The objects in a picture, like decodeQueries() in decode.ts reads them."""
        outputs = self.run(picture)
        scores = 1 / (1 + np.exp(-outputs["logits"][0].astype(np.float64)))
        labels = scores.argmax(axis=1)
        best = scores.max(axis=1)
        return [
            Found(int(labels[i]), float(best[i]), outputs["pred_boxes"][0][i])
            for i in np.flatnonzero(best >= min_score)
        ]


def samples(ordered: np.ndarray) -> list[float]:
    places = np.linspace(0, len(ordered) - 1, CHECK_SAMPLES).round().astype(int)
    return [round(float(value), 5) for value in ordered[places]]


def deviation(expected: np.ndarray, actual: np.ndarray) -> float:
    """The average difference, relative to how much the values vary."""
    spread = np.abs(expected - expected.mean()).mean()
    return float(np.abs(expected - actual).mean() / spread)


def load_photo(path: Path) -> np.ndarray:
    """A photo in the form that models take, as (1, 3, height, width) from 0 to 1."""
    photo = Image.open(path).convert("RGB").resize((SIZE, SIZE))
    return np.asarray(photo, np.float32).transpose(2, 0, 1)[np.newaxis] / 255


def overlap(a: np.ndarray, b: np.ndarray) -> float:
    """Intersection over union."""
    start = np.maximum(a[:2] - a[2:] / 2, b[:2] - b[2:] / 2)
    end = np.minimum(a[:2] + a[2:] / 2, b[:2] + b[2:] / 2)
    shared = np.prod(np.maximum(0, end - start))
    return float(shared / (np.prod(a[2:]) + np.prod(b[2:]) - shared))


def count_agreed(found: list[Found], others: list[Found]) -> int:
    """How many of the objects are also among the others."""
    return sum(
        any(
            other.label == item.label
            and abs(other.score - item.score) <= MAX_SCORE_CHANGE
            and overlap(other.box, item.box) >= MIN_OVERLAP
            for other in others
        )
        for item in found
    )


def compare(full: Model, half: Model, photos: list[Path]) -> None:
    """Fail the build rather than ship a model that is off."""
    picture = check_picture()
    expected = full.answers(picture)

    for name, values in half.answers(picture).items():
        change = deviation(expected[name], values)
        # for comparison, what a picture that hasn't arrived would lead to
        empty = deviation(expected[name], full.answers(picture * 0)[name])
        print(f"{name}: half precision {change:.2%} off, empty picture {empty:.2%}")
        assert change <= MAX_DEVIATION / 2, f"half precision changes {name} too much"

    total = agreed = 0

    for path in photos:
        photo = load_photo(path)
        # objects that are just sure enough may not be for the other model
        answers = [
            model.find(photo, MIN_SCORE - MAX_SCORE_CHANGE) for model in (full, half)
        ]

        for found, others in (answers, answers[::-1]):
            objects = [item for item in found if item.score >= MIN_SCORE]
            total += len(objects)
            agreed += count_agreed(objects, others)

        sure = sorted(
            (item for item in answers[0] if item.score >= MIN_SCORE),
            key=lambda item: -item.score,
        )
        print(f"{path.name}: {[(item.label, round(item.score, 2)) for item in sure]}")

    print(f"half precision agrees on {agreed} of {total} objects")
    assert total >= MIN_OBJECTS * 2, "the model finds nearly nothing"
    assert agreed >= total * MIN_AGREEMENT, "half precision finds other objects"


def file_id(*paths: str) -> str:
    digest = hashlib.md5()

    for path in paths:
        with open(path, "rb") as f:
            digest.update(f.read())

    return digest.hexdigest()[:12]


def build_gpu_model(source: str, photos: list[Path], directory: str) -> dict:
    full = os.path.join(directory, "gpu.onnx")
    half = os.path.join(directory, "gpu_half.onnx")
    onnx.save(
        convert_float_to_float16(simplify(source, full), keep_io_types=True), half
    )
    compare(Model(full), Model(half), photos)

    return {
        "id": file_id(full, half),
        "file": os.path.basename(full),
        "half_file": os.path.basename(half),
        "size": SIZE,
        "check": {
            name: {"length": len(values), "samples": samples(values)}
            for name, values in Model(full).answers(check_picture()).items()
        },
    }


def describe_cpu_model(path: str) -> dict:
    """Where the CPU model's file has its shapes, and how to read its outputs."""
    with open(path, "rb") as f:
        graph = schema.Model.GetRootAs(f.read(), 0).Subgraphs(0)

    def describe(index: int) -> dict:
        tensor = graph.Tensors(index)
        # the flatbuffers API has no public way to ask where a value is
        field = tensor._tab.Offset(4)
        description = {"shape_offset": tensor._tab.Vector(field)}
        quantization = tensor.Quantization()
        description["scale"] = float(quantization.Scale(0))
        description["zero"] = int(quantization.ZeroPoint(0))
        return description

    return {
        "id": file_id(path),
        "file": "cpu.tflite",
        "input": describe(graph.Inputs(0)),
        "boxes": describe(graph.Outputs(0)),
        "scores": describe(graph.Outputs(1)),
        "classes": int(graph.Tensors(graph.Outputs(1)).Shape(2)),
    }


def main(gpu_source: str, cpu_source: str, photos: str, directory: str) -> None:
    os.makedirs(directory, exist_ok=True)
    manifest = {
        "gpu": build_gpu_model(
            gpu_source, sorted(Path(photos).glob("*.jpg")), directory
        ),
        "cpu": describe_cpu_model(cpu_source),
    }

    with open(os.path.join(directory, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)


if __name__ == "__main__":
    main(*sys.argv[1:5])
