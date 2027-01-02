"""The models that read license plates.

docker/main/build_plate_models.py puts them into the image, nginx hands them out to
browsers. One finds the plate of a vehicle, the other one reads it.
"""

import json
import logging
import os
from functools import lru_cache
from typing import Any

from frigate.const import BROWSER_MODELS_DIR

logger = logging.getLogger(__name__)

PARTS = ("finder", "reader")


@lru_cache(maxsize=1)
def get_plate_models() -> dict[str, Any] | None:
    """Describe the models, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, "plates.json")) as f:
            models: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("License plates can't be read, there are no models: %s", e)
        return None

    # browsers keep the files for a year, unless their address changes
    for part in PARTS:
        models[part]["file"] = f"{models[part]['file']}?v={models['id']}"

    return models


def find_plate_models() -> list[str]:
    """Get the paths of the files, which are none if there are no models."""
    models = get_plate_models()

    if models is None:
        return []

    names = [models[part]["file"].partition("?")[0] for part in PARTS]
    return [os.path.join(BROWSER_MODELS_DIR, name) for name in (*names, "plates.json")]
