"""What the messages have to know after a restart."""

import logging
import os

from pydantic import BaseModel, Field, ValidationError

from frigate.const import CONFIG_DIR
from frigate.messages.channels import Message
from frigate.messages.outbox import Delivery
from frigate.util.ownership import chown_to_runtime

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join(CONFIG_DIR, "messages.json")


class Entry(BaseModel):
    """A message that was sent, or should have been."""

    id: str
    # without the picture, which is a file of its own
    message: Message
    deliveries: list[Delivery]


class KnownProblem(BaseModel):
    """A problem of Frigate that people know of, or that isn't news."""

    kind: str
    scope: str | None
    text: str
    since: float
    # when it had happened last at that time
    last_seen: float
    # when people were told, if they were
    told: float | None = None
    is_solved: bool = False


class State(BaseModel):
    # the oldest first
    entries: list[Entry] = Field(default_factory=list)
    # nobody wants to hear anything until some time, or until somebody says otherwise
    is_paused: bool = False
    paused_until: float | None = None
    # until when the cameras were watched, if a rule needs to know
    watched_until: float | None = None
    # by the notice's id, None while nobody wants to hear about problems
    problems: dict[str, KnownProblem] | None = None


def load(path: str) -> State:
    try:
        with open(path) as file:
            return State.model_validate_json(file.read())
    except FileNotFoundError:
        pass
    except (OSError, ValueError, ValidationError) as error:
        logger.warning(f"Unable to read {path}: {type(error).__name__}")

    return State()


def save(path: str, state: State) -> None:
    """Write everything at once, so that a power cut can't damage it."""
    temporary = f"{path}.new"

    try:
        # the messages are private
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)

        with os.fdopen(handle, "w") as file:
            file.write(state.model_dump_json())

        chown_to_runtime(temporary)
        os.replace(temporary, path)
    except OSError as error:
        logger.error(f"Unable to write {path}: {error.strerror}")
