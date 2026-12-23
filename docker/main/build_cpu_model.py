"""Build a lighter form of the default CPU model that accepts any input size.

The default model is the SSDLite MobileDet that Google published for the Coral.
Its weights are kept, but two things about the file make it needlessly slow on a
CPU:

- Weights are unsigned with a zero point, which the int8 instructions in current
  CPUs can't use, so a slower path is taken. Storing the same values as signed
  numbers unlocks them. Nearly every channel converts without any loss.
- The input is fixed at 320x320 by the shapes inside its reshape ops and by the
  anchor table in its last op. With both gone, a small object can be looked at
  in a small image, and the cost of a look follows its area.

The result outputs raw boxes and scores. frigate/detectors/elastic.py generates
the anchors for the size at hand and decodes them. It also carries the hash of the
model it was made from, since people mount their own model in the default's place.

Usage: build_cpu_model.py <cpu_model.tflite> <output.tflite>
"""

import hashlib
import os
import sys

import flatbuffers
import numpy as np
from ai_edge_litert import schema_py_generated as schema
from ai_edge_litert.interpreter import Interpreter

Op = schema.BuiltinOperator
Type = schema.TensorType

INPUT_SIZE = 320
# int8 kernels treat -128 as out of range for weights
WEIGHT_LIMIT = 127
# most a raw output may move, out of 256 steps, for the build to pass
MAX_OUTPUT_DRIFT = 32
MAX_MEAN_OUTPUT_DRIFT = 1.0


def load(path: str) -> schema.ModelT:
    with open(path, "rb") as f:
        model = schema.ModelT.InitFromPackedBuf(bytearray(f.read()), 0)

    # older files only fill in the deprecated field
    for code in model.operatorCodes:
        code.builtinCode = max(code.builtinCode, code.deprecatedBuiltinCode)

    return model


def save(model: schema.ModelT, path: str) -> None:
    builder = flatbuffers.Builder(1 << 23)
    builder.Finish(model.Pack(builder), b"TFL3")

    with open(path, "wb") as f:
        f.write(bytes(builder.Output()))


def op_code(model: schema.ModelT, op: schema.OperatorT) -> int:
    return model.operatorCodes[op.opcodeIndex].builtinCode


def read(model: schema.ModelT, tensor: schema.TensorT, dtype: type) -> np.ndarray:
    data = bytes(model.buffers[tensor.buffer].data)
    return np.frombuffer(data, dtype).reshape(tensor.shape)


def write(model: schema.ModelT, tensor: schema.TensorT, values: np.ndarray) -> None:
    """Give a tensor its own new buffer, since buffers may be shared."""
    buffer = schema.BufferT()
    buffer.data = np.frombuffer(values.tobytes(), np.uint8)
    model.buffers.append(buffer)
    tensor.buffer = len(model.buffers) - 1


def quantize_as(tensor: schema.TensorT, scales, zero_points, axis: int = 0) -> None:
    quantization = schema.QuantizationParametersT()
    quantization.scale = np.asarray(scales, np.float32)
    quantization.zeroPoint = np.asarray(zero_points, np.int64)
    quantization.quantizedDimension = axis
    tensor.quantization = quantization


def drop_postprocess(model: schema.ModelT) -> None:
    """Remove the op that ties the outputs to a fixed anchor table."""
    graph = model.subgraphs[0]
    postprocess = graph.operators.pop()

    assert op_code(model, postprocess) == Op.CUSTOM, "unexpected last op"
    graph.outputs = list(postprocess.inputs[:2])
    model.signatureDefs = None


def free_reshapes(model: schema.ModelT) -> None:
    """Let each reshape work out how many anchors there are."""
    graph = model.subgraphs[0]

    for op in graph.operators:
        if op_code(model, op) != Op.RESHAPE:
            continue

        target = graph.tensors[op.inputs[1]]
        shape = read(model, target, np.int32).copy()

        # (1, anchors, values) or (1, anchors, 1, values)
        assert shape[0] == 1, f"unexpected reshape to {shape}"
        shape[1] = -1
        write(model, target, shape)
        op.builtinOptions = None
        op.builtinOptionsType = 0


def align_heads(model: schema.ModelT) -> None:
    """Quantize every head on the scale of the tensor they are joined into.

    The int8 concatenation can't rescale its inputs, unlike the unsigned one.
    """
    graph = model.subgraphs[0]
    producers = {op.outputs[0]: op for op in graph.operators}

    for op in graph.operators:
        if op_code(model, op) != Op.CONCATENATION:
            continue

        joined = graph.tensors[op.outputs[0]].quantization

        for index in op.inputs:
            reshape = producers[index]
            assert op_code(model, reshape) == Op.RESHAPE, "unexpected head layout"

            for tensor in (index, reshape.inputs[0]):
                quantize_as(graph.tensors[tensor], joined.scale, joined.zeroPoint)


