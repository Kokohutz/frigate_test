"""Prepare the model that makes videos smoother.

RIFE 4.6 looks at two pictures of a video and says where everything is at any time
between them (https://github.com/hzwer/ECCV2022-RIFE, MIT License). The version of
rife-ncnn-vulkan has everything in two files, which this turns into ONNX, for browsers
with WebGPU as well as for GPUs at Modal.

Nothing here mixes the pictures at the end. The model only gives the ways of all pixels
and which of the two pictures shows them better, and works with small pictures. Whoever
uses it applies that to the large ones. This is a lot faster, and stays sharp.

The same file works for all sizes of pictures that are multiples of 32. There's a
version for GPUs that can calculate with half precision, and one for all others, which
also stores its weights that way, since that's how they are published.

The manifest has the answers to two known pictures. Browsers compare their GPU's answers
with those before they rely on it, since some drivers calculate wrong results.

web/src/lib/smooth-video has the other side of all this.

Usage: build_motion_model.py <flownet.param> <flownet.bin> <output directory>
"""

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime
from onnx import TensorProto, helper, numpy_helper

# how much smaller the picture is that each part of the model sees
SCALES = (8, 4, 2, 1)
RESIDUAL_BLOCKS = 8
SLOPE = 0.2

# The size of the pictures has to be a multiple of this
MULTIPLE = 32

# What browsers use, from fast to good. Upright pictures swap width and height
SIZES = ((256, 160), (384, 224), (512, 288))
# how many values browsers compare with
CHECK_SAMPLES = 48
# how far the pictures of the check are apart, and what the model may be off
CHECK_MOVE = (6, 3)
MAX_ERROR = 1.0
# how far half precision may be off, relative to how much the values vary. Browsers
# allow more than that (see model.ts)
MAX_DEVIATION = 0.05

# GPUs in browsers fetch pixels with this version, but not yet with newer ones
OPSET = 19

# marks weights with half precision in files of ncnn
HALF_PRECISION = 0x01306B47


class Weights:
    """Reads the weights of all layers, in the order in which they are used."""

    def __init__(self, layout: str, data: bytes) -> None:
        self.layers = []
        self.data = data
        self.position = 0

        for line in layout.splitlines()[2:]:
            kind, _, inputs, outputs, *rest = line.split()

            if kind in ("Convolution", "Deconvolution"):
                pairs = (item.split("=") for item in rest[int(inputs) + int(outputs) :])
                self.layers.append((kind, dict(pairs)))

    def next(self, kind: str, stride: int) -> tuple[np.ndarray, np.ndarray]:
        """Read the weights and the bias of the next layer."""
        found, settings = self.layers.pop(0)
        channels, size = int(settings["0"]), int(settings["1"])

        if found != kind or int(settings.get("3", 1)) != stride:
            raise ValueError(f"Expected {kind} with stride {stride}, but got {found}")

        count = int(settings["6"])
        flag = int(np.frombuffer(self.data, np.uint32, 1, self.position)[0])

        if flag != HALF_PRECISION:
            raise ValueError("The weights aren't stored with half precision")

        weights = np.frombuffer(self.data, np.float16, count, self.position + 4)
        self.position += 4 + count * 2 + count * 2 % 4
        bias = np.frombuffer(self.data, np.float32, channels, self.position)
        self.position += channels * 4
        weights = weights.reshape(channels, -1, size, size)

        if kind == "Deconvolution":
            # ONNX wants the inputs first
            weights = weights.transpose(1, 0, 2, 3)

        return weights, bias.astype(np.float16)

    def is_empty(self) -> bool:
        return not self.layers and self.position == len(self.data)


