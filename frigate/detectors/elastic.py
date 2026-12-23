"""Runs the default CPU model on images of any size.

A convolution doesn't care how large its image is. What tied the model to
320x320 was a table of anchors, the boxes its outputs are relative to. This
generates that table for the size at hand, so the cost of finding a small object
can follow the small area it is in.

docker/main/build_cpu_model.py makes the model file from the stock one.
"""

import logging
from functools import lru_cache
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# the stock CPU model, and the version of it that this module runs
CPU_MODEL_PATH = "/cpu_model.tflite"
ELASTIC_CPU_MODEL_PATH = "/cpu_model_elastic.tflite"

# feature maps only line up with the image on multiples of this many pixels
SIDE_STEP = 32

# the input size the anchors were designed for, which fixes their size in pixels
ANCHOR_BASE = 320.0
ANCHOR_SCALES = [0.2, 0.35, 0.5, 0.65, 0.8, 0.95, 1.0]
FEATURE_MAPS = 6

# how the model encodes a box relative to its anchor
CENTER_SCALE = 10.0
SIZE_SCALE = 5.0

# the settings of the stock model's last op, which this stands in for
NMS_THRESHOLD = 0.6
MAX_DETECTIONS = 10

MIN_SCORE = 0.4
# rows in the array detectors hand their results back in
OUTPUT_ROWS = 20


def is_made_from(model_hash: str) -> bool:
    """Whether the elastic model is a version of the model with this hash."""
    try:
        with open(ELASTIC_CPU_MODEL_PATH, "rb") as f:
            return model_hash.encode() in f.read()
    except OSError:
        return False


@lru_cache(maxsize=128)
def make_anchors(height: int, width: int) -> np.ndarray:
    """Build the anchors for an input size.

    Args:
        height: Height of the model input
        width: Width of the model input

    Returns:
        One (center y, center x, height, width) row per anchor, relative to the
        input, in the order the model outputs them
    """
    rows = []
    grid = (-(-height // 16), -(-width // 16))

    for layer in range(FEATURE_MAPS):
        scale = ANCHOR_SCALES[layer]

        if layer == 0:
            shapes = [(0.1, 1.0), (scale, 2.0), (scale, 0.5)]
        else:
            shapes = [(scale, ratio) for ratio in (1.0, 2.0, 0.5, 3.0, 1 / 3)]
            shapes.append(((scale * ANCHOR_SCALES[layer + 1]) ** 0.5, 1.0))

        sizes = np.array([(s / r**0.5, s * r**0.5) for s, r in shapes]) * ANCHOR_BASE
        y, x = np.meshgrid(
            (np.arange(grid[0]) + 0.5) / grid[0],
            (np.arange(grid[1]) + 0.5) / grid[1],
            indexing="ij",
        )
        cells = y.size
        rows.append(
            np.stack(
                [
                    np.repeat(y.ravel(), len(shapes)),
                    np.repeat(x.ravel(), len(shapes)),
                    np.tile(sizes[:, 0] / height, cells),
                    np.tile(sizes[:, 1] / width, cells),
                ],
                axis=1,
            )
        )
        grid = (-(-grid[0] // 2), -(-grid[1] // 2))

    anchors = np.concatenate(rows).astype(np.float32)
    anchors.setflags(write=False)
    return anchors


class ElasticSSD:
    """The default CPU model, taking images of any size."""

    def __init__(self, interpreter: Any) -> None:
        """Prepare the model.

        Args:
            interpreter: A TFLite interpreter that has loaded the elastic model
        """
        self.interpreter = interpreter
        self.shape: tuple[int, int] | None = None
        self.input = interpreter.get_input_details()[0]["index"]
        boxes, scores = interpreter.get_output_details()
        self.boxes = boxes["index"]
        self.scores = scores["index"]
        self.box_scale, self.box_zero = boxes["quantization"]
        self.score_scale, self.score_zero = scores["quantization"]
        self.min_score = int(np.ceil(MIN_SCORE / self.score_scale + self.score_zero))

    def detect_raw(self, tensor_input: np.ndarray) -> np.ndarray:
        """Run the model on an image.

        Args:
            tensor_input: A (1, height, width, 3) RGB image. Both sides must be a
                multiple of SIDE_STEP

        Returns:
            Detections as [class_id, score, ymin, xmin, ymax, xmax], best first
            and padded with zeros
        """
        shape = tensor_input.shape[1:3]

        # one interpreter is resized rather than keeping one per size, since
        # their copies of the weights would push each other out of the CPU cache
        if shape != self.shape:
            self.interpreter.resize_tensor_input(self.input, tensor_input.shape)
            self.interpreter.allocate_tensors()
            self.shape = shape

        self.interpreter.set_tensor(
            self.input, np.bitwise_xor(tensor_input, 128).view(np.int8)
        )
        self.interpreter.invoke()
        return self._decode(
            self.interpreter.tensor(self.boxes)()[0],
            self.interpreter.tensor(self.scores)()[0],
            make_anchors(*shape),
        )

    def _decode(
        self, boxes: np.ndarray, scores: np.ndarray, anchors: np.ndarray
    ) -> np.ndarray:
        """Turn raw outputs into detections the way the stock model's last op does."""
        detections = np.zeros((OUTPUT_ROWS, 6), np.float32)
        # the first class is the background
        classes = scores.shape[1] - 1
        found = np.unique(np.flatnonzero(scores[:, 1:] >= self.min_score) // classes)

        if len(found) == 0:
            return detections

        candidates = scores[found, 1:]
        class_ids = candidates.argmax(axis=1)
        confidence = (
            candidates.max(axis=1).astype(np.float32) - self.score_zero
        ) * self.score_scale

        offsets = (boxes[found].astype(np.float32) - self.box_zero) * self.box_scale
        anchor = anchors[found]
        center = offsets[:, :2] / CENTER_SCALE * anchor[:, 2:] + anchor[:, :2]
        size = np.exp(offsets[:, 2:] / SIZE_SCALE) * anchor[:, 2:]
        top_left = center - size / 2

        # overlap doesn't depend on the order of the axes
        kept = cv2.dnn.NMSBoxes(
            np.concatenate([top_left, size], axis=1).tolist(),
            confidence.tolist(),
            0.0,
            NMS_THRESHOLD,
        )
        order = np.asarray(kept, dtype=np.int64).ravel()[:MAX_DETECTIONS]
        count = len(order)

        detections[:count, 0] = class_ids[order]
        detections[:count, 1] = confidence[order]
        detections[:count, 2:4] = top_left[order]
        detections[:count, 4:6] = (top_left + size)[order]
        return detections
