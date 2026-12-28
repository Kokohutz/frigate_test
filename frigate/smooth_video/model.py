"""The model that finds out where everything goes between two pictures.

docker/main/build_motion_model.py makes it. nginx hands it out to browsers.
"""

import json
import logging
import os
from functools import lru_cache
from typing import Any

from frigate.const import BROWSER_MODELS_DIR

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_motion_model() -> dict[str, Any] | None:
    """Describe the model, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, "motion.json")) as f:
            model: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Videos can't be made smooth, there is no model: %s", e)
        return None

    # browsers keep the files for a year, unless their address changes
    for name in ("file", "half_file"):
        model[name] = f"{model[name]}?v={model['id']}"

    return model
