"""Prepare the models that browsers run.

With browser detection, the phone or computer that has the UI open runs the object
detection. It gets one of two models:

- With a GPU, D-FINE, which finds much more than the default CPU model. Quick GPUs get
  a stronger version of it (see export_dfine.py) and phones a light one, all of them as
  wide as the pictures of most cameras. Their input sizes are fixed, which turns three
  quarters of their steps into constants, some of which browsers couldn't run
  otherwise. GPUs that can calculate with half precision get a version for that.
- Without one, the elastic CPU model as it is. Browsers can't change the input size
  of a TFLite model though, so they have to write it into the file themselves.

The manifest tells how to use both, and the answers to a known picture. Browsers
compare their GPU's answers with those before they rely on it, since some drivers
calculate wrong results.

web/src/lib/browser-detection has the other side of all this.

Usage: build_browser_models.py <directory of export_dfine.py's models>
    <cpu_model_elastic.tflite> <photos directory> <output directory>
"""

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

import numpy as np
import onnx
import onnxruntime
from ai_edge_litert import schema_py_generated as schema
from onnx import helper, numpy_helper
from onnxruntime.transformers.float16 import (
    DEFAULT_OP_BLOCK_LIST,
    convert_float_to_float16,
)
from PIL import Image


class Version(NamedTuple):
    """One of the models for GPUs."""

    name: str
    # width and height of the input. D-FINE was trained with squares of 640 pixels, but
    # most of what they'd add to the picture of a camera is work
    size: tuple[int, int]
    # how much there is to calculate, in billions of operations. Browsers guess from
    # that how long another version would take
    work: float
    # How many of the objects that the strongest one finds in the size it was trained
    # with have to be found by this one. It may be less certain, and the photos show
    # many tiny ones
    min_found: float
    # How far browsers let a device be off with the known picture, relative to how much
    # the values vary (see gpuDetector.ts). Broken steps lead to 30% and more. The
    # strongest one wavers there, much more than with photos
    max_deviation: float = 0.1


# the strongest first
VERSIONS = (
    Version("m", (640, 384), 34, 0.9, max_deviation=0.2),
    Version("s", (640, 384), 15, 0.8),
    Version("n", (640, 384), 4.3, 0.65),
    Version("n", (512, 288), 2.6, 0.45),
)

# These calculate with full precision in the versions with half precision as well. They
# add up squares, which are too large for that in the stronger versions: a device that
# really does it finds nothing at all then. Most CPUs don't, so they wouldn't notice
FULL_PRECISION = [*DEFAULT_OP_BLOCK_LIST, "LayerNormalization"]

# to compare with
REFERENCE = ("m", (640, 640))

# how much a picture may be stretched to fill the input, the rest of which stays black.
# The photos that D-FINE was trained with were stretched as much (see gpuDetector.ts)
MAX_STRETCH = 4 / 3

# how many values of each output browsers compare with
CHECK_SAMPLES = 48

# how much of the allowed deviation half precision may need, which is up to a tenth on
# devices that really calculate with it. Photos tell whether that matters
MAX_HALF_SHARE = 0.75

# what counts as an object in a photo, and as the same one in another answer
MIN_SCORE = 0.5
MAX_SCORE_CHANGE = 0.1
MIN_OVERLAP = 0.8

# the photos show many people, vehicles and animals. A model that finds less than this
# in all of them together is broken, and so is one that disagrees on more than this
MIN_OBJECTS = 40
ENOUGH_OBJECTS = 100
MIN_AGREEMENT = 0.95

# Photos are narrower than the pictures of most cameras, and would be shrunk more
CAMERA_SHAPE = 16 / 9


def simplify(source: str, path: str, size: tuple[int, int]) -> onnx.ModelProto:
    """Precalculate everything that follows from the input size.

    Args:
        source: The model
        path: Where to save the result
        size: Width and height of the input
    """
    width, height = size
    model = onnx.load(source)
    shape = model.graph.input[0].type.tensor_type.shape

    for dimension, value in zip(shape.dim, (1, 3, height, width)):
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
    model = onnx.load(path)
    choose_on_gpu(model.graph)
    onnx.checker.check_model(model)
    onnx.save(model, path)
    return model


