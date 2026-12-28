"""Remembers what has been sent to Home Assistant, so it can be taken back later.

The broker keeps it, even while Frigate is off. So what a camera has left there has to
be removed if the camera is gone at the next start.
"""

import json
import logging
import os

from pydantic import BaseModel, Field, ValidationError

from frigate.const import CONFIG_DIR
from frigate.util.ownership import chown_to_runtime

logger = logging.getLogger(__name__)

MEMORY_FILE = os.path.join(CONFIG_DIR, ".home_assistant.json")


class SentDevice(BaseModel):
    # where it was announced
    topic: str
    # the platform of each entity
    components: dict[str, str]
    # which other topics keep their last message
    topics: list[str]


class Memory(BaseModel):
    devices: dict[str, SentDevice] = Field(default_factory=dict)
    # which broker they were sent to
    broker: str = ""
    # when Home Assistant last said that it has started
    said_hello: float | None = None


def load(path: str) -> Memory:
    try:
        with open(path) as file:
            return Memory.model_validate(json.load(file))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, ValidationError) as error:
        logger.warning("Unable to read %s: %s", path, type(error).__name__)

    return Memory()


def save(path: str, memory: Memory) -> None:
    draft = f"{path}.tmp"

    try:
        with open(draft, "w") as file:
            file.write(memory.model_dump_json())

        chown_to_runtime(draft)
        os.replace(draft, path)
    except OSError as error:
        logger.warning("Unable to write %s: %s", path, error)