class Graph:
    """Puts the steps of the model together."""

    def __init__(self, weights: Weights, half_precision: bool) -> None:
        self.weights = weights
        self.type = TensorProto.FLOAT16 if half_precision else TensorProto.FLOAT
        self.nodes: list[Any] = []
        self.constants: dict[str, Any] = {}

    def add(self, op: str, *inputs: str, name: str = "", **settings: Any) -> str:
        output = name or f"{op.lower()}_{len(self.nodes)}"
        self.nodes.append(helper.make_node(op, list(inputs), [output], **settings))
        return output

    def number(self, *values: float) -> str:
        """Numbers for calculations, one for each channel or for all."""
        kind = np.float16 if self.type == TensorProto.FLOAT16 else np.float32
        shape = (1, len(values), 1, 1) if len(values) > 1 else ()
        return self._constant(np.array(values, kind).reshape(shape))

    def integers(self, *values: int) -> str:
        return self._constant(np.array(values, np.int64))

    def _constant(self, value: np.ndarray) -> str:
        name = f"c_{hashlib.sha1(repr((value.dtype, value.shape, value.tolist())).encode()).hexdigest()[:12]}"
        self.constants[name] = numpy_helper.from_array(value, name)
        return name

    def _weight(self, value: np.ndarray, name: str) -> str:
        self.constants[name] = numpy_helper.from_array(value, name)

        if self.type == TensorProto.FLOAT16:
            return name

        # calculated once when the model is loaded, so the file stays small
        return self.add("Cast", name, to=TensorProto.FLOAT)

    def convolution(self, x: str, stride: int) -> str:
        number = len(self.nodes)
        weights, bias = self.weights.next("Convolution", stride)
        return self.add(
            "Conv",
            x,
            self._weight(weights, f"w_{number}"),
            self._weight(bias, f"b_{number}"),
            kernel_shape=[3, 3],
            pads=[1, 1, 1, 1],
            strides=[stride, stride],
        )

    def deconvolution(self, x: str) -> str:
        number = len(self.nodes)
        weights, bias = self.weights.next("Deconvolution", 2)
        return self.add(
            "ConvTranspose",
            x,
            self._weight(weights, f"w_{number}"),
            self._weight(bias, f"b_{number}"),
            kernel_shape=[4, 4],
            pads=[1, 1, 1, 1],
            strides=[2, 2],
        )

    def relu(self, x: str) -> str:
        return self.add("LeakyRelu", x, alpha=SLOPE)

    def resize(self, x: str, factor: float) -> str:
        if factor == 1:
            return x

        scales = np.array([1, 1, factor, factor], np.float32)
        return self.add(
            "Resize",
            x,
            "",
            self._constant(scales),
            mode="linear",
            coordinate_transformation_mode="half_pixel",
        )

    def slice(self, x: str, start: int, end: int) -> str:
        return self.add(
            "Slice", x, self.integers(start), self.integers(end), self.integers(1)
        )

    def concat(self, *parts: str) -> str:
        return self.add("Concat", *parts, axis=1)

    def concat_all(self, *parts: str) -> str:
        return self.add("Concat", *parts, axis=0)

    def to_own_type(self, x: str) -> str:
        if self.type == TensorProto.FLOAT:
            return x

        return self.add("Cast", x, to=self.type)

    def _last(self, size: str) -> str:
        """The number of the last pixel, always with full precision."""
        last = self.add("Sub", size, self.integers(1))
        return self.add("Cast", last, to=TensorProto.FLOAT)

    def step(self, size: str) -> str:
        """How far it is from one pixel to the next, if all together are 2 long."""
        two = self._constant(np.array([2], np.float32))
        step = self.add("Div", two, self._last(size))
        shape = self.integers(1, 1, 1, 1)
        return self.to_own_type(self.add("Reshape", step, shape))

    def places(self, size: str, shape: str, whole: str) -> str:
        """The place of each pixel in one direction, from -1 to 1."""
        zero, one = (self._constant(np.array(i, np.int64)) for i in (0, 1))
        count = self.add("Squeeze", size, self.integers(0))
        numbers = self.add("Range", zero, count, one)
        numbers = self.add("Cast", numbers, to=TensorProto.FLOAT)
        two = self._constant(np.array([2], np.float32))
        way = self.add("Div", self.add("Mul", numbers, two), self._last(size))
        way = self.add("Sub", way, self._constant(np.array([1], np.float32)))
        places = self.add("Expand", self.add("Reshape", way, shape), whole)
        return self.to_own_type(places)

    def warp(self, picture: str, flow: str, grid: str, to_grid: str) -> str:
        """Fetch each pixel from where the flow points to."""
        place = self.add("Add", grid, self.add("Mul", flow, to_grid))
        return self.add(
            "GridSample",
            picture,
            self.add("Transpose", place, perm=[0, 2, 3, 1]),
            mode="bilinear",
            padding_mode="border",
            align_corners=1,
        )


