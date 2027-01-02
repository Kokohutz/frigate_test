"""Gets words ready for the model that turns them into numbers.

The model works on the devices of those who search. What each piece of a word means takes up
more than the whole rest of it, so that stays here, in a database that
docker/main/build_word_model.py makes. Nothing is calculated, and it isn't kept in memory.
"""

import json
import logging
import os
import sqlite3
from contextlib import closing
from functools import lru_cache
from typing import Any

import numpy as np

from frigate.const import BROWSER_MODELS_DIR
from frigate.pictures.model import get_picture_model

logger = logging.getLogger(__name__)

DESCRIPTION = "words.json"
# longer ones don't say more, as the model only looks at the first 64 pieces
MAX_TEXT = 200
# how spaces look in pieces
SPACE = "▁"
# so many numbers have a common scale
BLOCK = 32


@lru_cache(maxsize=1)
def get_word_model() -> dict[str, Any] | None:
    """Describe the model, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, DESCRIPTION)) as f:
            model: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Nobody can search by words without the model: %s", e)
        return None

    pictures = get_picture_model()

    if pictures is None or pictures["kind"] != model["kind"]:
        logger.warning("The models for words and pictures don't belong together")
        return None

    # browsers keep the file for a year, unless its address changes
    model["file"] = f"{model['file']}?v={model['id']}"
    return model


def simplify(text: str) -> str:
    """Write a text like the model knows it, so that the same one is only looked at once."""
    return " ".join(text.lower().split())[:MAX_TEXT].strip()


class Dictionary:
    """Looks up pieces of words."""

    def __init__(self, database: sqlite3.Connection) -> None:
        self.database = database
        self.known: dict[str, int | None] = {}

    def find(self, piece: str) -> int | None:
        """Get the number of a piece, or None if there's none like that."""
        if piece not in self.known:
            row = self.database.execute(
                "SELECT number FROM piece WHERE text = ?", (piece,)
            ).fetchone()
            self.known[piece] = row[0] if row else None

        return self.known[piece]

    def read(self, piece: str) -> np.ndarray:
        """Get the numbers that tell what a piece means."""
        [stored] = self.database.execute(
            "SELECT meaning FROM piece WHERE text = ?", (piece,)
        ).fetchone()
        return _unpack(stored)


def _unpack(stored: bytes) -> np.ndarray:
    """Read numbers that take up half a byte each, after the scales of their blocks."""
    # each block takes up 2 bytes for its scale, and then half a byte for each number
    count = len(stored) // (2 + BLOCK // 2)
    scales = np.frombuffer(stored, "<f2", count).astype("<f4")
    pairs = np.frombuffer(stored, np.uint8, offset=2 * count)
    steps = np.stack([pairs & 15, pairs >> 4], axis=1).reshape(count, BLOCK)
    numbers: np.ndarray = (steps.astype("<f4") - 8) * scales[:, None]
    return numbers.reshape(-1)


def split(text: str, dictionary: Dictionary) -> list[str]:
    """Split a text into the pieces that the model knows.

    Args:
        text: A simplified one
        dictionary: Knows all pieces

    Returns:
        Words if they're common, otherwise parts of them, letters or single bytes
    """
    pieces = list(text.replace(" ", SPACE))

    while True:
        # the more common two pieces are together, the lower is the number of both
        pairs = [
            (number, place)
            for place in range(len(pieces) - 1)
            if (number := dictionary.find(pieces[place] + pieces[place + 1]))
            is not None
        ]

        if not pairs:
            break

        _, place = min(pairs)
        pieces[place : place + 2] = [pieces[place] + pieces[place + 1]]

    return [
        part
        for piece in pieces
        for part in (
            [piece]
            if dictionary.find(piece) is not None
            else [f"<0x{byte:02X}>" for byte in piece.encode()]
        )
    ]


def look_up(text: str) -> bytes | None:
    """Get what the model wants to know about a text.

    Args:
        text: Any one

    Returns:
        The numbers (float32, little endian) of its pieces one after the other, then of the
        end and of what fills up the rest. None if this installation has no model
    """
    model = get_word_model()

    if model is None:
        return None

    path = os.path.join(BROWSER_MODELS_DIR, model["pieces"])

    with closing(
        sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    ) as database:
        dictionary = Dictionary(database)
        pieces = split(simplify(text), dictionary)[: model["length"] - 1]
        return np.stack(
            [dictionary.read(piece) for piece in (*pieces, "<end>", "<padding>")]
        ).tobytes()
