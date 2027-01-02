"""The voice that says typed sentences through a camera.

docker/main/build_voice_model.py puts it into the image, and nginx hands it out to
browsers, which make the sound. The server only tells them where the files are.
"""

import json
import logging
import os
from functools import lru_cache
from typing import Any

from frigate.const import BROWSER_MODELS_DIR

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_voice_model() -> dict[str, Any] | None:
    """Describe the model, or return None if this installation has none."""
    try:
        with open(os.path.join(BROWSER_MODELS_DIR, "voice.json")) as f:
            model: dict[str, Any] = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Cameras can't say typed sentences, there's no voice: %s", e)
        return None

    def address(name: str) -> str:
        # browsers keep the file for a year, unless its address changes
        return f"{name}?v={model['id']}"

    return {
        **model,
        **{part: address(model[part]) for part in ("voice", "speller", "words")},
        "voices": [
            {**voice, "file": address(voice["file"])} for voice in model["voices"]
        ],
    }