def choose_on_gpu(graph: onnx.GraphProto) -> None:
    """Pick the best guesses in a way that GPUs in browsers can do as well.

    The model repeats the place of each guess for all of its values first. Browsers do
    that on the CPU, so that both have to wait for each other in the middle of every
    look, and the GPU can't just repeat what it did for the last picture.
    """
    makers = {output: node for node in graph.node for output in node.output}
    flat = "flat_shape"
    graph.initializer.append(numpy_helper.from_array(np.array([-1], np.int64), flat))

    for node in [node for node in graph.node if node.op_type == "GatherElements"]:
        places = node.input[1]

        while makers[places].op_type in ("Tile", "Expand", "Unsqueeze"):
            places = makers[places].input[0]

        # otherwise, the numbers aren't the same for all values
        assert makers[places].op_type == "TopK", f"{node.name} chooses something else"
        flat_places = f"{node.name}_places"
        index = list(graph.node).index(node)
        graph.node.insert(
            index, helper.make_node("Reshape", [places, flat], [flat_places])
        )
        graph.node[index + 1].CopyFrom(
            helper.make_node(
                "Gather", [node.input[0], flat_places], node.output, node.name, axis=1
            )
        )

    outputs = {output.name for output in graph.output}

    while unused := [
        node
        for used in [outputs.union(*(node.input for node in graph.node))]
        for node in graph.node
        if used.isdisjoint(node.output)
    ]:
        for node in unused:
            graph.node.remove(node)


def check_picture(size: tuple[int, int]) -> np.ndarray:
    """The picture from gpuDetector.ts, as (1, 3, height, width) from 0 to 1."""
    width, height = size
    color, y, x = np.meshgrid(
        np.arange(3), np.arange(height), np.arange(width), indexing="ij"
    )
    # finer patterns make the strongest model waver, so that tiny differences change a lot
    x, y = x // 16, y // 16
    pattern = (x * (color + 2) * 37 + y * (5 - color) * 53) ^ (x * y * 11)
    return (pattern & 255)[np.newaxis].astype(np.float32) / 255


class Found(NamedTuple):
    label: int
    score: float
    # center x, center y, width and height, as shares of the picture
    box: np.ndarray


class Model:
    def __init__(self, path: str, size: tuple[int, int]) -> None:
        self.size = size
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

    def find(self, photo: Image.Image, min_score: float) -> list[Found]:
        """The objects in a photo, like decodeQueries() in decode.ts reads them."""
        picture, (width, height) = fit(photo, self.size)
        outputs = self.run(picture)
        scores = 1 / (1 + np.exp(-outputs["logits"][0].astype(np.float64)))
        labels = scores.argmax(axis=1)
        best = scores.max(axis=1)
        return [
            Found(
                int(labels[i]),
                float(best[i]),
                outputs["pred_boxes"][0][i] / (width, height, width, height),
            )
            for i in np.flatnonzero(best >= min_score)
        ]


def samples(ordered: np.ndarray) -> list[float]:
    places = np.linspace(0, len(ordered) - 1, CHECK_SAMPLES).round().astype(int)
    return [round(float(value), 5) for value in ordered[places]]


def deviation(expected: np.ndarray, actual: np.ndarray) -> float:
    """The average difference, relative to how much the values vary."""
    spread = np.abs(expected - expected.mean()).mean()
    return float(np.abs(expected - actual).mean() / spread)


def fit(
    photo: Image.Image, size: tuple[int, int]
) -> tuple[np.ndarray, tuple[float, float]]:
    """Put a photo into the input of a model.

    Returns:
        The input as (1, 3, height, width) from 0 to 1, and the shares of its width and
        height that the photo fills
    """
    width, height = size
    # how much wider the input is than the photo
    excess = width * photo.height / (height * photo.width)
    room = (
        round(width * min(1, MAX_STRETCH / excess)),
        round(height * min(1, MAX_STRETCH * excess)),
    )
    picture = np.zeros((height, width, 3), np.float32)
    # like the shader does it, without edges that are sharper than those of cameras
    picture[: room[1], : room[0]] = photo.resize(room, Image.Resampling.BILINEAR)
    return (
        picture.transpose(2, 0, 1)[np.newaxis] / 255,
        (room[0] / width, room[1] / height),
    )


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


