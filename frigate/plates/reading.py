"""Finds out what a license plate says, after others have looked at pictures of it.

A model tells for each place on a plate how likely each character is. In a single picture,
it may be certain and wrong, above all if the plate is small or blurred. Several pictures
of the same vehicle hardly ever have the same mistake in them, so they vote.

Some characters look so alike that not even people can tell them apart from a distance, and
on some plates they are the same. So O, Q and D count as 0 when plates are compared, I
counts as 1, and B as 8.
"""

import re
from collections.abc import Mapping, Sequence
from typing import NamedTuple, TypeVar

import numpy as np

# what the model knows, in its order. The last one stands for a place that's empty
CHARACTERS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"
EMPTY = "_"
# so many characters a plate can have at most
MAX_LENGTH = 10

ALIKE = {"O": "0", "Q": "0", "D": "0", "I": "1", "B": "8"}
_TO_POOLED = str.maketrans(ALIKE)
# which characters to add up so that those that look alike count as the same
_POOL = np.array(
    [
        [a.translate(_TO_POOLED) == b.translate(_TO_POOLED) for b in CHARACTERS]
        for a in CHARACTERS
    ],
    np.float32,
)

# however certain the model is, this share is left for every other character
FLOOR = 0.003
LOWEST = float(np.log(FLOOR))

# Somebody who watches a parked car sees the same mistake again and again. So no more
# pictures than that count, which is how many it was measured with
MAX_VOTES = 5.0

# From here on it's certain what a plate says, if it's wide enough in one of the pictures,
# in pixels
SURE = 0.9
MIN_WIDTH = 50.0

# A plate that somebody has given a name to may be this much less likely than what the
# pictures say, as the difference of the logarithms
MAX_DIFFERENCE = 4.0

Key = TypeVar("Key")


class Look(NamedTuple):
    """What a model says about one picture of a plate."""

    # how likely each character is at each place
    shares: np.ndarray
    # how wide the plate was, in pixels
    width: float


class Reading(NamedTuple):
    """What several pictures of the same plate say together."""

    text: str
    # how certain the least certain character is, from 0 to 1. It doesn't matter which one
    # it is of those that look alike
    certainty: float
    # The average logarithm of how likely each character is at each place. The wider the
    # plate is in a picture, the more that one counts
    evidence: np.ndarray
    # for how many pictures this stands that show it as large as the best one does
    votes: float
    # how wide it is in the best one
    width: float

    @property
    def is_sure(self) -> bool:
        return self.certainty >= SURE and self.width >= MIN_WIDTH


def normalize(text: str) -> str:
    """Leave out everything that the model doesn't know, like spaces and dashes."""
    return re.sub("[^0-9A-Z]", "", text.upper())


def pool(text: str) -> str:
    """Write a text so that it's the same for plates that can't be told apart."""
    return text.translate(_TO_POOLED)


def read(looks: Sequence[Look], former: Reading | None = None) -> Reading | None:
    """Find out what a plate says.

    Args:
        looks: What the model says about some pictures of it
        former: What others have said

    Returns:
        What it says most likely, or None if nobody can read anything
    """
    if not looks:
        return former

    widths = [look.width for look in looks]
    logs = [np.log(np.maximum(look.shares, FLOOR)) for look in looks]
    votes = [1.0] * len(looks)
    texts = {_spell(look.shares) for look in looks}

    if former is not None:
        widths.append(former.width)
        logs.append(former.evidence)
        votes.append(former.votes)
        texts.add(former.text)

    texts.discard("")

    if not texts:
        return None

    width = max(widths)
    weights = np.array(votes) * (np.array(widths) / width) ** 2
    total = min(MAX_VOTES, float(weights.sum()))
    evidence = np.average(logs, axis=0, weights=weights).astype(np.float32)
    # one picture may have lost a character, and then all others after it are at another
    # place. So only what was read as a whole comes into question
    text = max(sorted(texts), key=lambda text: _rate(evidence, text))
    return Reading(text, _get_certainty(evidence, total, text), evidence, total, width)


def find_known(reading: Reading, known: Mapping[Key, str]) -> Key | None:
    """Find out which one of the plates it is that somebody knows.

    Args:
        reading: What the pictures say
        known: What each of them says

    Returns:
        The one it is for certain, or None if it's none of them, or more than one
    """
    if reading.width < MIN_WIDTH:
        return None

    pooled = _pool(_sharpen(reading.evidence, reading.votes))
    best = float(pooled.max(1).sum())
    found = [
        key
        for key, text in known.items()
        if best - _rate(pooled, text) <= MAX_DIFFERENCE
    ]
    exact = [key for key in found if pool(known[key]) == pool(reading.text)]
    found = exact or found
    return found[0] if len(found) == 1 else None


def _spell(shares: np.ndarray) -> str:
    """Get the most likely character of each place."""
    return "".join(CHARACTERS[i] for i in shares.argmax(1)).replace(EMPTY, "")


def _places(text: str) -> tuple[np.ndarray, list[int]]:
    """Tell where a text has which character."""
    padded = text[:MAX_LENGTH].ljust(MAX_LENGTH, EMPTY)
    return np.arange(MAX_LENGTH), [CHARACTERS.index(character) for character in padded]


def _rate(logs: np.ndarray, text: str) -> float:
    """Tell how likely a text is, as the sum of the logarithms of its characters."""
    return float(logs[_places(text)].sum())


def _sharpen(evidence: np.ndarray, votes: float) -> np.ndarray:
    """Get how likely each character is after all pictures.

    Pictures of the same moment tend to have the same mistakes. So four of them only count
    as much as two that have nothing to do with each other.
    """
    logs = evidence * np.sqrt(votes)
    shares = np.exp(logs - logs.max(1, keepdims=True))
    result: np.ndarray = shares / shares.sum(1, keepdims=True)
    return result


def _pool(shares: np.ndarray) -> np.ndarray:
    """Add up the characters that look alike, and take the logarithm."""
    result: np.ndarray = np.log(np.maximum(shares @ _POOL, FLOOR))
    return result


def _get_certainty(evidence: np.ndarray, votes: float, text: str) -> float:
    return float((_sharpen(evidence, votes) @ _POOL)[_places(text)].min())