def build(layout: str, data: bytes, half_precision: bool) -> onnx.ModelProto:
    """Make the model.

    Its inputs are both pictures one after the other, with their colors from 0 to 1, and
    the time between them from 0 to 1. The output has five channels: from where to fetch
    each pixel in the first picture (x, y) and in the second one (x, y), in pixels, and
    how much the first one counts, before the sigmoid function.
    """
    weights = Weights(layout, data)
    graph = Graph(weights, half_precision)

    # all of this only depends on the size, so it's calculated just once
    shape = graph.add("Shape", "pictures")
    height, width = (
        graph.add("Gather", shape, graph.integers(i), axis=0) for i in (2, 3)
    )
    one = graph.integers(1)
    flat = graph.concat_all(one, one, height, width)
    axes = [
        graph.places(size, graph.concat_all(one, one, *around), flat)
        for size, around in ((width, (one, width)), (height, (height, one)))
    ]
    grid = graph.concat(*axes)
    to_grid = graph.concat(*(graph.step(size) for size in (width, height)))

    pictures = graph.to_own_type("pictures")
    first, second = graph.slice(pictures, 0, 3), graph.slice(pictures, 3, 6)
    time = graph.add(
        "Expand",
        graph.add("Reshape", graph.to_own_type("time"), graph.integers(1, 1, 1, 1)),
        flat,
    )
    x = graph.concat(pictures, time)
    flow = mask = ""

    for scale in SCALES:
        x = graph.resize(x, 1 / scale)

        if flow:
            small = graph.resize(flow, 1 / scale)
            x = graph.concat(
                x,
                small
                if scale == 1
                else graph.add("Mul", small, graph.number(1 / scale)),
            )

        x = graph.relu(graph.convolution(x, 2))
        x = graph.relu(graph.convolution(x, 2))

        for _ in range(RESIDUAL_BLOCKS):
            # what the model multiplies here is already part of the weights
            x = graph.relu(graph.add("Add", graph.convolution(x, 1), x))

        x = graph.add("DepthToSpace", graph.deconvolution(x), blocksize=2, mode="CRD")
        x = graph.resize(x, scale)
        change = graph.slice(x, 0, 4)

        if scale != 1:
            change = graph.add("Mul", change, graph.number(scale))

        change_of_mask = graph.slice(x, 4, 5)
        flow = graph.add("Add", flow, change) if flow else change
        mask = graph.add("Add", mask, change_of_mask) if mask else change_of_mask

        if scale != SCALES[-1]:
            x = graph.concat(
                graph.warp(first, graph.slice(flow, 0, 2), grid, to_grid),
                graph.warp(second, graph.slice(flow, 2, 4), grid, to_grid),
                time,
                mask,
            )

    if not weights.is_empty():
        raise ValueError("The model has more parts than expected")

    # everybody can work with this type, and there isn't much of it
    graph.add("Cast", graph.concat(flow, mask), name="motion", to=TensorProto.FLOAT)
    size = ["height", "width"]
    model = helper.make_model(
        helper.make_graph(
            graph.nodes,
            "rife",
            [
                helper.make_tensor_value_info(
                    "pictures", TensorProto.FLOAT, [1, 6, *size]
                ),
                helper.make_tensor_value_info("time", TensorProto.FLOAT, [1]),
            ],
            [helper.make_tensor_value_info("motion", TensorProto.FLOAT, [1, 5, *size])],
            list(graph.constants.values()),
        ),
        opset_imports=[helper.make_opsetid("", OPSET)],
        ir_version=10,
    )
    onnx.checker.check_model(model, full_check=True)
    return model


def build_painter() -> onnx.ModelProto:
    """Make what draws the pictures in full size, for GPUs that aren't in browsers.

    Its inputs are one plane or more of both pictures, with whole numbers up to 255, the
    motion between them from the model, and how much larger the planes are than the
    motion, as width and height.
    """
    graph = Graph(Weights("", b""), half_precision=False)
    shape = graph.add("Shape", "first")
    height, width = (
        graph.add("Gather", shape, graph.integers(i), axis=0) for i in (2, 3)
    )
    one = graph.integers(1)
    flat = graph.concat_all(one, one, height, width)
    grid = graph.concat(
        *(
            graph.places(size, graph.concat_all(one, one, *around), flat)
            for size, around in ((width, (one, width)), (height, (height, one)))
        )
    )
    to_grid = graph.concat(*(graph.step(size) for size in (width, height)))
    motion = graph.add(
        "Resize",
        "motion",
        "",
        "",
        graph.concat_all(one, graph.integers(5), height, width),
        mode="linear",
        coordinate_transformation_mode="half_pixel",
    )
    scale = graph.add("Reshape", "scale", graph.integers(1, 2, 1, 1))
    shares = graph.add("Sigmoid", graph.slice(motion, 4, 5))
    sides = [
        graph.warp(
            graph.add("Cast", name, to=TensorProto.FLOAT),
            graph.add("Mul", graph.slice(motion, start, start + 2), scale),
            grid,
            to_grid,
        )
        for name, start in (("first", 0), ("second", 2))
    ]
    difference = graph.add("Sub", sides[0], sides[1])
    mixed = graph.add("Add", sides[1], graph.add("Mul", difference, shares))
    graph.add("Cast", graph.add("Round", mixed), name="picture", to=TensorProto.UINT8)
    size = ["channels", "height", "width"]
    model = helper.make_model(
        helper.make_graph(
            graph.nodes,
            "painter",
            [
                *(
                    helper.make_tensor_value_info(name, TensorProto.UINT8, [1, *size])
                    for name in ("first", "second")
                ),
                helper.make_tensor_value_info(
                    "motion", TensorProto.FLOAT, [1, 5, "rows", "columns"]
                ),
                helper.make_tensor_value_info("scale", TensorProto.FLOAT, [2]),
            ],
            [helper.make_tensor_value_info("picture", TensorProto.UINT8, [1, *size])],
            list(graph.constants.values()),
        ),
        opset_imports=[helper.make_opsetid("", OPSET)],
        ir_version=10,
    )
    onnx.checker.check_model(model, full_check=True)
    return model


