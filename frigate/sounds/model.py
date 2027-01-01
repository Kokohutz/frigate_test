"""The model that tells what can be heard.

docker/main/build_sound_model.py puts it into the image, nginx hands it out to browsers.
"""

import json
import logging
import os
from functools import lru_cache
from typing import Any

from frigate.const import BROWSER_MODELS_DIR

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_sound_model() -> dict[str, Any] | None:
    """Describe the model, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, "sounds.json")) as f:
            model: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Sounds can't be recognized, there's no model: %s", e)
        return None

    # browsers keep the file for a year, unless its address changes
    return {**model, "file": f"{model['file']}?v={model['id']}"}


def find_sound_model() -> str | None:
    """Get the path of the file, if there is one."""
    model = get_sound_model()

    if model is None:
        return None

    return os.path.join(BROWSER_MODELS_DIR, model["file"].partition("?")[0])
