"""Prepare what turns words into numbers, for finding pictures that fit to them.

It's the part of SigLIP 2 for words (base, the one that belongs to pictures of 256 x 256
pixels in patches of 32, https://huggingface.co/google/siglip2-base-patch32-256, Apache
License 2.0). build_picture_model.py prepares its other part. The better words fit to a
picture, the more alike the numbers of both are. Whoever searches for something uses this
on their own device, but never on the server.

Most of the original file tells what each of 256,000 pieces of words means, in 768 numbers
each. A search only needs a few of them. So they stay on the server, which looks them up
in a database without calculating anything, and a device only gets the rest of the model.
It was trained with words in lower case, and there are no pieces with capitals here.

Each weight takes up half a byte. Like that, the model finds other pictures than the
original one now and then, but they fit to the words just as often.

Usage: build_word_model.py <original model> <original tokenizer> <directory>
"""

import hashlib
import json
import re
import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime
from build_picture_model import (
    KIND,
    LAYERS,
    NUMBERS,
    Builder,
    Weights,
    store_in_halves,
)
from onnx import TensorProto, helper

# It always looks at so many pieces, the last one of a text is END, and the rest is PADDING
LENGTH = 64
PADDING = 0
END = 1
# what's stored at once
ROWS = 2048
# the original says "a red car" in these pieces
EXAMPLE = ("a", "▁red", "▁car")
EXAMPLE_IDS = (235250, 3118, 1226)


def build(weights: Weights) -> onnx.ModelProto:
    """Put the model together, without the meaning of the pieces."""
    builder = Builder(weights, bits=4)
    x = builder.add(
        "Add",
        "pieces",
        builder.keep(
            "places",
            weights.read("text_model.embeddings.position_embedding.weight")[None],
        ),
    )

    for layer in range(LAYERS):
        x = builder.add_layer(x, f"text_model.encoder.layers.{layer}")

    x = builder.normalize(x, "text_model.final_layer_norm")
    # the last place sums it up
    x = builder.add(
        "Gather", x, builder.keep("last", np.array([LENGTH - 1], np.int64)), axis=1
    )
    x = builder.add(
        "Reshape",
        builder.project(x, "text_model.head"),
        builder.keep("single", np.array([-1, NUMBERS], np.int64)),
    )
    numbers = builder.add("LpNormalization", x, axis=-1, p=2)
    return builder.finish(
        "words",
        helper.make_tensor_value_info(
            "pieces", TensorProto.FLOAT, [1, LENGTH, NUMBERS]
        ),
        numbers,
    )


def find_pieces(tokenizer: dict[str, Any]) -> Iterator[tuple[str, int]]:
    """Get the pieces that a text in lower case can consist of.

    Args:
        tokenizer: The original one

    Returns:
        Each piece and its number. Those for single bytes look like <0x0A>
    """
    others = {token["content"] for token in tokenizer["added_tokens"]}

    for piece, number in tokenizer["model"]["vocab"].items():
        is_byte = re.fullmatch(r"<0x[0-9A-F]{2}>", piece) is not None
        # spaces at the start of a word are shown as ▁, and there's never more than one
        is_plain = (
            piece == piece.lower()
            and piece not in others
            and not re.search(r"[\n\t]|▁▁", piece)
        )

        if is_byte or is_plain:
            yield piece, number

    yield "<end>", END
    yield "<padding>", PADDING


def store_pieces(
    weights: np.ndarray, pieces: list[tuple[str, int]], path: Path
) -> None:
    """Write down what the pieces mean.

    Args:
        weights: The numbers of all pieces
        pieces: Those that are needed
        path: The new database, see frigate/pictures/words.py
    """
    path.unlink(missing_ok=True)
    database = sqlite3.connect(path)
    database.execute("PRAGMA page_size = 4096")
    database.execute(
        "CREATE TABLE piece (text TEXT PRIMARY KEY, number INTEGER NOT NULL, "
        "meaning BLOB NOT NULL) WITHOUT ROWID"
    )
    # databases are smaller if everything comes in the right order
    pieces = sorted(pieces, key=lambda piece: piece[0].encode())

    for start in range(0, len(pieces), ROWS):
        part = pieces[start : start + ROWS]
        stored, scales = store_in_halves(weights[[number for _, number in part]])
        database.executemany(
            "INSERT INTO piece VALUES (?, ?, ?)",
            (
                (text, number, scale.astype("<f2").tobytes() + halves.tobytes())
                for (text, number), scale, halves in zip(part, scales, stored)
            ),
        )

    database.commit()
    database.close()


def check(path: Path, weights: Weights, meanings: np.ndarray) -> None:
    """Make sure that it tells different things apart.

    Args:
        path: The model
        weights: Those of the original one
        meanings: The numbers of all pieces
    """
    session = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
    found = []

    for ids in (EXAMPLE_IDS, EXAMPLE_IDS[:1] + EXAMPLE_IDS[2:], EXAMPLE_IDS[1:2]):
        numbers = [*ids, END] + [PADDING] * (LENGTH - len(ids) - 1)
        pieces = meanings[numbers][None].astype(np.float32)
        [[result]] = session.run(None, {"pieces": pieces})
        found.append(result)

    red_car, car, red = found

    if not red_car @ car > red_car @ red > 0 or not np.isclose(red @ red, 1, 1e-3):
        raise ValueError("It has become another model")


def main() -> None:
    model_path, tokenizer_path, directory = (Path(path) for path in sys.argv[1:])
    weights = Weights(model_path)
    meanings = weights.read("text_model.embeddings.token_embedding.weight")
    tokenizer = json.loads(tokenizer_path.read_text())
    pieces = list(find_pieces(tokenizer))

    if [dict(pieces)[piece] for piece in EXAMPLE] != list(EXAMPLE_IDS):
        raise ValueError("The pieces of words have other numbers")

    target = directory / "words.onnx"
    onnx.save(build(weights), target)
    check(target, weights, meanings)
    store_pieces(meanings, pieces, directory / "words.sqlite")
    model = target.read_bytes()
    description = {
        "id": hashlib.sha256(model).hexdigest()[:12],
        # numbers can only be compared with those of pictures of the same kind
        "kind": KIND,
        "file": target.name,
        "size": len(model),
        "pieces": "words.sqlite",
        "length": LENGTH,
        "numbers": NUMBERS,
    }
    (directory / "words.json").write_text(json.dumps(description))


if __name__ == "__main__":
    main()