def check_painter(painter: onnx.ModelProto) -> None:
    """Make sure that it takes everything to where it belongs."""
    session = onnxruntime.InferenceSession(painter.SerializeToString())
    rng = np.random.default_rng(1)
    # what's in the middle moves by 8 pixels to the right, and by 4 downwards
    whole = rng.integers(0, 256, (1, 2, 80, 120), np.uint8)
    first, middle, second = (
        whole[:, :, 8 - y : 72 - y, 16 - x : 112 - x]
        for x, y in ((0, 0), (4, 2), (8, 4))
    )

    for size in (1, 2):
        motion = np.zeros((1, 5, 64 // size, 96 // size), np.float32)
        motion[:, :4] = np.array([-4, -2, 4, 2]).reshape(1, 4, 1, 1) / size
        scale = np.full(2, size, np.float32)
        (picture,) = session.run(
            None, {"first": first, "second": second, "motion": motion, "scale": scale}
        )
        inside = np.s_[:, :, 8:-8, 8:-8]
        difference = np.abs(picture[inside].astype(int) - middle[inside]).max()

        if difference > 1:
            raise RuntimeError(f"The painter is off by {difference}")


def check_pictures(width: int, height: int) -> np.ndarray:
    """A pattern and the same one a bit further, like checkPictures() in model.ts."""
    y, x = np.meshgrid(np.arange(height), np.arange(width), indexing="ij")
    pictures = []

    for move_x, move_y in ((0, 0), CHECK_MOVE):
        for color in range(3):
            u, v = x - move_x, y - move_y
            pattern = np.sin(u / 7 + color) * np.cos(v / 9) + np.sin((u + 2 * v) / 23)
            pictures.append(pattern / 4 + 0.5)

    return np.stack(pictures)[np.newaxis].astype(np.float32)


class Model:
    def __init__(self, model: onnx.ModelProto) -> None:
        self.session = onnxruntime.InferenceSession(
            model.SerializeToString(), providers=["CPUExecutionProvider"]
        )

    def run(self, pictures: np.ndarray, time: float) -> np.ndarray:
        inputs = {"pictures": pictures, "time": np.array([time], np.float32)}
        return self.session.run(None, inputs)[0]


def check(full: Model, half: Model, width: int, height: int) -> list[float]:
    """Fail the build rather than ship a model that is off.

    Returns:
        Evenly spread samples of the right answer
    """
    pictures = check_pictures(width, height)
    motion = full.run(pictures, 0.5)

    # somewhere in the middle, where nothing comes in from outside
    inner = motion[0, :4, 32:-32, 32:-32]
    right = np.array([-0.5, -0.5, 0.5, 0.5]) * np.tile(CHECK_MOVE, 2)
    error = np.abs(np.median(inner, axis=(1, 2)) - right).max()
    spread = np.abs(motion - motion.mean()).mean()
    change = np.abs(half.run(pictures, 0.5) - motion).mean() / spread
    print(f"{width}x{height}: {error:.2f} pixels off, half precision {change:.2%}")
    assert error <= MAX_ERROR, "the model doesn't see how the picture moves"
    assert change <= MAX_DEVIATION, "half precision changes too much"

    values = motion.ravel()
    places = np.linspace(0, len(values) - 1, CHECK_SAMPLES).round().astype(int)
    return [round(float(value), 4) for value in values[places]]


def main(layout: str, data: str, directory: str) -> None:
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.md5()
    models = []

    for name, half_precision in (("motion.onnx", False), ("motion_half.onnx", True)):
        model = build(Path(layout).read_text(), Path(data).read_bytes(), half_precision)
        onnx.save(model, str(folder / name))
        digest.update((folder / name).read_bytes())
        models.append(Model(model))

    manifest = {
        "id": digest.hexdigest()[:12],
        "file": "motion.onnx",
        "half_file": "motion_half.onnx",
        "sizes": [
            {"width": width, "height": height, "check": check(*models, width, height)}
            for width, height in SIZES
        ],
    }
    painter = build_painter()
    check_painter(painter)
    onnx.save(painter, str(folder / "motion_painter.onnx"))
    (folder / "motion.json").write_text(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:4])
