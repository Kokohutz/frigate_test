"""Prepare the models that recognize people whom somebody has named.

Three of them work together, on viewing devices and at Modal, but never on the server:

- "finder" finds faces, and five points in each of them. YuNet, as published with OpenCV
  (https://huggingface.co/opencv/face_detection_yunet, MIT License)
- "face" turns a face into 128 numbers. SFace, as published with OpenCV
  (https://huggingface.co/opencv/face_recognition_sface, Apache License 2.0)
- "body" turns a whole person into 256 numbers, which are mostly about the clothes.
  person-reidentification-retail-0277 of Intel's Open Model Zoo
  (https://huggingface.co/OpenVINO/person-reidentification-retail-0277-fp16-ov, Apache
  License 2.0)

The more alike the numbers of two pictures are, the more likely it's the same person.

"body" also takes smaller pictures, which is several times as fast. What it says about
them is only good enough to tell whether it's still the same person as a moment ago. That's
its second answer, "glance", which can only be compared with that of other small pictures.

Everybody who uses them has to download them, so this makes them smaller: the weights of
the largest one take up a quarter of the space. Runtimes calculate the original weights
when they load the model. The last model only exists in the format of OpenVINO, which this
turns into ONNX. All of them get pictures with values up to 255, the red ones first.

web/src/lib/people-recognition has the other side of this, and frigate/modal_gpu/people.py.

Usage: build_people_models.py <yunet.onnx> <sface.onnx> <0277.xml> <0277.bin> <directory>
"""

import base64
import hashlib
import json
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime
from onnx import TensorProto, helper, numpy_helper

FACE_SIDE = 112
BODY_WIDTH = 128
BODY_HEIGHT = 256
FACE_LENGTH = 128
BODY_LENGTH = 256
GLANCE_WIDTH = 64
GLANCE_HEIGHT = 128

# Which numbers can be compared with each other. The server keeps them, so this has to
# change together with what they mean, but not with every new file
FACE_KIND = "sface-1"
BODY_KIND = "reid-0277-1"

# for the model that this builds itself, the others keep theirs
OPSET = 17

# from this many on, it's worth it to make weights smaller
MIN_WEIGHTS = 512
# The answers may differ a little from those of the original weights, as a cosine
MIN_LIKENESS = 0.995

# Every 16th of the numbers that OpenVINO calculates for the known picture, once
# they have a length of 1. Nobody has to install it to compare them
BODY_CHECK = (
    0.06006, -0.08114, -0.02554, -0.10241, -0.05554, -0.01873, -0.11031, 0.04118,
    0.10682, -0.00961, 0.00756, 0.08904, 0.03404, -0.10707, -0.03302, -0.03570,
)  # fmt: skip
MAX_BODY_ERROR = 0.0005

# The same for a small picture and its second answer. OpenVINO can't calculate that, so it
# only tells whether that's still the model that was measured
GLANCE_CHECK = (
    -0.04737, 0.07564, 0.01051, -0.08395, -0.11215, 0.09507, -0.04697, 0.04843,
    0.09681, 0.06594, 0.14082, 0.15829, 0.08171, -0.02229, -0.08844, -0.06129,
)  # fmt: skip

