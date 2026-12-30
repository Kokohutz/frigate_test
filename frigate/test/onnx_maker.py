"""Writes tiny models, since the package that could do so isn't there."""

from collections.abc import Mapping, Sequence

import numpy as np

FLOAT = 1


def _number(value: int) -> bytes:
    result = bytearray()

    while value > 127:
        result.append(value & 127 | 128)
        value >>= 7

    return bytes([*result, value])


def _field(number: int, value: int | bytes | str) -> bytes:
    """Write a part of a message, as Protocol Buffers do."""
    if isinstance(value, int):
        return _number(number << 3) + _number(value)

    content = value.encode() if isinstance(value, str) else value
    return _number(number << 3 | 2) + _number(len(content)) + content


def _port(name: str, shape: Sequence[int | str | None], kind: int) -> bytes:
    sides = b"".join(
        _field(1, _field(2, side) if isinstance(side, str) else _field(1, side or 0))
        for side in shape
    )
    return _field(1, name) + _field(2, _field(1, _field(1, kind) + _field(2, sides)))


def make_model(
    outputs: Mapping[str, np.ndarray],
    input_shape: Sequence[int | str | None] = (1, 3, 64, 64),
    metadata: Mapping[str, str] | None = None,
    domain: str = "",
    kind: int = FLOAT,
) -> bytes:
    """Make a model that always gives the same answers.

    Args:
        outputs: What it answers, by the names of the outputs
        input_shape: What it takes in
        metadata: What else is noted in the file
        domain: Who has made up its operator
        kind: The type of the numbers that it takes in
    """
    graph = _field(2, "graph")

    for name, values in outputs.items():
        values = values.astype("<f4")
        graph = (
            _field(
                1,
                _field(1, f"{name}_values")
                + _field(2, name)
                + _field(4, "Identity")
                + (_field(7, domain) if domain else b""),
            )
            + graph
            + _field(
                5,
                b"".join(_field(1, side) for side in values.shape)
                + _field(2, FLOAT)
                + _field(8, f"{name}_values")
                + _field(9, values.tobytes()),
            )
        )

    graph += _field(11, _port("images", input_shape, kind))
    graph += b"".join(
        _field(12, _port(name, values.shape, FLOAT)) for name, values in outputs.items()
    )
    return (
        _field(1, 8)
        + _field(7, graph)
        + _field(8, _field(1, domain) + _field(2, 17))
        + b"".join(
            _field(14, _field(1, key) + _field(2, value))
            for key, value in (metadata or {}).items()
        )
    )
