"""Tells what vehicles and animals look like, by what a model has found in their pictures.

The server only compares numbers. Those of the words come with the model, as they are the
same for everybody.
"""

from functools import lru_cache
from typing import Any, NamedTuple, cast

import cv2
import numpy as np

from frigate.names.kinds import LABELS, VEHICLES, kind_of
from frigate.pictures.answers import unpack
from frigate.pictures.kinds import ANIMAL, COLOR, LOOKS, TYPE
from frigate.pictures.model import get_picture_model

# It was right about 91.5 % of the colors of 1,737 vehicles and about 94.5 % of the types
# of 1,050 of them if it was that certain, which it was for 62 % and 71 %. Of 515 animals,
# most of them at night, it knew 40 %, and 95 % of these were right
MIN_CERTAINTY = 0.8

# the color of boats, trains and bicycles wasn't tried out
WITH_COLOR = frozenset(
    (
        *("car", "vehicle", "truck", "van", "bus", "school_bus", "garbage_truck"),
        "motorcycle",
    )
)
WITH_TYPE = frozenset(("car", "vehicle", "truck", "van", "bus"))

# In the dark, most cameras only show gray. If a picture has less color than that, from 0
# to 255, nothing in it has a color that's worth telling. Of the 515 pictures of animals,
# 211 had less than 2, and only 3 something between that and 6
MIN_COLOR = 4.0


class _Words(NamedTuple):
    """Everything that something can be, and the numbers of it."""

    labels: list[str]
    numbers: np.ndarray


def groups_for(label: str) -> list[str]:
    """Get what can be told about something that was detected."""
    if kind_of(label) == VEHICLES:
        return [
            group
            for group, labels in ((COLOR, WITH_COLOR), (TYPE, WITH_TYPE))
            if label in labels
        ]

    return [ANIMAL] if label in LABELS["animals"] else []


def tell(label: str, numbers: bytes, picture: bytes | None) -> dict[str, str]:
    """Tell what something looks like.

    Args:
        label: What was detected
        numbers: What a model has found in its picture
        picture: The picture itself, which may have no colors. None if it's gone

    Returns:
        What's certain enough, which is often nothing
    """
    found = {}

    for group in groups_for(label):
        if group == COLOR and (picture is None or not has_color(picture)):
            continue

        if (look := _choose(group, numbers)) is not None:
            found[group] = look

    return found


def has_color(picture: bytes) -> bool:
    """Tell whether a picture isn't only gray."""
    # None if it's broken, although OpenCV says something else
    pixels: Any = cv2.imdecode(np.frombuffer(picture, np.uint8), cv2.IMREAD_COLOR)

    if pixels is None:
        return False

    return bool(np.ptp(pixels.astype(np.int16), axis=2).mean() >= MIN_COLOR)


def _choose(group: str, numbers: bytes) -> str | None:
    """Get what fits best, or None if that isn't certain or nothing of the list."""
    model = get_picture_model()
    words = _get_words(model["id"]).get(group) if model else None

    if model is None or words is None:
        return None

    picture = np.frombuffer(numbers, np.int8).astype(np.float32)
    fits = words.numbers @ picture * (model["scale"] / np.linalg.norm(picture))
    shares = np.exp(fits - fits.max())
    shares /= shares.sum()
    # several kinds of cars are one here
    total = {
        label: float(shares[[other == label for other in words.labels]].sum())
        for label in set(words.labels)
    }
    best = max(total, key=lambda label: total[label])
    # something else, like a person, only says that it's none of them
    return best if total[best] >= MIN_CERTAINTY and best in LOOKS[group] else None


@lru_cache(maxsize=1)
def _get_words(model_id: str) -> dict[str, _Words]:
    """Read the numbers of all words, which belong to a model."""
    model: dict[str, Any] = get_picture_model() or {}
    return {
        group: _Words(
            words["labels"],
            np.stack([_read(numbers) for numbers in words["numbers"]]),
        )
        for group, words in model.get("looks", {}).items()
    }


def _read(numbers: str) -> np.ndarray:
    direction = np.frombuffer(cast(bytes, unpack(numbers)), np.int8).astype(np.float32)
    return cast(np.ndarray, direction / np.linalg.norm(direction))
