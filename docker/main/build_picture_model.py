"""Prepare the model that tells what's in a picture.

It's the part of SigLIP 2 for pictures (base, for pictures of 256 x 256 pixels in patches
of 32, https://huggingface.co/google/siglip2-base-patch32-256, Apache License 2.0). It
turns a picture into 768 numbers, and its other part does the same with words. The better
words fit to a picture, the more alike their numbers are. Viewing devices and Modal use
it, but never the server.

Pictures fill the square with their longer side, the rest of it is gray. Their values are
from -1 to 1, the red ones first. The length of the numbers is always 1.

Nobody has published it in a format that is small, exact, and quick in a browser. So this
builds the model anew out of its weights, each of which takes up a single byte. Runtimes
calculate with these bytes. Otherwise, the model would take up 4 times the memory.

Only the weights for pictures are needed, which are the last quarter of the file. So that
nobody has to download the rest of it, this takes its two ends.

picture_words.json has the numbers of the words that tell parcels and bags from everything
else, as the original model has calculated them, and what it says about the picture that
make_example() draws.

Usage: build_picture_model.py <start of the file> <end of the file> <words> <directory>
"""

import base64
import hashlib
import json
import struct
import sys
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime
from onnx import TensorProto, helper, numpy_helper

# What the model says can only be compared with what the same one has said. So this has to
# change together with what the numbers mean, but not with every new file
KIND = "siglip2-base-32-1"

SIDE = 256
PATCH = 32
NUMBERS = 768
HEADS = 12
LAYERS = 12
# so many weights share the same scale
BLOCK = 128
# how alike the numbers of the small model and of the original one have to be
MIN_LIKENESS = 0.98


class Weights:
    """Reads the weights out of both ends of a safetensors file."""

    def __init__(self, start: bytes, end: bytes) -> None:
        size = struct.unpack("<Q", start[:8])[0]
        self.tensors: dict[str, Any] = json.loads(start[8 : 8 + size])
        self.end = end
        # where the end starts
        total = max(
            tensor["data_offsets"][1]
            for name, tensor in self.tensors.items()
            if name != "__metadata__"
        )
        self.skipped = total - len(end)

    def read(self, name: str) -> np.ndarray:
        tensor = self.tensors[name]
        first, last = (offset - self.skipped for offset in tensor["data_offsets"])

        if tensor["dtype"] != "F32" or first < 0:
            raise ValueError(f"{name} isn't there")

        return np.frombuffer(self.end[first:last], np.float32).reshape(tensor["shape"])


