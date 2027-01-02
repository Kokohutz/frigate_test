"""Decides which pictures somebody looks at next. The latest ones come first."""

import time
from collections.abc import Collection
from typing import Any

from peewee import SQL, fn

from frigate.models import Event, PictureMeaning

# until then, a better picture may still be saved
MIN_AGE = 10.0


def choose(
    cameras: Collection[str], kind: str, busy: Collection[str], count: int
) -> list[Event]:
    """Find tracked objects whose picture nobody has looked at yet.

    Args:
        cameras: Those that still exist
        kind: The model that looks at them
        busy: The ids of those that others are looking at
        count: How many at most

    Returns:
        The tracked objects, or nothing if all are done
    """
    return list(
        Event.select()
        .where(*_is_open(cameras, kind), Event.id.not_in(list(busy)))
        .order_by(Event.start_time.desc())
        .limit(count)
    )


def count_waiting(cameras: Collection[str], kind: str) -> int:
    """Count the pictures that nobody has looked at yet."""
    return int(Event.select(Event.id).where(*_is_open(cameras, kind)).count())


def count_done(cameras: Collection[str], kind: str) -> int:
    """Count the pictures that can be found."""
    return int(
        PictureMeaning.select(PictureMeaning.event)
        .join(Event, on=(Event.id == PictureMeaning.event))
        .where(
            PictureMeaning.kind == kind,
            PictureMeaning.numbers.is_null(False),
            Event.camera << list(cameras),
        )
        .count()
    )


def _is_open(cameras: Collection[str], kind: str) -> list[Any]:
    is_done = fn.EXISTS(
        PictureMeaning.select(SQL("1")).where(
            PictureMeaning.event == Event.id, PictureMeaning.kind == kind
        )
    )
    return [
        Event.camera << list(cameras),
        Event.end_time < time.time() - MIN_AGE,
        # sounds have a picture of the camera, which says nothing about them
        fn.COALESCE(fn.json_extract(Event.data, "$.type"), "object") != "audio",
        ~is_done,
    ]
