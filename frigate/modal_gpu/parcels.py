"""Finds packages that somebody has left or taken, on a machine at Modal.

Frigate uploads this together with program.py. It compares pictures from before and after
somebody was there. Viewing devices do the same, with the same model and limits, see
web/src/lib/package-recognition/. So it doesn't matter who has done it.
"""

import base64
import json
import math
import os
from threading import Lock
from typing import Any, NamedTuple

import cv2
import numpy as np
import on_kaggle
import people
import sessions

# left, top, right and bottom, as shares of the picture
Area = tuple[float, float, float, float]

# So large are the pictures that are compared, in pixels. All other sizes are for that
WIDTH = 640
# It takes so many of each time to tell what stays in its place
MIN_PICTURES = 3

# The middle one of several pictures shows a place without what moves there. Where they
# differ by more than this from it, nobody knows what it looks like
MAX_UNREST = 14.0

# The light may have changed, which is evened out with what's so far around a place
LIGHT_AREA = 61
LIGHT_OFFSET = 8.0
# A place has changed if it has another structure and also other colors, or if the colors
# are completely different
STRUCTURE_AREA = 9
STRUCTURE_OFFSET = 60.0
MAX_STRUCTURE = 0.5
COLOR_AREA = 5
MIN_COLOR = 12.0
MIN_COLOR_ALONE = 36.0

# what belongs together although there's a gap, and how large something is at least
GAP = 7
MIN_THICKNESS = 3
MIN_PIXELS = 60
# the same in times of somebody's height, and what's too large to be carried, by its box
MIN_SIZE = 0.12
MAX_SIZE = 0.65
# Something can only be new if it's the only thing there that has changed. So most of what's
# around it has to look like before, and most of its own place has to be visible
RING = 0.35
MIN_RING = 6
MIN_CALM = 0.75
MIN_KNOWN = 0.8

# the model gets to see this much around a place, but at least so many pixels
GROW = 1.5
MIN_CROP = 48
GRAY = 127

# Frigate doesn't take more of them
MAX_PLACES = 12


class Place(NamedTuple):
    """A part of the picture that has changed, in pixels."""

    left: int
    top: int
    right: int
    bottom: int


class Judge:
    """Tells how much parts of pictures look like a package or a bag."""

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
        self.side = 0
        # what fits to packages, and what to everything else
        self.packages = self.others = np.empty(0)

    def judge(self, parts: list[np.ndarray]) -> list[float]:
        """Tell for each part how certain it is that it shows one, from 0 to 1."""
        self._load()
        assert self.model is not None
        pictures = np.concatenate([_get_ready(part, self.side) for part in parts])
        [numbers] = self.model.run(pictures)
        difference = _add_up(numbers @ self.packages.T) - _add_up(
            numbers @ self.others.T
        )
        certainty: list[float] = (1 / (1 + np.exp(-difference))).tolist()
        return certainty

    def _load(self) -> None:
        with self.lock:
            if self.model is not None:
                return

            with open(os.path.join(self.directory, "pictures.json")) as file:
                about = json.load(file)

            self.side = about["side"]
            packages = about["packages"]
            self.packages = _unpack(packages["numbers"]) * about["scale"]
            self.others = _unpack(packages["numbers_of_others"]) * about["scale"]
            gray = np.zeros((1, 3, self.side, self.side), np.float32)
            self.model = sessions.load(
                os.path.join(self.directory, about["file"]), self.provider, gray
            )


def _unpack(words: list[str]) -> np.ndarray:
    """Read the numbers of words, which are stored as whole ones."""
    numbers = np.stack(
        [np.frombuffer(base64.b64decode(word), np.int8) for word in words]
    ).astype(np.float32)
    normal: np.ndarray = numbers / np.linalg.norm(numbers, axis=1, keepdims=True)
    return normal


def _add_up(scores: np.ndarray) -> np.ndarray:
    """Tell how much something fits to one of several words, as a logarithm."""
    best = scores.max(axis=1)
    total: np.ndarray = best + np.log(np.exp(scores - best[:, None]).sum(axis=1))
    return total


