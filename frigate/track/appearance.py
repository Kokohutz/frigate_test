"""Tells people who pass each other apart by their clothes, for next to no computing."""

from typing import cast

import numpy as np

# where to look in a box, which has some background at its edges
ROWS, COLUMNS = 24, 8
TOP, HEIGHT = 0.1, 0.85
LEFT, WIDTH = 0.2, 0.6

# head and shoulders, the middle and the legs are compared on their own
PARTS = 3
BRIGHTNESS_STEPS = 8
COLOR_STEPS = 6
# most colors are close to gray
COLOR_RANGE = 36

# in the dark, clothes look the same and noise looks different
MIN_CONTRAST = 20.0

_rows = TOP + HEIGHT * (np.arange(ROWS) + 0.5) / ROWS
_columns = LEFT + WIDTH * (np.arange(COLUMNS) + 0.5) / COLUMNS
_part = np.repeat(np.arange(PARTS), ROWS // PARTS)[:, None]


def get_look(
    yuv_frame: np.ndarray, box: tuple[int, int, int, int]
) -> np.ndarray | None:
    """Sum up what an object looks like.

    Args:
        yuv_frame: A picture in the I420 format
        box: Where it is in the picture, in pixels

    Returns:
        Nothing if it's too dark to tell
    """
    height, width = yuv_frame.shape[0] * 2 // 3, yuv_frame.shape[1]
    left, top, right, bottom = box
    rows = np.clip(top + _rows * (bottom - top), 0, height - 1).astype(int)[:, None]
    columns = np.clip(left + _columns * (right - left), 0, width - 1).astype(int)

    # both colors come after the brightness, with half its width and height
    colors = yuv_frame[height:].reshape(2, height // 2, width // 2)
    u, v = colors[:, rows // 2, columns // 2].astype(int)
    pixels = yuv_frame[rows, columns].astype(int)

    if pixels.std() < MIN_CONTRAST:
        return None

    brightness = pixels * BRIGHTNESS_STEPS // 256

    counts = np.concatenate(
        [
            np.bincount(
                (_part * BRIGHTNESS_STEPS + brightness).ravel(),
                minlength=PARTS * BRIGHTNESS_STEPS,
            ),
            np.bincount(
                (
                    (_part * COLOR_STEPS + _get_color_step(u)) * COLOR_STEPS
                    + _get_color_step(v)
                ).ravel(),
                minlength=PARTS * COLOR_STEPS**2,
            ),
        ]
    )
    return cast(np.ndarray, np.sqrt(counts / (2 * ROWS * COLUMNS)))


def _get_color_step(color: np.ndarray) -> np.ndarray:
    steps = (color - 128 + COLOR_RANGE) * COLOR_STEPS // (2 * COLOR_RANGE)
    return np.clip(steps, 0, COLOR_STEPS - 1)


def get_difference(look: np.ndarray, other: np.ndarray) -> float:
    """Tell how different two looks are: 0 is the same, 1 has nothing in common."""
    return max(0.0, 1.0 - float(np.dot(look, other)))
