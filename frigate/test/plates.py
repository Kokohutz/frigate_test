"""Looks at license plates like those of the model, for tests."""

import numpy as np

from frigate.plates.reading import CHARACTERS, MAX_LENGTH, Look


def look(text: str, width: float = 80, sure: float = 0.99, **others) -> Look:
    """Tell what the model would say about a picture of a plate.

    Args:
        text: What it seems to say
        width: How wide it is, in pixels
        sure: How certain the model is about each character
        others: For places like p2, how likely another character is there, for example
            p2=("8", 0.4)
    """
    shares = np.zeros((MAX_LENGTH, len(CHARACTERS)), np.float32)

    for place, character in enumerate(text.ljust(MAX_LENGTH, "_")):
        shares[place] = (1 - sure) / (len(CHARACTERS) - 1)
        shares[place, CHARACTERS.index(character)] = sure

    for place, (character, share) in others.items():
        row = shares[int(place[1:])]
        row *= (1 - share) / row.sum()
        row[CHARACTERS.index(character)] += share

    return Look(shares, width)