def sign_weights(model: schema.ModelT) -> tuple[int, int]:
    """Store weights as signed values around zero, with a scale per channel.

    Returns:
        How many channels kept their exact values, and how many there are
    """
    graph = model.subgraphs[0]
    exact = total = 0
    done: set[int] = set()

    for op in graph.operators:
        code = op_code(model, op)

        if code not in (Op.CONV_2D, Op.DEPTHWISE_CONV_2D):
            continue

        source, weights, bias = (graph.tensors[i] for i in op.inputs[:3])
        assert op.inputs[1] not in done, "weights are shared between ops"
        done.add(op.inputs[1])

        axis = 0 if code == Op.CONV_2D else 3
        other_axes = tuple(i for i in range(4) if i != axis)
        broadcast = [-1 if i == axis else 1 for i in range(4)]

        scale = float(weights.quantization.scale[0])
        zero_point = int(weights.quantization.zeroPoint[0])
        values = read(model, weights, np.uint8).astype(np.int32) - zero_point
        largest = np.abs(values).max(axis=other_axes)

        # channels that already fit keep their values and their scale
        stretch = np.maximum(1.0, largest / WEIGHT_LIMIT)
        exact += int((largest <= WEIGHT_LIMIT).sum())
        total += len(largest)
        scales = (scale * stretch).astype(np.float32)

        signed = np.rint(values / stretch.reshape(broadcast))
        signed = np.clip(signed, -WEIGHT_LIMIT, WEIGHT_LIMIT).astype(np.int8)
        bias_values = read(model, bias, np.int32).astype(np.float64) * scale / scales

        weights.type = Type.INT8
        write(model, weights, signed)
        quantize_as(weights, scales, np.zeros(len(scales)), axis)

        write(model, bias, np.rint(bias_values).astype(np.int32))
        quantize_as(
            bias,
            float(source.quantization.scale[0]) * scales,
            np.zeros(len(scales)),
        )

    return exact, total


def sign_activations(model: schema.ModelT) -> None:
    for tensor in model.subgraphs[0].tensors:
        if tensor.type != Type.UINT8 or tensor.quantization is None:
            continue

        tensor.type = Type.INT8
        quantize_as(
            tensor,
            tensor.quantization.scale,
            np.asarray(tensor.quantization.zeroPoint) - 128,
        )

    # the versions that introduced int8 support for each op
    versions = {
        Op.CONV_2D: 3,
        Op.DEPTHWISE_CONV_2D: 3,
        Op.ADD: 2,
        Op.CONCATENATION: 2,
        Op.LOGISTIC: 2,
    }

    for code in model.operatorCodes:
        code.version = max(code.version, versions.get(code.builtinCode, 1))


def drop_unused(model: schema.ModelT) -> None:
    """Remove tensors, op codes and buffers nothing refers to any more."""
    graph = model.subgraphs[0]

    used = sorted(
        {int(i) for op in graph.operators for i in (*op.inputs, *op.outputs) if i >= 0}
        | {int(i) for i in (*graph.inputs, *graph.outputs)}
    )
    tensors = {old: new for new, old in enumerate(used)}
    graph.tensors = [graph.tensors[i] for i in used]
    graph.inputs = [tensors[int(i)] for i in graph.inputs]
    graph.outputs = [tensors[int(i)] for i in graph.outputs]

    codes = sorted({op.opcodeIndex for op in graph.operators})
    model.operatorCodes = [model.operatorCodes[i] for i in codes]

    for op in graph.operators:
        op.inputs = [tensors[int(i)] if i >= 0 else -1 for i in op.inputs]
        op.outputs = [tensors[int(i)] for i in op.outputs]
        op.opcodeIndex = codes.index(op.opcodeIndex)

    model.metadata = None
    model.metadataBuffer = None

    # the first buffer is always the empty one
    kept = [0, *sorted({t.buffer for t in graph.tensors} - {0})]
    model.buffers = [model.buffers[i] for i in kept]

    for tensor in graph.tensors:
        tensor.buffer = kept.index(tensor.buffer)


def raw_outputs(path: str, image: np.ndarray) -> list[np.ndarray]:
    interpreter = Interpreter(model_path=path)
    interpreter.allocate_tensors()
    interpreter.set_tensor(interpreter.get_input_details()[0]["index"], image)
    interpreter.invoke()
    return [
        interpreter.get_tensor(output["index"])[0].astype(np.int32)
        for output in interpreter.get_output_details()
    ]


def sample_image() -> np.ndarray:
    """An image with structure at every scale, so all layers get exercised."""
    rng = np.random.default_rng(0)
    image = np.zeros((INPUT_SIZE, INPUT_SIZE, 3))

    for cell in (160, 80, 40, 20, 10, 5):
        cells = INPUT_SIZE // cell
        noise = rng.normal(0, 1, (cells, cells, 3))
        image += np.kron(noise, np.ones((cell, cell, 1)))

    image = 128 + 40 * image / image.std()
    return np.clip(image, 0, 255).astype(np.uint8)[np.newaxis]


def main(source: str, output: str) -> None:
    reference = load(source)
    drop_postprocess(reference)
    reference_path = f"{output}.reference"
    save(reference, reference_path)

    model = load(source)
    drop_postprocess(model)
    free_reshapes(model)
    align_heads(model)
    exact, total = sign_weights(model)
    sign_activations(model)
    drop_unused(model)

    with open(source, "rb") as f:
        model.description = f"made from {hashlib.md5(f.read()).hexdigest()}"

    save(model, output)

    # Fail the build rather than ship a model that behaves differently.
    image = sample_image()
    expected = raw_outputs(reference_path, image)
    actual = raw_outputs(output, (image ^ 128).view(np.int8))
    os.remove(reference_path)

    for name, before, after in zip(("boxes", "scores"), expected, actual):
        drift = np.abs(after + 128 - before)
        print(f"{name}: mean drift {drift.mean():.3f}, max {drift.max()} of 256 steps")
        assert drift.mean() <= MAX_MEAN_OUTPUT_DRIFT, f"{name} drifted"
        assert drift.max() <= MAX_OUTPUT_DRIFT, f"{name} drifted"

    assert exact / total > 0.95, "too many channels lost precision"
    print(f"{exact} of {total} channels kept their exact weights")


if __name__ == "__main__":
    main(*sys.argv[1:3])
