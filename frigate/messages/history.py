"""Applies the rules to what's stored in the database."""

import heapq
from collections import defaultdict
from collections.abc import Iterator
from operator import attrgetter
from typing import Any

from peewee import fn

from frigate.config import CameraConfig, FrigateConfig
from frigate.db.pages import in_pages
from frigate.messages.rules import Rule, Sighting, get_timezone
from frigate.models import Event, KnownName
from frigate.names.kinds import PEOPLE


def load_sightings(
    config: FrigateConfig, rule: Rule, start: float, end: float
) -> Iterator[Sighting]:
    """Load the objects or the sounds that were in front of cameras between two times.

    Args:
        config: The settings
        rule: What they are for. It tells which cameras matter, and whether it's about
            objects or sounds
        start: Since when
        end: Until when. What's still there has been there until then

    Yields:
        Them, the newest first
    """
    # The database would sort the objects of all cameras together again for each page.
    # Those of a single one have an index in this order
    return heapq.merge(
        *(
            _load_camera(config.cameras[name], start, end, rule)
            for name in get_cameras(config, rule)
        ),
        key=attrgetter("start"),
        reverse=True,
    )


def _load_camera(
    camera: CameraConfig, start: float, end: float, rule: Rule
) -> Iterator[Sighting]:
    rows = (
        _select()
        .where(
            Event.camera == camera.name,
            Event.start_time < end,
            (Event.end_time > start) | Event.end_time.is_null(),
            # there are far more objects than sounds
            *([Event.label << rule.config.sounds] if rule.config.sounds else []),
        )
        .order_by(Event.start_time.desc(), Event.id)
        .dicts()
    )

    for row in in_pages(rows):
        read = _read_sound if rule.config.sounds else _read
        sighting = read(camera, row, end)

        if sighting is not None:
            yield sighting


def load_sighting(config: FrigateConfig, id: str) -> Sighting | None:
    """Load a single object that has left already.

    Returns:
        It, or None if it's gone, or if nothing is known about where it was
    """
    row = _select().where(Event.id == id, Event.end_time.is_null(False)).dicts().first()
    camera = config.cameras.get(row["camera"]) if row else None
    return _read(camera, row, row["end_time"]) if row and camera else None


def _select() -> Any:
    return Event.select(
        Event.id,
        Event.camera,
        Event.label,
        Event.sub_label,
        Event.start_time,
        Event.end_time,
        Event.zones,
        Event.data,
    )


def _read(camera: CameraConfig, row: dict[str, Any], now: float) -> Sighting | None:
    data = row["data"] or {}
    path = [(moment, (x, y)) for (x, y), moment in data.get("path_data") or []]

    if data.get("type", "object") != "object" or not path:
        return None

    # it's only certain a while later that something is gone
    delay = camera.detect.time_until_gone
    return Sighting(
        id=row["id"],
        camera=str(camera.name),
        label=row["label"],
        name=row["sub_label"],
        plate=data.get("recognized_license_plate"),
        start=row["start_time"],
        end=max((row["end_time"] or now) - delay, path[-1][0]),
        zones=row["zones"] or [],
        unusual=data.get("unusual"),
        path=path,
        looks=data.get("looks") or {},
    )


def _read_sound(
    camera: CameraConfig, row: dict[str, Any], now: float
) -> Sighting | None:
    if (row["data"] or {}).get("type") != "audio":
        return None

    return Sighting(
        id=row["id"],
        camera=str(camera.name),
        label=row["label"],
        name=None,
        plate=None,
        start=row["start_time"],
        end=row["end_time"] or now,
        zones=(),
        unusual=None,
        path=(),
    )


def was_anybody_there(
    config: FrigateConfig, rule: Rule, start: float, end: float
) -> bool:
    """Tell whether somebody that a rule is about was there between two times."""
    return any(
        rule.was_there(sighting, config.cameras[sighting.camera], start, end)
        for sighting in load_sightings(config, rule, start, end)
    )


def find_nameless(
    config: FrigateConfig, rule: Rule, start: float, end: float
) -> tuple[float, ...]:
    """Find people who weren't recognized, and may be those that a rule waits for.

    Returns:
        When each of them came between two times. It's empty if the rule isn't about
        people with a name
    """
    names = rule.config.names

    if not names:
        return ()

    kinds: dict[str, set[str]] = defaultdict(set)

    for row in KnownName.select(KnownName.name, KnownName.kind).where(
        fn.LOWER(KnownName.name) << [name.lower() for name in names]
    ):
        kinds[row.name.lower()].add(row.kind)

    # what has no name of its own, but digits, is a license plate
    if not any(
        PEOPLE in kinds[name.lower()]
        if name.lower() in kinds
        else not any(one.isdigit() for one in name)
        for name in names
    ):
        return ()

    anybody = Rule(rule.config.model_copy(update={"names": []}), get_timezone(config))
    return tuple(
        sorted(
            max(start, sighting.start)
            for sighting in load_sightings(config, anybody, start, end)
            if sighting.label == "person"
            and not sighting.name
            and anybody.was_there(sighting, config.cameras[sighting.camera], start, end)
        )
    )


def get_cameras(config: FrigateConfig, rule: Rule) -> list[str]:
    """Get the cameras that a rule is about. It may name some that are gone."""
    return [
        name
        for name in config.cameras
        if not rule.config.cameras or name in rule.config.cameras
    ]
