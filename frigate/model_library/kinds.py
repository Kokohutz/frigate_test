"""Finds out how to use a model: what to put in, and what the numbers that come out mean.

Models for finding objects come in a few families. Most files tell which one it is, or
their shape does. In browsers, web/src/lib/model-library/decode.ts does what this says,
and at Modal decode.py.
"""

import ast
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from frigate.model_library.onnx_file import FLOAT, Outline, Port

# what every runtime for browsers and GPUs brings along
KNOWN_DOMAINS = {"", "com.microsoft"}

DEFAULT_SIDE = 640
SIDE_STEP = 32
MIN_SIDE = 64
MAX_SIDE = 1600
MAX_CONVERTED_SIDE = 1024
MAX_LABELS = 1300
# RT-DETR always looks for so many things
QUERIES = 300
MAX_LABEL_LENGTH = 20

# these models have a kind for "nothing", so that everything adds up to 1
SOFTMAX_FAMILIES = {"detr", "yolos", "table-transformer"}
# for these, pictures get squeezed into a square, so they know what that looks like
SQUEEZED_FAMILIES = {"rt_detr", "rt_detr_v2", "d_fine", "rf_detr", "deim"}


class Family(StrEnum):
    """What the numbers that come out mean."""

    # [1, 4 + labels, places] with the center and size of boxes in pixels, and scores
    YOLO = "yolo"
    # [1, places, 5 + labels], with how likely there's anything at all in between
    YOLO_V5 = "yolo_v5"
    # [1, places, 6] with the sides of boxes in pixels, the score and the label
    FINISHED = "finished"
    # the same with center and size as shares, by RT-DETR as Ultralytics exports it
    FINISHED_QUERIES = "finished_queries"
    # [1, places, 4 + labels] with center and size as shares, and scores
    SCORED_QUERIES = "scored_queries"
    # [1, places, labels] and [1, places, 4] with center and size as shares
    QUERIES = "queries"
    QUERIES_SOFTMAX = "queries_softmax"


class Misfit(StrEnum):
    """Why a model can't be used."""

    BROKEN = "broken"
    # its weights are in further files
    SPLIT = "split"
    # it says what a whole picture shows, but not where
    CLASSIFIES = "classifies"
    # it looks for something else than boxes
    OTHER_TASK = "other_task"
    # it needs parts that browsers don't have
    OPERATORS = "operators"
    # it doesn't take a picture, or only in an uncommon form
    INPUT = "input"
    # nobody knows what comes out
    OUTPUT = "output"


class Unusable(Exception):
    """A model can't be used."""

    def __init__(self, reason: Misfit, detail: str = "") -> None:
        """Remember why.

        Args:
            reason: Why it can't be used
            detail: What exactly doesn't fit, for whoever knows about models
        """
        super().__init__(f"{reason}: {detail}" if detail else str(reason))
        self.reason = reason
        self.detail = detail


@dataclass
class Spec:
    """How to use a model."""

    family: Family
    input: str
    width: int
    height: int
    # what a color between 0 and 1 is changed by: (color - mean) / deviation
    mean: list[float]
    deviation: list[float]
    # how much a picture may be stretched to fill the input. 0 stands for any amount
    max_stretch: float
    # the one with the scores, and the one with the boxes, which may be the same
    scores: str
    boxes: str
    # the names of the labels as the model's makers wrote them, by their number
    labels: dict[int, str]
    # whether the file has names for them
    is_named: bool

    def to_dict(self) -> dict[str, Any]:
        """Return it in a form that fits into JSON."""
        return asdict(self) | {"labels": {str(k): v for k, v in self.labels.items()}}