def _get_ready(part: np.ndarray, side: int) -> np.ndarray:
    """Turn a square with blue, green and red into what the model wants."""
    picture = cv2.resize(part, (side, side), interpolation=cv2.INTER_CUBIC)
    values: np.ndarray = picture[:, :, ::-1].astype(np.float32) / 127.5 - 1
    return values.transpose(2, 0, 1)[None]


def steady(pictures: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Get what a place looks like without what moves there.

    Args:
        pictures: Several ones, all of the same size

    Returns:
        The picture, and where that's known for sure
    """
    everything = np.stack(pictures).astype(np.float32)
    middle = np.median(everything, axis=0)
    unrest = np.median(np.abs(everything - middle).max(axis=3), axis=0)
    return middle, unrest <= MAX_UNREST


def _average(values: np.ndarray, side: int) -> np.ndarray:
    """Get the mean of a square around each pixel."""
    means: np.ndarray = cv2.boxFilter(values, -1, (side, side))
    return means


def find_changed(before: np.ndarray, after: np.ndarray, known: np.ndarray) -> Any:
    """Tell where something else is than before, whatever the light does."""
    before = np.where(known[..., None], before, 0).astype(np.float32)
    after = np.where(known[..., None], after, 0).astype(np.float32)
    share = np.maximum(_average(known.astype(np.float32), LIGHT_AREA), 1e-3)
    lights = [
        _average(picture.mean(axis=2), LIGHT_AREA) / share + LIGHT_OFFSET
        for picture in (before, after)
    ]
    after = after * (lights[0] / lights[1])[..., None]
    before, after = (cv2.GaussianBlur(p, (9, 9), 1) for p in (before, after))
    color = _average(np.abs(before - after).max(axis=2), COLOR_AREA)

    one, other = before.mean(axis=2), after.mean(axis=2)
    mean, other_mean = _average(one, STRUCTURE_AREA), _average(other, STRUCTURE_AREA)
    variance = _average(one * one, STRUCTURE_AREA) - mean * mean
    other_variance = _average(other * other, STRUCTURE_AREA) - other_mean * other_mean
    common = _average(one * other, STRUCTURE_AREA) - mean * other_mean
    structure = (2 * common + STRUCTURE_OFFSET) / (
        variance + other_variance + STRUCTURE_OFFSET
    )
    return known & (
        ((structure < MAX_STRUCTURE) & (color > MIN_COLOR)) | (color > MIN_COLOR_ALONE)
    )


def find_places(
    changed: np.ndarray, known: np.ndarray, areas: list[Area], tall: float
) -> list[Place]:
    """Find what somebody could have left or taken.

    Args:
        changed: Where something else is than before
        known: Where both pictures are reliable
        areas: Where somebody could reach to
        tall: How high somebody is, as a share of the picture's height

    Returns:
        The largest ones first
    """
    height, width = changed.shape
    reach = np.zeros_like(changed)

    for left, top, right, bottom in areas:
        reach[
            int(top * height) : int(bottom * height) + 1,
            int(left * width) : int(right * width) + 1,
        ] = True

    spots = (changed & reach).astype(np.uint8)
    spots = cv2.morphologyEx(spots, cv2.MORPH_CLOSE, np.ones((GAP, GAP), np.uint8))
    spots = cv2.morphologyEx(
        spots, cv2.MORPH_OPEN, np.ones((MIN_THICKNESS, MIN_THICKNESS), np.uint8)
    )
    _, _, found, _ = cv2.connectedComponentsWithStats(spots)
    size = tall * height
    places = []

    for left, top, w, h, pixels in sorted(found[1:].tolist(), key=lambda s: -s[4]):
        place = Place(left, top, left + w, top + h)

        if (
            pixels >= max(MIN_PIXELS, (MIN_SIZE * size) ** 2)
            and w * h < MAX_SIZE * size**2
            and _is_alone(place, known, known & ~changed)
        ):
            places.append(place)

    return places[:MAX_PLACES]


def _is_alone(place: Place, known: np.ndarray, calm: np.ndarray) -> bool:
    """Whether a place is visible, and almost nothing around it has changed."""
    left, top, right, bottom = place
    ring = max(MIN_RING, int(RING * max(right - left, bottom - top)))
    wide = (
        slice(max(0, top - ring), bottom + ring),
        slice(max(0, left - ring), right + ring),
    )
    inside = (slice(top, bottom), slice(left, right))
    around = calm[wide].sum() - calm[inside].sum()
    pixels = calm[wide].size - calm[inside].size
    return bool(
        known[inside].mean() >= MIN_KNOWN and pixels and around >= MIN_CALM * pixels
    )


def find_square(place: Place) -> tuple[int, int, int]:
    """Get the left and upper side of a square around a place, and its size."""
    left, top, right, bottom = place
    size = max((right - left) * GROW, (bottom - top) * GROW, MIN_CROP)
    x, y = (left + right - size) / 2, (top + bottom - size) / 2
    # like browsers do that
    return math.floor(x + 0.5), math.floor(y + 0.5), math.floor(size + 0.5)


def cut_out(picture: np.ndarray, place: Place) -> np.ndarray:
    """Cut a square out around a place. What's outside of the picture is gray."""
    x0, y0, side = find_square(place)
    square = np.full((side, side, 3), GRAY, np.uint8)
    part = picture[max(0, y0) : max(0, y0 + side), max(0, x0) : max(0, x0 + side)]
    square[
        max(0, -y0) : max(0, -y0) + part.shape[0],
        max(0, -x0) : max(0, -x0) + part.shape[1],
    ] = part.round().clip(0, 255).astype(np.uint8)
    return square


def compare(
    judge: Judge,
    before: list[np.ndarray],
    after: list[np.ndarray],
    areas: list[Area],
    tall: float,
) -> list[dict[str, Any]]:
    """Find the places that have changed, and tell what they look like.

    Args:
        judge: Knows what packages look like
        before: Pictures from before somebody came, in the size for that
        after: Pictures from after they had left
        areas: Where they could reach to
        tall: How high they are, as a share of the picture's height

    Returns:
        Each place as Frigate wants it, see frigate/parcels/answers.py
    """
    (old, was_known), (new, is_known) = steady(before), steady(after)
    known = was_known & is_known
    places = find_places(find_changed(old, new, known), known, areas, tall)

    if not places:
        return []

    certainty = judge.judge(
        [cut_out(picture, place) for place in places for picture in (old, new)]
    )
    height, width = old.shape[:2]
    return [
        {
            "box": [
                place.left / width,
                place.top / height,
                place.right / width,
                place.bottom / height,
            ],
            "before": round(certainty[2 * number], 4),
            "after": round(certainty[2 * number + 1], 4),
        }
        for number, place in enumerate(places)
    ]


def look_at_visit(judge: Judge, body: bytes) -> list[dict[str, Any]] | None:
    """Find out what somebody has left or taken.

    Args:
        judge: Knows what packages look like
        body: The package, see frigate/parcels/package.py

    Returns:
        The places that have changed, or None if too little can be decoded
    """
    header, position = on_kaggle.read_header(body)
    video = header["video"]
    description = base64.b64decode(video["description"])
    sides = []

    for name in ("before", "after"):
        pictures = []

        for size in header[name]:
            pictures.append(body[position : position + size])
            position += size

        sides.append(
            [
                _shrink(people.to_picture(frame))
                for _, frame in on_kaggle.decode_fast(
                    video["codec"], description, pictures
                )
            ]
        )

    if min(len(side) for side in sides) < MIN_PICTURES:
        return None

    before, after = sides
    return compare(judge, before, after, header["areas"], header["height"])


def _shrink(picture: np.ndarray) -> np.ndarray:
    height, width = picture.shape[:2]
    small: np.ndarray = cv2.resize(
        picture,
        (WIDTH, round(height * WIDTH / width)),
        interpolation=cv2.INTER_AREA if width > WIDTH else cv2.INTER_LINEAR,
    )
    return small