# What the model says about small pictures is nearly the same for everybody, since it was
# made for larger ones. Without that common part, it tells people apart. This is the
# average for 1,607 people in the validation photos of COCO, https://cocodataset.org
USUAL_GLANCE = (
    "hES6xKm81rtdQ0+8y76iwby+wL4KNS9BT7rysiE8jz4nwzPDsr9bwrbAb8FIvB/DXkEnQcSxGbqDtAi7"
    "SD+Iw2c927xSsMo+pLy4w+s/17+XPLm9vkEdOmg5HkSXRNSwGLuiucw7ysGaPGS56Dadoq2svL5Rv8O6"
    "Mj0xQOxCHD84uXAz2EJEMe0/F0S4Q99DRz7Mr5w7ZralMKlCYkAWOucwekD+OWm89TzIPuo1Rj+ivuq7"
    "Rzj4rlXEUjffQac/U0Batle4Yb9RQmNB9L9Pv3w6ab9cQZ3BU7xJwj6vVcBWQ5W0Cb6jtQTEZ8MBsChA"
    "4Dz4PRW8CsFhOD4+ojk7QA0syidEutu7Q0M1PddCb79jNozAMbcgwNG/xaieuyS90ERWPqA3iUF9QH22"
    "0UEmLl04Rz6gRPE/6yeRQXm9oC44RQlCDjf6wI9C4DoZNDi+aL4Awe0+bLHZvd++krxSvsW5jLImsB5B"
    "9KikwI67Wzi6PTY9YTnHvTC/CUExt0NAnkVBuLQ7aMHPvd4/GsCouApBLr94uhs8QEKTsOU21r2jQigw"
    "CkO8PRDG8bQgwLrEIEDWtBBBWLVDPNlEfcMHv0O8S7bCQ9wzW7m9vB/BP73aPM/BurpROM3B1z6bOyFE"
    "yMJQwMbA7cIDwSe5MjwwRXi/IkDPtpM7LMBkRIG4S7w="
)

ELEMENT_TYPES = {
    "f16": np.float16,
    "f32": np.float32,
    "i32": np.int32,
    "i64": np.int64,
}


