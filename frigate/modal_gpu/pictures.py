"""Tells what pictures show, on a machine at Modal.

Frigate uploads this together with program.py. Viewing devices do the same with the same
model, see web/src/lib/picture-search/. So it doesn't matter who has done it.
"""

import base64
import json
import os
from threading import Lock
from typing import Any

import cv2
import numpy as np
import on_kaggle
import sessions

# the rest of the square that the model looks at
GRAY = 127


class Describer:
    """Turns pictures into numbers, which can be compared with those of words."""

    def __init__(self, directory: str, provider: str) -> None:
        """Only remember where the model is, as it's loaded once it's needed.

        Args:
            directory: Where its files are
            provider: What should calculate it, if it can
        """
        self.directory = directory
        self.provider = provider
        self.lock = Lock()
        self.model: sessions.Model | None = None
        # what Frigate has written down about it
        self.about: dict[str, Any] = {}

    @property
    def side(self) -> int:
        """How large the squares are that it looks at, in pixels."""
        self._load()
        side: int = self.about["side"]
        return side

    def describe(self, squares: np.ndarray) -> np.ndarray:
        """Get the numbers of some pictures.

        Args:
            squares: Their red, green and blue values from -1 to 1

        Returns:
            A row of numbers for each, whose length is 1
        """
        self._load()
        assert self.model is not None
        numbers: np.ndarray = self.model.run(squares)[0]
        return numbers

    def _load(self) -> None:
        with self.lock:
            if self.model is not None:
                return

            with open(os.path.join(self.directory, "pictures.json")) as file:
                self.about = json.load(file)

            side = self.about["side"]
            self.model = sessions.load(
                os.path.join(self.directory, self.about["file"]),
                self.provider,
                np.zeros((1, 3, side, side), np.float32),
            )


def fit(picture: np.ndarray, side: int) -> np.ndarray:
    """Put a whole picture into the middle of a square.

    Args:
        picture: Its blue, green and red values
        side: How large the square is

    Returns:
        What the model wants
    """
    height, width = picture.shape[:2]
    share = side / max(height, width)
    width, height = max(1, round(width * share)), max(1, round(height * share))
    small = cv2.resize(
        picture,
        (width, height),
        interpolation=cv2.INTER_AREA if share < 1 else cv2.INTER_LINEAR,
    )
    square = np.full((side, side, 3), GRAY, np.uint8)
    left, top = (side - width) // 2, (side - height) // 2
    square[top : top + height, left : left + width] = small
    return to_values(square)


def to_values(square: np.ndarray) -> np.ndarray:
    """Turn a square with blue, green and red into what the model wants."""
    values: np.ndarray = square[:, :, ::-1].astype(np.float32) / 127.5 - 1
    return values.transpose(2, 0, 1)[None]


def look_at_pictures(describer: Describer, body: bytes) -> list[str | None]:
    """Tell what several pictures show.

    Args:
        describer: Knows how to do that
        body: The package, see frigate/pictures/describer.py

    Returns:
        The numbers of each one as signed bytes in Base64, or None if it can't be opened
    """
    header, position = on_kaggle.read_header(body)
    found: list[str | None] = []

    for size in header["pictures"]:
        data = np.frombuffer(body, np.uint8, size, position)
        position += size
        picture: np.ndarray | None = cv2.imdecode(data, cv2.IMREAD_COLOR)

        if picture is None:
            found.append(None)
            continue

        [numbers] = describer.describe(fit(picture, describer.side))
        stored = np.rint(numbers * (127 / np.abs(numbers).max())).astype(np.int8)
        found.append(base64.b64encode(stored.tobytes()).decode())

    return found