def understand(
    outline: Outline,
    config: Mapping[str, Any] | None = None,
    preprocessor: Mapping[str, Any] | None = None,
    names: Iterable[str] | None = None,
) -> Spec:
    """Find out how to use a model.

    Args:
        outline: What its file says
        config: The config.json that came with it
        preprocessor: The preprocessor_config.json that came with it
        names: The names of its labels, if they came with it otherwise

    Raises:
        Unusable: If it doesn't find objects, or not in a known way
    """
    config = config or {}

    if outline.has_other_files:
        raise Unusable(Misfit.SPLIT)

    if unknown := outline.domains - KNOWN_DOMAINS:
        raise Unusable(Misfit.OPERATORS, ", ".join(sorted(unknown)))

    port, width, height = _find_input(outline, preprocessor or {})
    labels = (
        _read_names(outline.metadata.get("names"))
        or _read_config_labels(config)
        or dict(enumerate(names or ()))
    )
    task = outline.metadata.get("task", "detect")

    if task == "classify":
        raise Unusable(Misfit.CLASSIFIES)

    if task not in ("detect", "segment", "pose"):
        raise Unusable(Misfit.OTHER_TASK, task)

    outputs = {output.name: output for output in outline.outputs}
    pair = next(
        (
            (outputs[scores], outputs[boxes])
            for scores, boxes in (("logits", "pred_boxes"), ("labels", "dets"))
            if scores in outputs and boxes in outputs
        ),
        None,
    )

    if pair is not None:
        spec = _understand_queries(pair, labels, config, preprocessor)
    else:
        spec = _understand_grid(outline, labels, width, height)

    family, scores, boxes, count, mean, deviation, max_stretch = spec

    if not 0 < count <= MAX_LABELS:
        raise Unusable(Misfit.OUTPUT, f"{count} labels")

    is_named = bool(labels)

    if not labels:
        labels = {number: "" for number in range(count)}

    return Spec(
        family=family,
        input=port.name,
        width=width,
        height=height,
        mean=mean,
        deviation=deviation,
        max_stretch=max_stretch,
        scores=scores,
        boxes=boxes,
        labels={n: name[:100] for n, name in labels.items() if 0 <= n < MAX_LABELS},
        is_named=is_named,
    )


def find_side(preprocessor: Mapping[str, Any]) -> int:
    """Tell which size of pictures to convert a model for, which are squares."""
    side = max(_read_size(preprocessor))
    return min(MAX_CONVERTED_SIDE, max(1, round(side / SIDE_STEP)) * SIDE_STEP)


def to_label(name: str, max_length: int = MAX_LABEL_LENGTH) -> str:
    """Turn a name from a model into one as Frigate uses them.

    They end up in addresses and MQTT topics.
    """
    label = re.sub(r"[^\w-]+", "_", name.strip().lower()).strip("_-")
    return re.sub("_+", "_", label)[:max_length].rstrip("_-")


def _find_input(
    outline: Outline, preprocessor: Mapping[str, Any]
) -> tuple[Port, int, int]:
    pictures = [
        port
        for port in outline.inputs
        if len(port.shape) == 4 and port.shape[1] in (3, None)
    ]

    if len(pictures) != 1 or len(outline.inputs) != 1:
        raise Unusable(
            Misfit.INPUT, ", ".join(f"{p.name} {p.shape}" for p in outline.inputs)
        )

    port = pictures[0]

    if port.type != FLOAT:
        raise Unusable(Misfit.INPUT, "It doesn't take numbers with full precision")

    if port.shape[0] not in (1, None):
        raise Unusable(Misfit.INPUT, f"It takes {port.shape[0]} pictures at once")

    sides = _read_sides(outline.metadata.get("imgsz")) or _read_size(preprocessor)
    height = port.shape[2] or sides[0]
    width = port.shape[3] or sides[1]

    if not (MIN_SIDE <= height <= MAX_SIDE and MIN_SIDE <= width <= MAX_SIDE):
        raise Unusable(Misfit.INPUT, f"{width}x{height} pixels")

    return port, width, height


def _read_sides(text: str | None) -> tuple[int, int] | None:
    sides = [int(side) for side in re.findall(r"\d+", text or "")][:2]

    if not sides or not all(MIN_SIDE <= side <= MAX_SIDE for side in sides):
        return None

    return sides[0], sides[-1]


def _read_size(preprocessor: Mapping[str, Any]) -> tuple[int, int]:
    size = preprocessor.get("size")

    if isinstance(size, Mapping):
        height, width = size.get("height"), size.get("width")

        if isinstance(height, int) and isinstance(width, int):
            return height, width

        short = size.get("shortest_edge")

        if isinstance(short, int) and short >= MIN_SIDE:
            # larger ones would take ages
            side = min(DEFAULT_SIDE, max(1, round(short / SIDE_STEP)) * SIDE_STEP)
            return side, side

    return DEFAULT_SIDE, DEFAULT_SIDE


