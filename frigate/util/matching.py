"""Finds out which boxes show the same object."""

from collections.abc import Sequence

from frigate.util.image import intersection_over_union

Box = tuple[int, int, int, int]

# overlap at which two boxes show the same object
SAME_OBJECT_IOU = 0.6
# how many times its own size an object may be from where it was expected
FOUND_DISTANCE = 1.5


def distance(box: Box, expected: Box) -> float:
    """How far a box is from where it was expected, in sizes of the expected box.

    Goes by the bottom center, like the tracker, since that is where an object
    meets the ground.
    """
    dx = (box[0] + box[2] - expected[0] - expected[2]) / 2
    dy = box[3] - expected[3]
    return max(
        abs(dx) / max(1, expected[2] - expected[0]),
        abs(dy) / max(1, expected[3] - expected[1]),
    )


def pair_up(
    expected: Sequence[tuple[str | None, Box]], found: Sequence[tuple[str, Box]]
) -> dict[int, int]:
    """Find out which of the found objects are the expected ones.

    Args:
        expected: Labels and boxes of known objects, None if the label isn't known
        found: Labels and boxes of what was found

    Returns:
        The index of the found object for each expected one that was found
    """
    fits = sorted(
        (how_far, i, j)
        for i, (label, box) in enumerate(expected)
        for j, (other, area) in enumerate(found)
        if (label is None or label == other)
        and (how_far := distance(area, box)) <= FOUND_DISTANCE
    )
    pairs: dict[int, int] = {}
    used: set[int] = set()

    for _, i, j in fits:
        if i in pairs or j in used:
            continue

        pairs[i] = j
        # overlapping regions can each have found the same object
        used.update(
            k
            for k, (other, area) in enumerate(found)
            if k == j
            or (
                other == found[j][0]
                and intersection_over_union(area, found[j][1]) >= SAME_OBJECT_IOU
            )
        )

    return pairs
