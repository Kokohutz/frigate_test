"""Keeps what was read on license plates, and whose they are."""

import time
from collections.abc import Iterator
from enum import IntEnum
from typing import Any, NamedTuple, cast

import numpy as np
from peewee import SQL, fn

from frigate.models import Event, KnownName, KnownPlate, PlateReading
from frigate.plates.reading import CHARACTERS, LOWEST, MAX_LENGTH, Reading, pool

# after that many attempts, nobody will ever be able to look at a vehicle
MAX_TRIES = 3

# So many of the latest pictures are kept. They take up 2 KB each
MAX_PICTURES = 5000


class Stage(IntEnum):
    """What somebody has looked at to read a plate."""

    # at most, a viewing device has seen it live
    LIVE = 0
    RECORDINGS = 1


class Note(NamedTuple):
    """What's known about the plate of a vehicle."""

    # the tracked object
    id: str
    # None if nobody could read anything
    text: str | None
    # None if somebody has entered it, and nobody has read it before
    reading: Reading | None
    stage: Stage = Stage.LIVE
    models: str | None = None
    # whether somebody has entered the text
    is_by_hand: bool = False
    # the id of the KnownName that it isn't, as somebody has said
    ruled_out: int | None = None


def load(id: str) -> Note | None:
    """Get what's known about the plate of a vehicle."""
    return next(_read(PlateReading.event == id), None)


def load_readings() -> Iterator[Note]:
    """Get everything that could be read, for all vehicles that there are."""
    return _read(PlateReading.text.is_null(False))


def _read(*wanted: Any) -> Iterator[Note]:
    rows = (
        PlateReading.select(
            # only the pictures take time
            PlateReading.event,
            PlateReading.text,
            PlateReading.certainty,
            PlateReading.evidence,
            PlateReading.votes,
            PlateReading.width,
            PlateReading.stage,
            PlateReading.models,
            PlateReading.by_hand,
            PlateReading.ruled_out,
        )
        .where(*wanted)
        .dicts()
    )

    for row in cast(Any, rows):
        yield Note(
            row["event"],
            row["text"],
            _unpack(row),
            Stage(row["stage"]),
            row["models"],
            bool(row["by_hand"]),
            row["ruled_out"],
        )


def _unpack(row: dict[str, Any]) -> Reading | None:
    if row["evidence"] is None:
        return None

    numbers = np.frombuffer(row["evidence"], np.uint8).astype(np.float32)
    evidence = numbers.reshape(MAX_LENGTH, len(CHARACTERS)) / 255 * LOWEST
    return Reading(row["text"], row["certainty"], evidence, row["votes"], row["width"])


def _pack(evidence: np.ndarray) -> bytes:
    return (evidence / LOWEST * 255).round().clip(0, 255).astype(np.uint8).tobytes()


def save(note: Note, time: float, picture: bytes | None) -> None:
    """Keep what a plate says.

    Args:
        note: What's known about it
        time: When the vehicle came
        picture: The plate, or None to keep the one that there is
    """
    reading = note.reading
    values: dict[str, Any] = {
        "time": time,
        "models": note.models,
        "stage": note.stage,
        "tries": 0,
        "text": note.text,
        "certainty": None if reading is None else reading.certainty,
        "evidence": None if reading is None else _pack(reading.evidence),
        "votes": None if reading is None else reading.votes,
        "width": None if reading is None else reading.width,
        "by_hand": note.is_by_hand,
        "ruled_out": note.ruled_out,
    }

    if picture is not None:
        values["picture"] = picture

    PlateReading.insert(event=note.id, **values).on_conflict(
        conflict_target=[PlateReading.event], update=values
    ).execute()


def note_failure(id: str, time: float) -> None:
    """Remember that nobody could look at a vehicle, for example as the video is broken."""
    PlateReading.insert(event=id, time=time, tries=1).on_conflict(
        conflict_target=[PlateReading.event], update={"tries": PlateReading.tries + 1}
    ).execute()


def rule_out(id: str, vehicle: int | None) -> None:
    """Note that a vehicle isn't the one that it seems to be."""
    PlateReading.update(ruled_out=vehicle).where(PlateReading.event == id).execute()


def load_picture(id: str) -> bytes | None:
    """Get the picture of a plate."""
    picture = (
        PlateReading.select(PlateReading.picture)
        .where(PlateReading.event == id)
        .scalar()
    )
    return None if picture is None else bytes(picture)


def load_known() -> dict[str, tuple[int, str]]:
    """Get the plates that belong to somebody.

    Returns:
        For each plate the id and the name of its vehicle
    """
    rows = (
        KnownPlate.select(KnownPlate.text, KnownPlate.vehicle, KnownName.name)
        .join(KnownName, on=(KnownName.id == KnownPlate.vehicle))
        .order_by(KnownPlate.created_at)
        .tuples()
    )
    return {text: (vehicle, name) for text, vehicle, name in cast(Any, rows)}


def link(plate: str, vehicle: int) -> None:
    """Note whose plate it is. It can't belong to two vehicles."""
    values = {"text": plate, "vehicle": vehicle}
    KnownPlate.insert(pooled=pool(plate), created_at=time.time(), **values).on_conflict(
        conflict_target=[KnownPlate.pooled], update=values
    ).execute()


def find_owner(plate: str) -> int | None:
    """Get the id of the name of the vehicle that has this plate."""
    row = KnownPlate.get_or_none(KnownPlate.pooled == pool(plate))
    return None if row is None else int(row.vehicle)


def unlink(plate: str) -> None:
    """Forget whose plate it is."""
    KnownPlate.delete().where(KnownPlate.pooled == pool(plate)).execute()


def replace_vehicle(vehicle: int, other: int | None) -> None:
    """Give the plates of a vehicle to another name, or forget them."""
    if other is None:
        KnownPlate.delete().where(KnownPlate.vehicle == vehicle).execute()
    else:
        KnownPlate.update(vehicle=other).where(KnownPlate.vehicle == vehicle).execute()

    PlateReading.update(ruled_out=other).where(
        PlateReading.ruled_out == vehicle
    ).execute()


def clean_up() -> None:
    """Forget what was read on vehicles that are gone, and old pictures."""
    PlateReading.delete().where(
        ~fn.EXISTS(Event.select(SQL("1")).where(Event.id == PlateReading.event))
    ).execute()
    oldest = (
        PlateReading.select(PlateReading.time)
        .where(PlateReading.picture.is_null(False))
        .order_by(PlateReading.time.desc())
        .offset(MAX_PICTURES)
        .limit(1)
        .scalar()
    )

    if oldest is not None:
        PlateReading.update(picture=None).where(
            PlateReading.time <= oldest, PlateReading.picture.is_null(False)
        ).execute()


def forget_everything() -> None:
    """Delete what was read on all vehicles. Whose plates are known stays."""
    PlateReading.delete().execute()
