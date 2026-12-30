"""Runs models from the library: gets pictures ready, and turns results into boxes.

This also runs on the GPU at Modal, where there's nothing else of Frigate, so it only
needs NumPy and OpenCV. web/src/lib/model-library/decode.ts does the same in browsers, and both have
to give the same results.
"""

from collections.abc import Mapping
from typing import Any

import cv2
import numpy as np

# the label's number, the score, and the sides of the box as shares of the picture
Found = list[float]

# of those with the same label, only the surest one stays if they overlap this much
MAX_OVERLAP = 0.6
# YOLO models have thousands of places, but there are never that many things
MAX_CANDIDATES = 300


# what YOLO models are used to see around a picture that doesn't fill the input
YOLO_FILL = 114 / 255
YOLO_FAMILIES = ("yolo", "yolo_v5", "finished")


def prepare(
    spec: Mapping[str, Any], picture: np.ndarray
) -> tuple[np.ndarray, tuple[float, float]]:
    """Get a picture ready for a model.

    Args:
        spec: How to use the model, see kinds.py
        picture: Its colors as blue, green and red

    Returns:
        What to put in, and which shares of its width and height the picture fills
    """
    side_x, side_y = spec["width"], spec["height"]
    room_x, room_y = find_room(spec, picture.shape[1], picture.shape[0])
    small = cv2.resize(picture, (room_x, room_y), interpolation=cv2.INTER_AREA)
    fill = YOLO_FILL if spec["family"] in YOLO_FAMILIES else 0.0
    values = np.full((side_y, side_x, 3), fill, np.float32)
    values[:room_y, :room_x] = small[..., ::-1].astype(np.float32) / 255
    values = (values - np.float32(spec["mean"])) / np.float32(spec["deviation"])
    share = (room_x / side_x, room_y / side_y)
    return values.transpose(2, 0, 1)[None], share


def find_room(spec: Mapping[str, Any], width: int, height: int) -> tuple[int, int]:
    """Tell how many pixels of the input a picture fills, from the upper left corner."""
    side_x, side_y = spec["width"], spec["height"]
    max_stretch = spec["max_stretch"]

    if not max_stretch:
        return side_x, side_y

    excess = (side_x * height) / (side_y * width)
    return (
        max(1, int(side_x * min(1, max_stretch / excess) + 0.5)),
        max(1, int(side_y * min(1, max_stretch * excess) + 0.5)),
    )


def decode(
    spec: Mapping[str, Any],
    values: Mapping[str, np.ndarray],
    min_score: float,
    room: tuple[float, float] = (1.0, 1.0),
    max_found: int = 100,
) -> list[Found]:
    """Read the answers of a model about one picture.

    Args:
        spec: How to use the model, see kinds.py
        values: What came out, by name. The first dimension is for the picture
        min_score: How sure it has to be
        room: Which shares of the input the picture has filled
        max_found: How many objects to return at most

    Returns:
        The label's number, the score and the box of every object, the surest first
    """
    family = spec["family"]
    scores = values[spec["scores"]][0].astype(np.float32)
    boxes = values[spec["boxes"]][0].astype(np.float32)
    size = np.array([spec["width"], spec["height"]] * 2, np.float32)
    count = max((int(number) for number in spec["labels"]), default=0) + 1

    if family == "finished":
        labels, best = scores[:, 5].round().astype(int), scores[:, 4]
        sides = boxes[:, :4] / size
    elif family == "finished_queries":
        labels, best = scores[:, 5].round().astype(int), np.sqrt(scores[:, 4])
        sides = _to_sides(boxes[:, :4])
    else:
        if family == "yolo":
            # one row for each number
            sides = boxes[:4].T / size
            scores = scores[4 : 4 + count].T
        elif family == "yolo_v5":
            sides = boxes[:, :4] / size
            scores = scores[:, 5:] * scores[:, 4:5]
        elif family == "scored_queries":
            sides, scores = boxes[:, :4], scores[:, 4:]
        else:
            sides = boxes[:, :4]
            scores = _to_shares(scores, family == "queries_softmax")

        labels = scores.argmax(1)
        best = scores[np.arange(len(scores)), labels]

        if family in ("queries", "scored_queries"):
            # brings them to the same scale as the others, see decodeQueries()
            best = np.sqrt(best)

        sides = _to_sides(sides)

    # these comparisons are false for broken numbers as well
    chosen = np.flatnonzero((best >= min_score) & np.isfinite(sides).all(1))
    order = chosen[np.argsort(-best[chosen], kind="stable")][:MAX_CANDIDATES]
    sides = (sides / np.array([*room, *room], np.float32)).clip(0, 1)
    found: list[Found] = []

    for place in order:
        box = [float(side) for side in sides[place]]
        label = int(labels[place])

        if box[2] <= box[0] or box[3] <= box[1]:
            continue

        if all(
            label != other or _overlap(box, area) <= MAX_OVERLAP
            for other, _, *area in found
        ):
            found.append([label, min(1.0, float(best[place])), *box])

        if len(found) >= max_found:
            break

    return found


def _to_sides(boxes: np.ndarray) -> np.ndarray:
    x, y, width, height = boxes.T
    return np.stack([x - width / 2, y - height / 2, x + width / 2, y + height / 2], 1)


def _to_shares(logits: np.ndarray, is_softmax: bool) -> np.ndarray:
    if not is_softmax:
        shares: np.ndarray = 1 / (1 + np.exp(-logits.clip(-50, 50)))
        return shares

    powers = np.exp(logits - logits.max(1, keepdims=True))
    # the last one stands for nothing
    share: np.ndarray = (powers / powers.sum(1, keepdims=True))[:, :-1]
    return share


def _overlap(a: list[float], b: list[float]) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])

    if width <= 0 or height <= 0:
        return 0

    both = width * height
    areas = sum((box[2] - box[0]) * (box[3] - box[1]) for box in (a, b))
    return both / (areas - both)
