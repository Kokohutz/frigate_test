"""The models that describe people with numbers.

docker/main/build_people_models.py makes them, nginx hands them out to browsers.
"""

import json
import logging
import os
from functools import lru_cache
from typing import Any

from frigate.const import BROWSER_MODELS_DIR

logger = logging.getLogger(__name__)

PARTS = ("finder", "face", "body")


@lru_cache(maxsize=1)
def get_people_models() -> dict[str, Any] | None:
    """Describe the models, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, "people.json")) as f:
            models: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("People can't be recognized, there are no models: %s", e)
        return None

    # browsers keep the files for a year, unless their address changes
    for part in PARTS:
        models[part]["file"] = f"{models[part]['file']}?v={models['id']}"

    # numbers can only be compared if the same models have made them
    models["kind"] = f"{models['face']['kind']}+{models['body']['kind']}"
    return models


def find_people_models() -> list[str]:
    """Get the paths of the files, which are none if there are no models."""
    models = get_people_models() or {}
    return [
        os.path.join(BROWSER_MODELS_DIR, models[part]["file"].partition("?")[0])
        for part in PARTS
        if models
    ]