def compare(
    full: Model, half: Model, photos: list[Image.Image], max_deviation: float
) -> None:
    """Fail the build rather than ship a model that is off."""
    picture = check_picture(full.size)
    expected = full.answers(picture)

    for name, values in half.answers(picture).items():
        change = deviation(expected[name], values)
        # for comparison, what a picture that hasn't arrived would lead to
        empty = deviation(expected[name], full.answers(picture * 0)[name])
        print(f"{name}: half precision {change:.2%} off, empty picture {empty:.2%}")
        assert change <= max_deviation * MAX_HALF_SHARE, (
            f"half precision changes {name} too much"
        )

    total = agreed = 0

    # CPUs are very slow with half precision, so only look at the busiest photos
    for photo in sorted(
        photos, key=lambda photo: len(full.find(photo, MIN_SCORE)), reverse=True
    ):
        if total >= ENOUGH_OBJECTS:
            break

        # objects that are just sure enough may not be for the other model
        answers = [
            model.find(photo, MIN_SCORE - MAX_SCORE_CHANGE) for model in (full, half)
        ]

        for found, others in (answers, answers[::-1]):
            objects = [item for item in found if item.score >= MIN_SCORE]
            total += len(objects)
            agreed += count_agreed(objects, others)

    print(f"half precision agrees on {agreed} of {total} objects")
    assert total >= MIN_OBJECTS, "the model finds nearly nothing"
    assert agreed >= total * MIN_AGREEMENT, "half precision finds other objects"


def measure(model: Model, reference: Model, photos: list[Image.Image]) -> float:
    """Tell how many of the objects that the reference finds a model finds as well."""
    total = seen = extra = 0

    for photo in photos:
        expected = reference.find(photo, MIN_SCORE)
        found = model.find(photo, MIN_SCORE - MAX_SCORE_CHANGE)
        total += len(expected)
        seen += sum(
            any(
                other.label == item.label and overlap(other.box, item.box) >= 0.5
                for other in found
            )
            for item in expected
        )
        extra += sum(
            item.score >= MIN_SCORE
            and not any(overlap(other.box, item.box) >= 0.5 for other in expected)
            for item in found
        )

    print(f"{model.size} finds {seen} of {total} objects, and {extra} others")
    assert total >= MIN_OBJECTS, "the model finds nearly nothing"
    return seen / total


def crop(photo: Image.Image) -> Image.Image:
    """Cut a photo to the shape that the pictures of cameras have."""
    width, height = photo.size
    new_width = min(width, round(height * CAMERA_SHAPE))
    new_height = min(height, round(width / CAMERA_SHAPE))
    left, top = (width - new_width) // 2, (height - new_height) // 2
    return photo.crop((left, top, left + new_width, top + new_height))


def file_id(*paths: str) -> str:
    digest = hashlib.md5()

    for path in paths:
        with open(path, "rb") as f:
            digest.update(f.read())

    return digest.hexdigest()[:12]


def source_of(models: str, name: str, size: tuple[int, int]) -> str:
    return os.path.join(models, f"{name}_{size[0]}x{size[1]}.onnx")


def build_gpu_model(models: str, photos: list[Image.Image], directory: str) -> dict:
    sizes = []
    files = []

    with tempfile.TemporaryDirectory() as other_directory:
        path = os.path.join(other_directory, "trained.onnx")
        simplify(source_of(models, *REFERENCE), path, REFERENCE[1])
        reference = Model(path, REFERENCE[1])

    for name, size, work, min_found, max_deviation in VERSIONS:
        width, height = size
        full = os.path.join(directory, f"gpu_{name}_{width}x{height}.onnx")
        half = os.path.join(directory, f"gpu_{name}_{width}x{height}_half.onnx")
        source = source_of(models, name, size)
        print(f"version {name}, {width}x{height}:")
        onnx.save(
            convert_float_to_float16(
                simplify(source, full, size),
                keep_io_types=True,
                op_block_list=FULL_PRECISION,
            ),
            half,
        )
        model = Model(full, size)
        compare(model, Model(half, size), photos, max_deviation)
        assert measure(model, reference, photos) >= min_found, "it misses too much"
        files += [full, half]
        sizes.append(
            {
                "file": os.path.basename(full),
                "half_file": os.path.basename(half),
                "width": width,
                "height": height,
                "work": work,
                "max_deviation": max_deviation,
                "check": {
                    output: {"length": len(values), "samples": samples(values)}
                    for output, values in model.answers(check_picture(size)).items()
                },
            }
        )

    return {"id": file_id(*files), "sizes": sizes}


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


def main(gpu_models: str, cpu_source: str, photos: str, directory: str) -> None:
    os.makedirs(directory, exist_ok=True)
    manifest = {
        "gpu": build_gpu_model(
            gpu_models,
            [
                crop(Image.open(path).convert("RGB"))
                for path in sorted(Path(photos).glob("*.jpg"))
            ],
            directory,
        ),
        "cpu": describe_cpu_model(cpu_source),
    }

    with open(os.path.join(directory, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)


if __name__ == "__main__":
    main(*sys.argv[1:5])
