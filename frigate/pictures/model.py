"""The model that tells what's in a picture.

docker/main/build_picture_model.py puts it into the image, nginx hands it out to browsers.
"""

import json
import logging
import os
from functools import lru_cache
from typing import Any

from frigate.const import BROWSER_MODELS_DIR

logger = logging.getLogger(__name__)

DESCRIPTION = "pictures.json"


@lru_cache(maxsize=1)
def get_picture_model() -> dict[str, Any] | None:
    """Describe the model, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, DESCRIPTION)) as f:
            model: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Nobody can tell what's in pictures without the model: %s", e)
        return None

    # browsers keep the file for a year, unless its address changes
    model["file"] = f"{model['file']}?v={model['id']}"
    return model


def find_picture_model() -> list[str]:
    """Get the paths of the files, which are none if there's no model."""
    model = get_picture_model()

    if model is None:
        return []

    names = (model["file"].partition("?")[0], DESCRIPTION)
    return [os.path.join(BROWSER_MODELS_DIR, name) for name in names]
