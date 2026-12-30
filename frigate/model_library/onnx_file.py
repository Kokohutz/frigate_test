"""Reads what an ONNX file says about itself.

Files from the internet are not to be trusted, and the server has little memory. So this
only looks at the outline, skips the weights, and runs nothing of it.

https://github.com/onnx/onnx/blob/main/onnx/onnx.proto has the numbers of the fields.
"""

import mmap
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

# of protobuf
VARINT, FIXED64, BYTES, FIXED32 = 0, 1, 2, 5

FLOAT = 1
HALF = 10

# nobody needs more, but a broken file could claim to have it
MAX_ENTRIES = 200_000
MAX_TEXT = 1024 * 1024

Buffer = mmap.mmap | bytes
Dimension = int | None


class BrokenFile(Exception):
    """It isn't an ONNX file, or not all of it."""


@dataclass
class Port:
    """An input or an output of a model."""

    name: str
    type: int
    # None where it can be anything
    shape: tuple[Dimension, ...]


@dataclass
class Outline:
    """What a file says about its model."""

    inputs: list[Port] = field(default_factory=list)
    outputs: list[Port] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)
    # with "" for those that every runtime knows
    domains: set[str] = field(default_factory=set)
    opset: int = 0
    operators: set[str] = field(default_factory=set)
    # whether the weights are in other files
    has_other_files: bool = False


def read_outline(path: str | Path) -> Outline:
    """Read what a file says about its model.

    Args:
        path: The ONNX file

    Raises:
        BrokenFile: If it's something else
    """
    try:
        with (
            open(path, "rb") as file,
            mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
        ):
            return _read_model(data)
    except (ValueError, IndexError, UnicodeDecodeError) as e:
        raise BrokenFile(str(e)) from e


def _read_model(data: Buffer) -> Outline:
    outline = Outline()
    has_graph = False

    for number, value in _fields(data, 0, len(data)):
        if number == 7 and isinstance(value, slice):
            has_graph = True
            _read_graph(data, value, outline)
        elif number == 8 and isinstance(value, slice):
            domain, version = "", 0

            for part, content in _fields(data, value.start, value.stop):
                if part == 1:
                    domain = _text(data, content)
                elif part == 2 and isinstance(content, int):
                    version = content

            if domain in ("", "ai.onnx"):
                outline.opset = version
        elif number == 14 and isinstance(value, slice):
            pair = dict(_fields(data, value.start, value.stop))

            if 1 in pair:
                key = _text(data, pair[1])
                outline.metadata[key] = _text(data, pair[2]) if 2 in pair else ""

    if not has_graph or not outline.outputs:
        raise BrokenFile("There's no model in it")

    return outline


def _read_graph(data: Buffer, place: slice, outline: Outline) -> None:
    weights = set()
    inputs = []

    for number, value in _fields(data, place.start, place.stop):
        if not isinstance(value, slice):
            continue

        if number == 1:
            _read_node(data, value, outline)
        elif number == 5:
            for part, content in _fields(data, value.start, value.stop):
                if part == 8:
                    weights.add(_text(data, content))
                elif part == 13 or (part == 14 and content == 1):
                    outline.has_other_files = True
        elif number == 11:
            inputs.append(_read_port(data, value))
        elif number == 12:
            outline.outputs.append(_read_port(data, value))

    # old files also list weights as inputs
    outline.inputs = [port for port in inputs if port.name not in weights]


def _read_node(data: Buffer, place: slice, outline: Outline) -> None:
    domain = ""

    for number, value in _fields(data, place.start, place.stop):
        if number == 4:
            outline.operators.add(_text(data, value))
        elif number == 7:
            domain = _text(data, value)

    outline.domains.add("" if domain == "ai.onnx" else domain)


def _read_port(data: Buffer, place: slice) -> Port:
    port = Port("", 0, ())

    for number, value in _fields(data, place.start, place.stop):
        if number == 1:
            port.name = _text(data, value)
        elif number == 2 and isinstance(value, slice):
            for kind, tensor in _fields(data, value.start, value.stop):
                if kind == 1 and isinstance(tensor, slice):
                    _read_tensor_type(data, tensor, port)

    return port


def _read_tensor_type(data: Buffer, place: slice, port: Port) -> None:
    for number, value in _fields(data, place.start, place.stop):
        if number == 1 and isinstance(value, int):
            port.type = value
        elif number == 2 and isinstance(value, slice):
            shape: list[Dimension] = []

            for part, dimension in _fields(data, value.start, value.stop):
                if part == 1 and isinstance(dimension, slice):
                    sides = dict(_fields(data, dimension.start, dimension.stop))
                    side = sides.get(1)
                    is_fixed = isinstance(side, int) and 0 < side < 2**31
                    shape.append(side if is_fixed else None)  # type: ignore[arg-type]

            port.shape = tuple(shape)


def _text(data: Buffer, value: int | slice) -> str:
    if not isinstance(value, slice) or value.stop - value.start > MAX_TEXT:
        raise ValueError("A text is something else")

    return data[value].decode()


def _varint(data: Buffer, position: int, end: int) -> tuple[int, int]:
    value = shift = 0

    while True:
        if position >= end or shift > 63:
            raise ValueError("A number has no end")

        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << shift

        if byte < 0x80:
            return value, position

        shift += 7


def _fields(data: Buffer, position: int, end: int) -> Iterator[tuple[int, int | slice]]:
    """Go through the fields of a message, without reading those that hold a lot.

    Yields:
        The number of each field, with its value, or with the place of its bytes
    """
    for _ in range(MAX_ENTRIES):
        if position >= end:
            return

        key, position = _varint(data, position, end)
        number, kind = key >> 3, key & 7

        if number == 0:
            raise ValueError("A field has no number")

        if kind == VARINT:
            value, position = _varint(data, position, end)
            yield number, value
            continue

        if kind == BYTES:
            length, position = _varint(data, position, end)
        elif kind in (FIXED32, FIXED64):
            length = 4 if kind == FIXED32 else 8
        else:
            raise ValueError("A field is of an unknown kind")

        if position + length > end:
            raise ValueError("Something is missing")

        yield number, slice(position, position + length)
        position += length

    raise ValueError("There are too many fields")