def known_picture(width: int, height: int) -> np.ndarray:
    """Soft colors with a brighter shape in the middle, which any program can redo."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float64)
    x, y = (x + 0.5) / width, (y + 0.5) / height
    shape = np.exp(-(((x - 0.5) / 0.22) ** 2 + ((y - 0.45) / 0.3) ** 2))
    colors = [
        90 + 60 * x + 70 * shape,
        110 - 50 * y + 60 * shape * np.cos(9 * y),
        70 + 50 * x * y + 90 * shape * np.sin(5 * x + 2 * y) ** 2,
    ]
    return np.round(np.stack(colors)).clip(0, 255).astype(np.float32)[None]


def run(model: onnx.ModelProto | Path, picture: np.ndarray) -> list[np.ndarray]:
    options = onnxruntime.SessionOptions()
    options.log_severity_level = 3
    content = (
        model.read_bytes() if isinstance(model, Path) else model.SerializeToString()
    )
    session = onnxruntime.InferenceSession(content, options)
    answers: list[np.ndarray] = session.run(
        None, {session.get_inputs()[0].name: picture}
    )
    return answers


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a.reshape(-1), b.reshape(-1)
    return float(a @ b / np.linalg.norm(a) / np.linalg.norm(b))


def finish(
    name: str,
    nodes: list[onnx.NodeProto],
    weights: dict[str, np.ndarray],
    shape: list[int | str],
    outputs: list[onnx.ValueInfoProto],
    opset: int,
) -> onnx.ModelProto:
    """Put a model together that takes a picture."""
    used = {name for node in nodes for name in node.input}
    model = helper.make_model(
        helper.make_graph(
            nodes,
            name,
            [helper.make_tensor_value_info("picture", TensorProto.FLOAT, shape)],
            outputs,
            [
                numpy_helper.from_array(np.ascontiguousarray(value), name)
                for name, value in weights.items()
                if name in used
            ],
        ),
        opset_imports=[helper.make_opsetid("", opset)],
        ir_version=8,
    )
    onnx.checker.check_model(model, full_check=True)
    return model


def read_weights(model: onnx.ModelProto) -> dict[str, np.ndarray]:
    return {
        tensor.name: numpy_helper.to_array(tensor) for tensor in model.graph.initializer
    }


def rename_input(model: onnx.ModelProto) -> None:
    """All models call it "picture"."""
    old = model.graph.input[0].name

    for node in model.graph.node:
        for i, name in enumerate(node.input):
            if name == old:
                node.input[i] = "picture"


def store_in_bytes(
    weights: dict[str, np.ndarray],
) -> tuple[list[onnx.NodeProto], dict[str, np.ndarray]]:
    """Give each weight a single byte, with a scale for each output of a layer.

    Returns:
        The steps that calculate the weights when the model is loaded, and what they
        start with
    """
    nodes = []
    stored = {}

    for name, value in weights.items():
        if value.ndim < 2 or value.size < MIN_WEIGHTS:
            stored[name] = value
            continue

        largest = np.abs(value).max(axis=tuple(range(1, value.ndim)), keepdims=True)
        scale = (np.maximum(largest, 1e-12) / 127).astype(np.float32)
        stored[f"{name}_bytes"] = np.round(value / scale).astype(np.int8)
        stored[f"{name}_scale"] = scale
        nodes += [
            helper.make_node(
                "Cast", [f"{name}_bytes"], [f"{name}_whole"], to=TensorProto.FLOAT
            ),
            helper.make_node("Mul", [f"{name}_whole", f"{name}_scale"], [name]),
        ]

    return nodes, stored


def build_finder(path: Path) -> onnx.ModelProto:
    """The model that finds faces, for pictures of any size."""
    original = onnx.load(path)
    weights = read_weights(original)
    rename_input(original)
    nodes = list(original.graph.node)
    first = nodes[0].input[1]

    if nodes[0].op_type != "Conv" or weights[first].shape[1] != 3:
        raise ValueError("The first layer isn't what it used to be")

    # it was made for pictures with the blue values first
    weights[first] = weights[first][:, ::-1]
    outputs = [
        helper.make_tensor_value_info(
            output.name,
            TensorProto.FLOAT,
            [1, "places", output.type.tensor_type.shape.dim[2].dim_value],
        )
        for output in original.graph.output
    ]
    model = finish(
        "finder",
        nodes,
        weights,
        [1, 3, "height", "width"],
        outputs,
        original.opset_import[0].version,
    )
    # the original only takes this size
    large = np.zeros((1, 3, 640, 640), np.float32)
    large[:, :, :320, :320] = known_picture(320, 320)

    for a, b in zip(run(path, large[:, ::-1]), run(model, large), strict=True):
        if not np.allclose(a, b, atol=1e-3):
            raise ValueError("The finder differs from the original")

    return model


def build_face(path: Path) -> onnx.ModelProto:
    """The model that describes faces, which already takes the red values first."""
    original = onnx.load(path)
    weights = read_weights(original)
    rename_input(original)
    steps, stored = store_in_bytes(weights)
    model = finish(
        "face",
        steps + list(original.graph.node),
        stored,
        [1, 3, FACE_SIDE, FACE_SIDE],
        [
            helper.make_tensor_value_info(
                original.graph.output[0].name, TensorProto.FLOAT, [1, FACE_LENGTH]
            )
        ],
        original.opset_import[0].version,
    )
    picture = known_picture(FACE_SIDE, FACE_SIDE)
    same = likeness(run(path, picture)[0], run(model, picture)[0])

    if same < MIN_LIKENESS:
        raise ValueError(f"The face model differs from the original: {same}")

    return model


def integers(text: str) -> list[int]:
    return [int(value) for value in text.split(",")] if text else []


class OpenVinoModel:
    """Turns a model of OpenVINO into ONNX, with just the layers that this one has."""

    # layers that are called the same, or nearly so
    SIMPLE = {
        "Add": "Add",
        "Multiply": "Mul",
        "PReLU": "PRelu",
        "ReLU": "Relu",
        "Sigmoid": "Sigmoid",
        "Subtract": "Sub",
    }
    POOLS = {"AvgPool": "AveragePool", "MaxPool": "MaxPool"}

    def __init__(self, layout: str, data: bytes) -> None:
        root = ElementTree.fromstring(layout)
        layers = root.find("layers")
        edges = root.find("edges")

        if layers is None or edges is None:
            raise ValueError("This isn't a model of OpenVINO")

        self.data = data
        self.layers = {layer.get("id"): layer for layer in layers}
        self.sources = {
            (edge.get("to-layer"), edge.get("to-port")): edge.get("from-layer")
            for edge in edges
        }
        self.nodes: list[onnx.NodeProto] = []
        self.weights: dict[str, np.ndarray] = {}
        # what is known before there's a picture, and the names of all other results
        self.known: dict[str, np.ndarray] = {}
        self.names: dict[str, str] = {}
        self.result = ""

        for id, layer in self.layers.items():
            self.convert(str(id), layer)

    def shape_of(self, id: str, side: str = "output") -> list[int]:
        dims = self.layers[id].findall(f"{side}/port")[0].findall("dim")
        return [int(str(dim.text)) for dim in dims]

    def name(self, id: str) -> str:
        """The name of a result, or of weights."""
        if id not in self.known:
            return self.names[id]

        self.weights[f"w{id}"] = self.known[id]
        return f"w{id}"

    def add(self, kind: str, inputs: list[str], id: str, **settings: Any) -> None:
        self.names[id] = f"t{id}"
        self.nodes.append(helper.make_node(kind, inputs, [f"t{id}"], **settings))

    def enlarge(self, name: str, size: list[int]) -> str:
        """Give a result the size that the next step needs, for smaller pictures."""
        shape = f"size_of_{name}"
        self.weights[shape] = np.array(size, np.int64)
        self.nodes.append(
            helper.make_node(
                "Resize",
                [name, "", "", shape],
                [f"large_{name}"],
                mode="nearest",
                coordinate_transformation_mode="asymmetric",
                nearest_mode="floor",
            )
        )
        return f"large_{name}"

    def convert(self, id: str, layer: ElementTree.Element) -> None:
        kind = str(layer.get("type"))
        data = layer.find("data")
        settings = dict(data.attrib) if data is not None else {}
        sources = [
            str(self.sources[id, port.get("id")])
            for port in layer.findall("input/port")
        ]
        known = [self.known.get(source) for source in sources]

        if kind == "Parameter":
            self.names[id] = "picture"
        elif kind == "Result":
            self.result = self.names[sources[0]]
        elif kind == "Const":
            self.known[id] = self.read(settings)
        elif kind == "ShapeOf":
            self.known[id] = np.array(self.shape_of(sources[0]), np.int64)
        elif kind == "Convert" and known[0] is not None:
            self.known[id] = known[0]
        elif kind == "Concat" and all(source in self.known for source in sources):
            self.known[id] = np.concatenate(
                [np.ravel(self.known[source]) for source in sources]
            )
        elif kind == "Gather" and known[0] is not None and known[1] is not None:
            self.known[id] = np.take(known[0], known[1])
        elif kind == "Gather":
            # turns the order of the colors around, which isn't needed here
            self.names[id] = self.names[sources[0]]
        else:
            self.convert_step(id, kind, settings, sources, known)

    def read(self, settings: dict[str, str]) -> np.ndarray:
        kind = np.dtype(ELEMENT_TYPES[settings["element_type"]])
        count = int(settings["size"]) // kind.itemsize
        value = np.frombuffer(self.data, kind, count, int(settings["offset"]))
        return value.reshape(integers(settings["shape"]))

    def convert_step(
        self,
        id: str,
        kind: str,
        settings: dict[str, str],
        sources: list[str],
        known: list[np.ndarray | None],
    ) -> None:
        def window() -> dict[str, list[int]]:
            return {
                "strides": integers(settings["strides"]),
                "pads": integers(settings["pads_begin"])
                + integers(settings["pads_end"]),
            }

        inputs = [self.name(source) for source in sources]

        if kind in self.SIMPLE:
            self.add(self.SIMPLE[kind], inputs, id)
        elif kind in self.POOLS:
            size = integers(settings["kernel"])
            self.add(self.POOLS[kind], inputs, id, kernel_shape=size, **window())
        elif kind == "Convolution":
            self.add("Conv", inputs, id, **window())
        elif kind == "GroupConvolution" and known[1] is not None:
            groups, outputs, *rest = known[1].shape
            self.weights[inputs[1]] = known[1].reshape(groups * outputs, *rest)
            size = self.shape_of(sources[0])

            if rest[1:] == size[2:]:
                inputs[0] = self.enlarge(inputs[0], size)

            self.add("Conv", inputs, id, group=groups, **window())
        elif kind == "MatMul" and known[1] is not None:
            self.weights[inputs[1]] = known[1].T
            self.add("MatMul", inputs, id)
        elif kind == "ReduceMean":
            self.add("GlobalAveragePool", inputs[:1], id)
        elif kind == "Reshape":
            shape = f"shape{id}"
            self.weights[shape] = np.array(self.shape_of(id), np.int64)
            self.add("Reshape", [inputs[0], shape], id)
        elif kind == "MVN":
            channels = self.shape_of(id, "input")[1]
            ones, zeros = f"ones{channels}", f"zeros{channels}"
            self.weights[ones] = np.ones(channels, np.float32)
            self.weights[zeros] = np.zeros(channels, np.float32)
            self.add(
                "InstanceNormalization",
                [inputs[0], ones, zeros],
                id,
                epsilon=float(settings["eps"]),
            )
        else:
            raise ValueError(f"There's an unexpected layer: {kind}")


def build_body(layout: Path, data: Path) -> onnx.ModelProto:
    """The model that describes how somebody looks as a whole."""
    original = OpenVinoModel(layout.read_text(), data.read_bytes())
    nodes = []
    weights = {}

    for name, value in original.weights.items():
        if value.dtype == np.float16:
            # calculated once when the model is loaded, so the file stays small
            weights[f"{name}_half"] = value
            nodes.append(
                helper.make_node("Cast", [f"{name}_half"], [name], to=TensorProto.FLOAT)
            )
        else:
            weights[name] = value

    used = {name for node in original.nodes for name in node.input}
    nodes = [node for node in nodes if node.output[0] in used]
    weights["usual_glance"] = np.frombuffer(
        base64.b64decode(USUAL_GLANCE), np.float16
    ).astype(np.float32)
    glance = helper.make_node("Sub", [original.result, "usual_glance"], ["glance"])
    model = finish(
        "body",
        nodes + original.nodes + [glance],
        weights,
        [1, 3, "height", "width"],
        [
            helper.make_tensor_value_info(name, TensorProto.FLOAT, [1, BODY_LENGTH])
            for name in (original.result, "glance")
        ],
        OPSET,
    )

    for answer, width, height, expected in (
        (0, BODY_WIDTH, BODY_HEIGHT, BODY_CHECK),
        (1, GLANCE_WIDTH, GLANCE_HEIGHT, GLANCE_CHECK),
    ):
        numbers = run(model, known_picture(width, height))[answer].reshape(-1)
        samples = (numbers / np.linalg.norm(numbers))[::16]

        if np.abs(samples - np.array(expected)).max() > MAX_BODY_ERROR:
            raise ValueError(f"The body model differs from the original: {samples}")

    return model


def main(finder: Path, face: Path, layout: Path, data: Path, output: Path) -> None:
    models = {
        "finder": build_finder(finder),
        "face": build_face(face),
        "body": build_body(layout, data),
    }
    manifest: dict[str, Any] = {
        "finder": {},
        "face": {
            "kind": FACE_KIND,
            "length": FACE_LENGTH,
            "width": FACE_SIDE,
            "height": FACE_SIDE,
        },
        "body": {
            "kind": BODY_KIND,
            "length": BODY_LENGTH,
            "width": BODY_WIDTH,
            "height": BODY_HEIGHT,
        },
    }
    output.mkdir(parents=True, exist_ok=True)
    total = hashlib.sha256()

    for name, model in models.items():
        content = model.SerializeToString()
        total.update(content)
        manifest[name] |= {"file": f"people_{name}.onnx", "size": len(content)}
        (output / f"people_{name}.onnx").write_bytes(content)

    # browsers keep the files for a year, unless their address changes
    manifest["id"] = total.hexdigest()[:12]
    (output / "people.json").write_text(json.dumps(manifest, indent=1))
    print(json.dumps(manifest))


if __name__ == "__main__":
    main(*(Path(argument) for argument in sys.argv[1:]))
