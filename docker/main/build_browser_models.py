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

Usage: build_browser_models.py <dfine.onnx> <cpu_model_elastic.tflite> <output directory>
"""

import hashlib
import json
import os
import sys

import numpy as np
import onnx
import onnxruntime
from ai_edge_litert import schema_py_generated as schema
from onnxruntime.transformers.float16 import convert_float_to_float16

# the input size D-FINE was trained with
SIZE = 640

# how many values of each output browsers compare with
CHECK_SAMPLES = 48

# how far half precision may be off, relative to how much the values vary
MAX_DEVIATION = 0.02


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


def answers(path: str) -> dict[str, np.ndarray]:
    """What the model answers to the known picture.

    The values are sorted, because devices may put equally good results in another
    order.
    """
    session = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
    outputs = session.run(None, {session.get_inputs()[0].name: check_picture()})
    names = [output.name for output in session.get_outputs()]
    return {name: np.sort(values.ravel()) for name, values in zip(names, outputs)}


def samples(ordered: np.ndarray) -> list[float]:
    places = np.linspace(0, len(ordered) - 1, CHECK_SAMPLES).round().astype(int)
    return [round(float(value), 5) for value in ordered[places]]


def compare(expected: dict[str, np.ndarray], actual: dict[str, np.ndarray]) -> None:
    """Fail the build rather than ship a half precision model that is off."""
    for name, values in expected.items():
        spread = np.abs(values - values.mean()).mean()
        deviation = np.abs(values - actual[name]).mean() / spread
        print(f"half precision changes {name} by {deviation:.2%}")
        assert deviation <= MAX_DEVIATION, f"half precision changes {name} too much"


def file_id(*paths: str) -> str:
    digest = hashlib.md5()

    for path in paths:
        with open(path, "rb") as f:
            digest.update(f.read())

    return digest.hexdigest()[:12]


def build_gpu_model(source: str, directory: str) -> dict:
    full = os.path.join(directory, "gpu.onnx")
    half = os.path.join(directory, "gpu_half.onnx")
    model = simplify(source, full)
    onnx.save(convert_float_to_float16(model, keep_io_types=True), half)

    expected = answers(full)
    compare(expected, answers(half))

    return {
        "id": file_id(full, half),
        "file": os.path.basename(full),
        "half_file": os.path.basename(half),
        "size": SIZE,
        "check": {
            name: {"length": len(values), "samples": samples(values)}
            for name, values in expected.items()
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


def main(gpu_source: str, cpu_source: str, directory: str) -> None:
    os.makedirs(directory, exist_ok=True)
    manifest = {
        "gpu": build_gpu_model(gpu_source, directory),
        "cpu": describe_cpu_model(cpu_source),
    }

    with open(os.path.join(directory, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)


if __name__ == "__main__":
    main(*sys.argv[1:4])