class Builder:
    """Collects the steps of a model."""

    def __init__(self, weights: Weights) -> None:
        self.weights = weights
        self.nodes: list[onnx.NodeProto] = []
        self.constants: dict[str, onnx.TensorProto] = {}

    def keep(self, name: str, value: np.ndarray) -> str:
        """Add a value that's always the same."""
        if name not in self.constants:
            self.constants[name] = numpy_helper.from_array(
                np.ascontiguousarray(value), name
            )

        return name

    def add(self, kind: str, *inputs: str, domain: str = "", **options: Any) -> str:
        """Add a step, and return the name of its result."""
        name = f"{kind.lower()}_{len(self.nodes)}"
        self.nodes.append(
            helper.make_node(kind, inputs, [name], name, domain=domain, **options)
        )
        return name

    def restore(self, name: str, weight: np.ndarray) -> str:
        """Add weights as bytes that a runtime turns into the original ones."""
        scales = np.abs(weight).max(axis=(1, 2, 3)) / 127
        stored = np.rint(weight / scales[:, None, None, None]).astype(np.int8)
        return self.add(
            "DequantizeLinear",
            self.keep(name, stored),
            self.keep(f"{name}.scales", scales),
            axis=0,
        )

    def multiply(self, x: str, name: str, weight: np.ndarray, bias: np.ndarray) -> str:
        """Multiply with a matrix of bytes, and add something."""
        outputs, inputs = weight.shape
        blocks = weight.reshape(outputs, inputs // BLOCK, BLOCK)
        scales = np.maximum(np.abs(blocks).max(axis=2), 1e-12) / 127
        # 128 stands for 0
        stored = np.rint(blocks / scales[..., None]).clip(-127, 127) + 128
        product = self.add(
            "MatMulNBits",
            x,
            self.keep(f"{name}.weight", stored.astype(np.uint8)),
            self.keep(f"{name}.scales", scales.astype(np.float32).reshape(-1)),
            domain="com.microsoft",
            K=inputs,
            N=outputs,
            bits=8,
            block_size=BLOCK,
            # calculates with bytes
            accuracy_level=4,
        )
        return self.add("Add", product, self.keep(f"{name}.bias", bias))

    def project(self, x: str, name: str) -> str:
        return self.multiply(
            x,
            name,
            self.weights.read(f"{name}.weight"),
            self.weights.read(f"{name}.bias"),
        )

    def normalize(self, x: str, name: str) -> str:
        return self.add(
            "LayerNormalization",
            x,
            self.keep(f"{name}.weight", self.weights.read(f"{name}.weight")),
            self.keep(f"{name}.bias", self.weights.read(f"{name}.bias")),
            axis=-1,
            epsilon=1e-6,
        )

    def attend(self, query: str, key: str, value: str) -> str:
        """Let each place take over something from those that matter to it."""
        size = NUMBERS // HEADS
        split = self.keep("split", np.array([0, -1, HEADS, size], np.int64))
        queries, keys, values = (
            self.add("Transpose", self.add("Reshape", x, split), perm=order)
            for x, order in (
                (query, [0, 2, 1, 3]),
                (key, [0, 2, 3, 1]),
                (value, [0, 2, 1, 3]),
            )
        )
        scale = self.keep("scale", np.array(size**-0.5, np.float32))
        likeness = self.add("Mul", self.add("MatMul", queries, keys), scale)
        mixed = self.add("MatMul", self.add("Softmax", likeness, axis=-1), values)
        return self.add(
            "Reshape",
            self.add("Transpose", mixed, perm=[0, 2, 1, 3]),
            self.keep("join", np.array([0, -1, NUMBERS], np.int64)),
        )

    def think(self, x: str, name: str) -> str:
        inner = self.add("Gelu", self.project(x, f"{name}.fc1"), approximate="tanh")
        return self.project(inner, f"{name}.fc2")


def build(weights: Weights) -> onnx.ModelProto:
    """Put the model together."""
    builder = Builder(weights)
    read = weights.read
    first = "vision_model.embeddings"
    count = (SIDE // PATCH) ** 2

    x = builder.add(
        "Conv",
        "pixels",
        builder.restore("patch.weight", read(f"{first}.patch_embedding.weight")),
        builder.keep("patch.bias", read(f"{first}.patch_embedding.bias")),
        strides=[PATCH, PATCH],
    )
    x = builder.add(
        "Reshape", x, builder.keep("flat", np.array([0, NUMBERS, count], np.int64))
    )
    x = builder.add(
        "Add",
        builder.add("Transpose", x, perm=[0, 2, 1]),
        builder.keep("places", read(f"{first}.position_embedding.weight")),
    )

    for layer in range(LAYERS):
        name = f"vision_model.encoder.layers.{layer}"
        attention = f"{name}.self_attn"
        y = builder.normalize(x, f"{name}.layer_norm1")
        y = builder.attend(
            *(builder.project(y, f"{attention}.{part}_proj") for part in "qkv")
        )
        x = builder.add("Add", x, builder.project(y, f"{attention}.out_proj"))
        y = builder.think(builder.normalize(x, f"{name}.layer_norm2"), f"{name}.mlp")
        x = builder.add("Add", x, y)

    x = builder.normalize(x, "vision_model.post_layernorm")
    numbers = _sum_up(builder, x)
    graph = helper.make_graph(
        builder.nodes,
        "pictures",
        [
            helper.make_tensor_value_info(
                "pixels", TensorProto.FLOAT, ["pictures", 3, SIDE, SIDE]
            )
        ],
        [
            helper.make_tensor_value_info(
                numbers, TensorProto.FLOAT, ["pictures", NUMBERS]
            )
        ],
        list(builder.constants.values()),
    )
    return helper.make_model(
        graph,
        opset_imports=[
            helper.make_opsetid("", 20),
            helper.make_opsetid("com.microsoft", 1),
        ],
        ir_version=9,
    )


def _sum_up(builder: Builder, x: str) -> str:
    """Turn what it has seen at all places into the numbers of the whole picture."""
    read = builder.weights.read
    head = "vision_model.head"
    attention = f"{head}.attention"
    weights = np.split(read(f"{attention}.in_proj_weight"), 3)
    biases = np.split(read(f"{attention}.in_proj_bias"), 3)
    # what it asks is the same for all pictures
    question = read(f"{head}.probe")[0] @ weights[0].T + biases[0]
    x = builder.attend(
        builder.keep("question", question[None]),
        builder.multiply(x, f"{attention}.key", weights[1], biases[1]),
        builder.multiply(x, f"{attention}.value", weights[2], biases[2]),
    )
    x = builder.project(x, f"{attention}.out_proj")
    y = builder.think(builder.normalize(x, f"{head}.layernorm"), f"{head}.mlp")
    x = builder.add(
        "Reshape",
        builder.add("Add", x, y),
        builder.keep("single", np.array([-1, NUMBERS], np.int64)),
    )
    return builder.add("LpNormalization", x, axis=-1, p=2)


def make_example() -> np.ndarray:
    """Draw a brown box on gray ground."""
    picture = np.full((SIDE, SIDE, 3), 150, np.float32)
    picture[150:] = 110
    picture[90:200, 70:190] = (176, 128, 80)
    picture[90:110, 70:190] = (196, 150, 100)
    picture[90:200, 124:136] = (220, 200, 160)
    return (picture.transpose(2, 0, 1)[None] / 127.5 - 1).astype(np.float32)


def check(path: Path, expected: np.ndarray) -> None:
    """Make sure that the small model says the same as the original one."""
    session = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
    [[numbers]] = session.run(None, {"pixels": make_example()})
    likeness = float(numbers @ expected / np.linalg.norm(expected))

    if likeness < MIN_LIKENESS:
        raise ValueError(f"It has become another model, {likeness:.4f} alike")


def unpack(numbers: str) -> np.ndarray:
    """Read numbers that are stored in bytes."""
    return np.frombuffer(base64.b64decode(numbers), np.int8).astype(np.float32)


def main() -> None:
    start, end, words_path, directory = (Path(argument) for argument in sys.argv[1:])
    words = json.loads(words_path.read_text())
    target = directory / "pictures.onnx"
    onnx.save(build(Weights(start.read_bytes(), end.read_bytes())), target)
    check(target, unpack(words["example"]))

    content = target.read_bytes()
    description = {
        "id": hashlib.sha256(content + words_path.read_bytes()).hexdigest()[:12],
        "kind": KIND,
        "file": target.name,
        "size": len(content),
        "side": SIDE,
        "numbers": NUMBERS,
        # how much it counts how alike numbers are
        "scale": words["scale"],
        "packages": words["packages"],
    }
    (directory / "pictures.json").write_text(json.dumps(description))


if __name__ == "__main__":
    main()
