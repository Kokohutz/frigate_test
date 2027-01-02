"""Compares pictures with words, and with each other.

A model has turned each of them into numbers, which are the direction in which it sees it.
The closer two directions are, the better both fit together.
"""

import math
import re
from collections.abc import Iterator, Sequence
from typing import NamedTuple, cast

import numpy as np
from peewee import Expression, fn

from frigate.models import Event, PictureMeaning
from frigate.pictures.model import get_picture_model

NUMBERS = 768
# what's read from the database at once
CHUNK = 4096
# shorter ones are in nearly every description, like a, of and in
MIN_WORD = 3
# Nobody looks at more of them
MAX_FOUND = 200

# The model tells how likely words and a picture belong together. That's often very little
# even if they do. With 4,100 pictures of people and vehicles, the best one for something
# that was there had at least 0.014 ("a man", "a person looking at a phone"). For what
# wasn't there, it had 0.010 at most (a ladder), and mostly less than 0.004 (dogs, cats,
# foxes, birds, trees, snow)
MIN_PROBABILITY = 0.004


class Found(NamedTuple):
    """A tracked object that fits."""

    event: str
    # from 0 to 1. Between two pictures, it's how alike they are
    score: float


def is_valid(numbers: bytes) -> bool:
    """Whether these are the numbers of a picture or of words, a signed byte each."""
    return len(numbers) == NUMBERS and any(numbers)


def find_by_words(
    numbers: bytes, kind: str, conditions: Sequence[Expression]
) -> list[Found]:
    """Find what fits to words.

    Args:
        numbers: Those of the words
        kind: The model that they are from
        conditions: Which tracked objects matter

    Returns:
        The best ones first. Nothing if there's nothing like that
    """
    model = get_picture_model()

    if model is None or model["kind"] != kind:
        return []

    least = _to_likeness(MIN_PROBABILITY, model["scale"], model["bias"])
    return [
        Found(id, _to_probability(likeness, model["scale"], model["bias"]))
        for id, likeness in _find(numbers, kind, conditions, least)
    ]


def find_by_description(text: str, conditions: Sequence[Expression]) -> list[Found]:
    """Find tracked objects whose description has all the words of a text.

    Args:
        text: What somebody searches for
        conditions: Which tracked objects matter

    Returns:
        The latest ones first
    """
    words = [word for word in text.split() if len(word) >= MIN_WORD]

    if not words:
        return []

    description = fn.json_extract(Event.data, "$.description")
    query = (
        Event.select(Event.id)
        .where(
            *conditions,
            description.is_null(False),
            # somebody who carries something isn't a car
            *(
                description.regexp(rf"(?i)\b{re.escape(word)}s?\b")
                if word.isascii()
                # in some languages, there's nothing between words
                else description.contains(word)
                for word in words
            ),
        )
        .order_by(Event.start_time.desc())
        .limit(MAX_FOUND)
    )
    return [Found(event.id, 1) for event in query]


def find_similar(id: str, conditions: Sequence[Expression]) -> list[Found] | None:
    """Find what looks like a tracked object.

    Args:
        id: The tracked object
        conditions: Which other ones matter

    Returns:
        The best ones first, which doesn't include itself. None if nobody has looked at
        it yet
    """
    meaning = PictureMeaning.get_or_none(PictureMeaning.event == id)

    # the picture of some can't be read
    if meaning is None or meaning.numbers is None:
        return None

    return [
        Found(other, likeness)
        for other, likeness in _find(
            bytes(meaning.numbers), meaning.kind, [*conditions, Event.id != id], 0
        )
    ]


def _find(
    numbers: bytes, kind: str, conditions: Sequence[Expression], least: float
) -> list[tuple[str, float]]:
    """Get the closest ones and how close they are, at most 1."""
    wanted = np.frombuffer(numbers, np.int8).astype(np.float32)
    wanted /= np.linalg.norm(wanted)
    best: list[tuple[str, float]] = []

    for ids, stored in _read(kind, conditions):
        length = np.sqrt(np.einsum("ij,ij->i", stored, stored))
        likeness = stored @ wanted / length
        places = np.flatnonzero(likeness >= least)
        best += [(ids[place], float(likeness[place])) for place in places]
        best.sort(key=lambda found: -found[1])
        del best[MAX_FOUND:]

        if len(best) == MAX_FOUND:
            least = max(least, best[-1][1])

    return best


def _read(
    kind: str, conditions: Sequence[Expression]
) -> Iterator[tuple[list[str], np.ndarray]]:
    """Read the numbers of many pictures, without having all in memory at the same time."""
    query = (
        PictureMeaning.select(PictureMeaning.event, PictureMeaning.numbers)
        .join(Event, on=(Event.id == PictureMeaning.event))
        .where(
            PictureMeaning.kind == kind,
            PictureMeaning.numbers.is_null(False),
            *conditions,
        )
        .tuples()
        .iterator()
    )
    ids: list[str] = []
    numbers: list[bytes] = []

    for id, stored in query:
        ids.append(id)
        numbers.append(bytes(stored))

        if len(ids) == CHUNK:
            yield ids, _unpack(numbers)
            ids, numbers = [], []

    if ids:
        yield ids, _unpack(numbers)


def _unpack(numbers: list[bytes]) -> np.ndarray:
    return cast(
        np.ndarray,
        np.frombuffer(b"".join(numbers), np.int8)
        .reshape(-1, NUMBERS)
        .astype(np.float32),
    )


def _to_probability(likeness: float, scale: float, bias: float) -> float:
    return 1 / (1 + math.exp(-(scale * likeness + bias)))


def _to_likeness(probability: float, scale: float, bias: float) -> float:
    return (math.log(probability / (1 - probability)) - bias) / scale
