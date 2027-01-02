"""Decides whose visit to look at next. Those come first that were there last."""

import time
from collections.abc import Collection
from typing import Any

from peewee import SQL, fn

from frigate.models import Event
from frigate.parcels.package import AFTER

PERSON = "person"

# what's noted about a visit: who has looked at it, and how often that went wrong
CHECKED = "packages_checked"
TRIES = "packages_tries"

# until then, the recordings of the time after it aren't complete
MIN_AGE = AFTER + 15.0
# nobody looks at older ones any more, as it's no use to know it that late
MAX_AGE = 3 * 86400.0
# whoever was there for longer isn't somebody who delivers or takes something. Until then,
# the light has changed, and so have many other things
MAX_VISIT = 30 * 60.0
# after that many attempts, nobody will ever be able to look at a visit
MAX_TRIES = 3


def choose(cameras: Collection[str], models: str, busy: Collection[str]) -> list[Event]:
    """Find a visit after which nobody has looked for packages yet.

    Args:
        cameras: The cameras at which that's wanted
        models: What looks for them
        busy: The ids of those that others are looking at

    Returns:
        The tracked person, or nothing if all are done
    """
    return list(
        Event.select()
        .where(*_is_open(cameras, models), Event.id.not_in(list(busy)))
        .order_by(Event.start_time.desc())
        .limit(1)
    )


def count_waiting(cameras: Collection[str], models: str) -> int:
    """Count the visits after which nobody has looked for packages yet."""
    return int(Event.select(Event.id).where(*_is_open(cameras, models)).count())


def finish(id: str, models: str) -> None:
    """Note that somebody has looked at a visit."""
    Event.update(data=Event.data.update({CHECKED: models})).where(
        Event.id == id
    ).execute()


def note_failure(event: Event) -> None:
    """Note that somebody couldn't look at a visit."""
    tries = (event.data or {}).get(TRIES, 0) + 1
    Event.update(data=Event.data.update({TRIES: tries})).where(
        Event.id == event.id
    ).execute()


def _is_open(cameras: Collection[str], models: str) -> list[Any]:
    now = time.time()
    return [
        Event.label == PERSON,
        Event.camera << list(cameras),
        Event.start_time > now - MAX_AGE,
        Event.end_time < now - MIN_AGE,
        Event.end_time - Event.start_time <= MAX_VISIT,
        fn.json_extract(Event.data, "$.box").is_null(False),
        fn.COALESCE(fn.json_extract(Event.data, f"$.{CHECKED}"), "") != models,
        fn.COALESCE(fn.json_extract(Event.data, f"$.{TRIES}"), SQL("0")) < MAX_TRIES,
    ]