def _read_names(text: str | None) -> dict[int, str]:
    """Read the names as they are in the files of Ultralytics."""
    if not text:
        return {}

    try:
        names = ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return {}

    if isinstance(names, (list, tuple)):
        names = dict(enumerate(names))

    if not isinstance(names, dict):
        return {}

    return {k: str(v) for k, v in names.items() if isinstance(k, int)}


def _read_config_labels(config: Mapping[str, Any]) -> dict[int, str]:
    labels = config.get("id2label")

    if not isinstance(labels, Mapping):
        return {}

    names = {int(k): str(v) for k, v in labels.items() if str(k).isdecimal()}
    # that's what they are called if nobody has cared
    is_nameless = all(name == f"LABEL_{k}" for k, name in names.items())
    return {} if is_nameless else names


_Understood = tuple[Family, str, str, int, list[float], list[float], float]
_PLAIN = ([0.0, 0.0, 0.0], [1.0, 1.0, 1.0])
_IMAGENET = ([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])


def _understand_queries(
    pair: tuple[Port, Port],
    labels: Mapping[int, str],
    config: Mapping[str, Any],
    preprocessor: Mapping[str, Any] | None,
) -> _Understood:
    scores, boxes = pair
    kind = str(config.get("model_type") or "")
    count = scores.shape[-1] if scores.shape else None
    is_softmax = kind in SOFTMAX_FAMILIES
    mean, deviation = _PLAIN

    if len(boxes.shape) != 3 or boxes.shape[-1] not in (4, None):
        raise Unusable(Misfit.OUTPUT, f"{boxes.name} {boxes.shape}")

    if preprocessor is not None:
        if preprocessor.get("do_normalize"):
            mean = _read_colors(preprocessor.get("image_mean"), _IMAGENET[0])
            deviation = _read_colors(preprocessor.get("image_std"), _IMAGENET[1])
    elif scores.name == "labels" or is_softmax:
        # RF-DETR as its makers export it, and the older ones
        mean, deviation = _IMAGENET

    if count is None:
        count = max(labels, default=-1) + 1 + is_softmax

    return (
        Family.QUERIES_SOFTMAX if is_softmax else Family.QUERIES,
        scores.name,
        boxes.name,
        # the last one of these stands for nothing
        count - is_softmax,
        mean,
        deviation,
        0.0 if kind in SQUEEZED_FAMILIES or scores.name == "labels" else 1.0,
    )


def _read_colors(values: Any, default: list[float]) -> list[float]:
    if (
        isinstance(values, list)
        and len(values) == 3
        and all(isinstance(value, (int, float)) for value in values)
    ):
        return [float(value) for value in values]

    return default


def _understand_grid(
    outline: Outline, labels: Mapping[int, str], width: int, height: int
) -> _Understood:
    # a second one holds the outlines of objects
    output = next((o for o in outline.outputs if len(o.shape) == 3), None)

    if output is None:
        if len(outline.outputs) == 1 and len(outline.outputs[0].shape) == 2:
            raise Unusable(Misfit.CLASSIFIES)

        raise Unusable(
            Misfit.OUTPUT, ", ".join(f"{o.name} {o.shape}" for o in outline.outputs)
        )

    _, rows, columns = output.shape
    # what all three grids of a YOLO model have together
    places = sum((width // step) * (height // step) for step in (8, 16, 32))
    count = max(labels, default=-1) + 1

    is_finished = outline.metadata.get("end2end") == "True"
    max_stretch = 1.0

    if columns is not None and (
        is_finished or (columns == 6 and rows != 6 and rows != 3 * places)
    ):
        family = Family.FINISHED
        count = count or 1

        if outline.metadata.get("head") == "RTDETRDecoder":
            family = Family.FINISHED_QUERIES
            max_stretch = 0.0
    elif columns is not None and rows == QUERIES and columns > 4 and columns != places:
        family = Family.SCORED_QUERIES
        count = columns - 4
        max_stretch = 0.0
    elif columns is not None and rows in (3 * places, places) and columns != places:
        # the newer ones don't have 5 more than labels in the last place
        family = Family.YOLO_V5
        count = columns - 5
    elif rows is not None and (columns is None or columns > rows) and rows > 4:
        family = Family.YOLO
        count = count or rows - 4
    else:
        raise Unusable(Misfit.OUTPUT, f"{output.name} {output.shape}")

    return family, output.name, output.name, count, *_PLAIN, max_stretch
