"""Where to look closer at the pictures of a recording.

A model shrinks every picture to its own small size, so not much remains of somebody far
away. The recorder has noted where something moved. These parts deserve a look of their
own, in which nothing gets lost.
"""

import numpy as np

# how the recorder divides a picture to note where something moved
GRID = 16

# the size in which the models look at a picture
MODEL_SIDE = 640
MAX_LOOKS = 4

# as shares of the picture's width and height: left, top, right, bottom
Area = tuple[float, float, float, float]
WHOLE_PICTURE: Area = (0.0, 0.0, 1.0, 1.0)

# a picture that's hardly larger than this shows nothing more from close up
MIN_ZOOM = 1.4
# what moves near the border of a closer look may be cut off
MARGIN = 0.06
# larger parts show less, but it's not worth a tiny one to miss much of what moved
MIN_COVERED = 0.95
SIDE_STEP = 1.3


def choose_looks(motion: dict[str, int] | None, width: int, height: int) -> list[Area]:
    """Decide which parts of the pictures to look at.

    Args:
        motion: How much moved in each cell of the grid, by its number as text
        width: Width of the pictures in pixels
        height: Height of the pictures in pixels

    Returns:
        The whole picture, and squares around what moved if they show more
    """
    looks = [WHOLE_PICTURE]
    cells = np.zeros((GRID, GRID), dtype=bool)

    for number in motion or {}:
        cells[divmod(int(number), GRID)] = True

    if not cells.any() or max(width, height) < MODEL_SIDE * MIN_ZOOM:
        return looks

    side = float(MODEL_SIDE)

    while side * MIN_ZOOM <= max(width, height):
        areas, covered = _cover(cells, min(1, side / width), min(1, side / height))

        if covered >= MIN_COVERED:
            return looks + areas

        side *= SIDE_STEP

    return looks


def _cover(cells: np.ndarray, width: float, height: float) -> tuple[list[Area], float]:
    """Place as few areas of a size as possible over the cells.

    Args:
        cells: Which cells of the grid count
        width: Width of each area, as a share of the picture
        height: Height of each area, as a share of the picture

    Returns:
        The areas, and the share of the cells that are inside of them
    """
    inside_x, inside_y = _place(width), _place(height)
    left = cells.astype(int)
    areas: list[Area] = []

    while left.any() and len(areas) < MAX_LOOKS:
        # how many cells each of the possible places would cover
        gains = inside_y.astype(int) @ left @ inside_x.T.astype(int)
        row, column = np.unravel_index(gains.argmax(), gains.shape)

        if not gains[row, column]:
            break

        covered = np.argwhere(
            left * (inside_y[row][:, None] & inside_x[column]).astype(int)
        )
        left[covered[:, 0], covered[:, 1]] = 0
        # with what moved in the middle, there's the most to see around it
        (top, start), (bottom, end) = covered.min(axis=0), covered.max(axis=0) + 1
        x = min(1 - width, max(0.0, float(start + end) / GRID / 2 - width / 2))
        y = min(1 - height, max(0.0, float(top + bottom) / GRID / 2 - height / 2))
        areas.append((x, y, x + width, y + height))

    return areas, 1 - float(left.sum() / cells.sum())


def _place(size: float) -> np.ndarray:
    """Find out what an area can cover along one side of the picture.

    Args:
        size: How much of the side it takes

    Returns:
        For each place where it could be, which rows or columns of the grid it covers
    """
    edges = np.arange(GRID) / GRID
    margin = size * MARGIN
    starts = np.unique(np.clip(edges - margin, 0, 1 - size))
    # at the border of the picture, nothing more could be seen
    first = np.where(starts <= 0, 0, starts + margin)
    last = np.where(starts >= 1 - size, 1, starts + size - margin)
    slack = 1e-6
    return (edges >= first[:, None] - slack) & (
        edges + 1 / GRID <= last[:, None] + slack
    )
