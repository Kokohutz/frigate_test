"""Applies the rules to what's stored in the database."""

import heapq
from collections.abc import Iterable, Iterator
from operator import attrgetter
from typing import Any

from frigate.config import CameraConfig, FrigateConfig
from frigate.db.pages import in_pages
from frigate.messages.rules import Rule, Sighting
from frigate.models import Event


def load_sightings(
    config: FrigateConfig, cameras: Iterable[str], start: float, end: float
) -> Iterator[Sighting]:
    """Load the objects that were in front of some cameras between two times.

    Args:
        config: The settings
        cameras: The names of the cameras
        start: Since when
        end: Until when. What's still there has been there until then

    Yields:
        Them, the newest first
    """
    # The database would sort the objects of all cameras together again for each page.
    # Those of a single one have an index in this order
    return heapq.merge(
        *(_load_camera(config.cameras[name], start, end) for name in cameras),
        key=attrgetter("start"),
        reverse=True,
    )


def _load_camera(camera: CameraConfig, start: float, end: float) -> Iterator[Sighting]:
    rows = (
        _select()
        .where(
            Event.camera == camera.name,
            Event.start_time < end,
            (Event.end_time > start) | Event.end_time.is_null(),
        )
        .order_by(Event.start_time.desc(), Event.id)
        .dicts()
    )

    for row in in_pages(rows):
        sighting = _read(camera, row, end)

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
    )


def was_anybody_there(
    config: FrigateConfig, rule: Rule, start: float, end: float
) -> bool:
    """Tell whether somebody that a rule is about was there between two times."""
    return any(
        rule.was_there(sighting, config.cameras[sighting.camera], start, end)
        for sighting in load_sightings(config, get_cameras(config, rule), start, end)
    )


def get_cameras(config: FrigateConfig, rule: Rule) -> list[str]:
    """Get the cameras that a rule is about. It may name some that are gone."""
    return [
        name
        for name in config.cameras
        if not rule.config.cameras or name in rule.config.cameras
    ]
