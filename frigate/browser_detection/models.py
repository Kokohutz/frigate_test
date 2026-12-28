"""The models that browsers download to detect objects themselves.

docker/main/build_browser_models.py makes them, nginx hands them out.
"""

import json
import logging
import os
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from frigate.const import BROWSER_MODELS_DIR
from frigate.util.builtin import load_labels

if TYPE_CHECKING:
    from frigate.config import FrigateConfig

logger = logging.getLogger(__name__)

# names the 90 ids of the COCO dataset, with trucks and other vehicles as cars
LABELMAP_PATH = "/labelmap.txt"

# ids that no picture in the dataset uses. The model for GPUs doesn't count them
UNUSED_COCO_IDS = {11, 25, 28, 29, 44, 65, 67, 68, 70, 82}


def load_coco_labels() -> dict[int, str]:
    """Name the 80 kinds of objects that a model knows which only counts used ids."""
    labels = load_labels(LABELMAP_PATH)
    used_ids = [i for i in range(90) if i not in UNUSED_COCO_IDS]
    return {i: labels[id] for i, id in enumerate(used_ids) if id in labels}


@lru_cache(maxsize=1)
def get_browser_models() -> dict[str, Any] | None:
    """Describe the models, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, "manifest.json")) as f:
            models: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Browsers can't detect objects, there are no models: %s", e)
        return None

    labels = {"cpu": load_labels(LABELMAP_PATH), "gpu": load_coco_labels()}

    for kind, model in models.items():
        if model is None:
            continue

        model["labels"] = labels[kind]

        # browsers keep the files for a year, unless their address changes
        for files in model.get("sizes", [model]):
            for name in ("file", "half_file"):
                if name in files:
                    files[name] = f"{files[name]}?v={model['id']}"

    return models


def models_for_camera(
    config: "FrigateConfig", camera: str
) -> dict[str, set[str]] | None:
    """Find out which devices can take over looks from the detector of a camera.

    That only saves something where the server's CPU does the detection. And devices
    without a GPU aren't better than a model that was chosen for the camera.

    Args:
        config: The whole config
        camera: The camera's name

    Returns:
        The kinds of devices, "gpu" and "cpu", with the labels that they know, or None
        if devices can't detect at all
    """
    models = get_browser_models()

    if not config.browser_detection.on_server:
        # whoever can look is better than nobody, and a rented GPU brings its own model
        labels = set(load_coco_labels().values())
        return {"gpu": labels} | {
            kind: set(model["labels"].values())
            for kind, model in (models or {}).items()
            if model is not None
        }

    if models is None:
        return None

    model = config.model_for_camera(camera)
    kinds = []

    if config.runs_on_cpu(model):
        if models["gpu"] is not None:
            kinds.append("gpu")

        # the same model, which has to be the unchanged one
        if model.elastic:
            kinds.append("cpu")

    return {kind: set(models[kind]["labels"].values()) for kind in kinds}
