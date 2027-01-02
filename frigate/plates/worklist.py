"""Decides which vehicle to look at next. Those come first that were there last."""

import time
from collections.abc import Collection
from typing import Any

from peewee import SQL, fn

from frigate.models import Event, PlateReading
from frigate.plates.reading import MIN_WIDTH, SURE
from frigate.plates.store import MAX_TRIES, Stage

# what models call vehicles that have a license plate
LABELS = (
    *("car", "vehicle", "truck", "van", "bus", "school_bus", "garbage_truck"),
    *("motorcycle", "rickshaw"),
)

# until then, their recordings aren't complete
MIN_AGE = 30.0
DAY = 86400.0
# nobody looks at older ones any more
MAX_AGE = 30 * DAY


def choose(cameras: Collection[str], models: str, busy: Collection[str]) -> list[Event]:
    """Find a vehicle whose plate nobody has looked for yet.

    Args:
        cameras: The cameras at which plates are read
        models: What reads them
        busy: The ids of those that others are looking at

    Returns:
        Its tracked object, or nothing if all are done
    """
    return list(
        Event.select()
        .where(
            *_is_open(cameras, models),
            Event.id.not_in(list(busy)),
        )
        .order_by(Event.start_time.desc())
        .limit(1)
    )


def count_waiting(cameras: Collection[str], models: str) -> int:
    """Count the vehicles whose plates nobody has looked for yet."""
    return int(Event.select(Event.id).where(*_is_open(cameras, models)).count())


def _is_open(cameras: Collection[str], models: str) -> list[Any]:
    now = time.time()
    is_done = fn.EXISTS(
        PlateReading.select(SQL("1")).where(
            PlateReading.event == Event.id,
            ((PlateReading.stage == Stage.RECORDINGS) & (PlateReading.models == models))
            | (PlateReading.tries >= MAX_TRIES)
            | PlateReading.by_hand
            # it was so close while somebody watched that there's nothing left to find out
            | (
                (PlateReading.certainty >= SURE)
                & (PlateReading.width >= MIN_WIDTH)
                & (PlateReading.models == models)
            ),
        )
    )
    return [
        Event.label << LABELS,
        Event.camera << list(cameras),
        Event.start_time > now - MAX_AGE,
        Event.end_time < now - MIN_AGE,
        # the server may have read it by itself
        fn.json_extract(Event.data, "$.recognized_license_plate").is_null()
        | fn.EXISTS(
            PlateReading.select(SQL("1")).where(PlateReading.event == Event.id)
        ),
        ~is_done,
    ]
