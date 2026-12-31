"""Keeps what people looked like, as numbers that can be compared."""

import time
from collections.abc import Collection, Sequence
from enum import IntEnum
from typing import Any, NamedTuple, cast

import numpy as np
from peewee import SQL, fn

from frigate.models import Appearance, Event

FACE_LENGTH = 128
CLOTHES_LENGTH = 256
PLACE_LENGTH = 6

# more of the same moment tell hardly anything new
MAX_FACES = 4

# after that many attempts, nobody will ever be able to describe somebody
MAX_TRIES = 3

# So many sightings of everybody are kept when the recordings are gone
MAX_KEPT = 100

DAY = 24 * 60 * 60
# People are compared with those from this long ago, and older ones aren't looked at
MAX_AGE = 30 * DAY

NO_FACES = np.zeros((0, FACE_LENGTH), np.float32)
NO_PLACES = np.zeros((0, PLACE_LENGTH), np.float32)


class Stage(IntEnum):
    """What somebody has looked at to describe a person."""

    # at most, a viewing device has seen them live
    NOTHING = 0
    # the recordings show more, but whoever did it couldn't decode them
    SNAPSHOT = 1
    EVERYTHING = 2


class Looks(NamedTuple):
    """What somebody looked like when they were seen."""

    # the tracked object
    id: str
    time: float
    # one row for each face, the best one first. All rows have a length of 1
    faces: np.ndarray
    # how well the model could make out each of them, from 0 to 1
    quality: np.ndarray
    # how much of each one can be seen, which is around 0.3 if the picture is sharp
    detail: np.ndarray
    # Where each one was: its left, upper, right and lower end, and the left and right end
    # of whoever has it, as shares of the picture
    places: np.ndarray
    clothes: np.ndarray | None
    # who it is, if that's known, and whether somebody has said so
    person: int | None = None
    is_certain: bool = False
    # who it isn't, as somebody has said
    ruled_out: frozenset[int] = frozenset()


def save(looks: Looks, models: str, stage: Stage) -> None:
    """Keep what somebody looked like.

    Args:
        looks: What's known about them
        models: What has made the numbers
        stage: What somebody has looked at for that
    """
    values = {
        "time": looks.time,
        "models": models,
        "stage": stage,
        "tries": 0,
        "faces": _pack(looks.faces[:MAX_FACES]) if len(looks.faces) else None,
        "quality": _round(looks.quality[:MAX_FACES], 3),
        "detail": _round(looks.detail[:MAX_FACES], 3),
        "places": _round(looks.places[:MAX_FACES], 4),
        "clothes": None if looks.clothes is None else _pack(looks.clothes),
        "person": looks.person,
        "by_hand": looks.is_certain,
    }
    # what somebody has ruled out stays
    Appearance.insert(event=looks.id, **values).on_conflict(
        conflict_target=[Appearance.event], update=values
    ).execute()


def note_failure(id: str, time: float) -> None:
    """Remember that somebody couldn't be described, for example as the video is broken."""
    Appearance.insert(event=id, time=time, tries=1).on_conflict(
        conflict_target=[Appearance.event], update={"tries": Appearance.tries + 1}
    ).execute()


def load(ids: Collection[str], models: str) -> list[Looks]:
    """Get what some of them looked like."""
    return _read(Appearance.event << list(ids), Appearance.models == models)


def load_known(
    models: str, times: tuple[float, float] = (0, float("inf"))
) -> list[Looks]:
    """Get those whose name is known, the latest ones first.

    Args:
        models: What has made the numbers
        times: Those who have got their name by themselves have to be from this time.
            There are many of them, and nobody learns their faces
    """
    return _read(
        Appearance.person.is_null(False),
        Appearance.models == models,
        Appearance.by_hand | Appearance.time.between(*times),
    )


def load_mistaken(models: str) -> list[Looks]:
    """Get those of whom somebody has said that they are not who it seems."""
    return _read(Appearance.ruled_out.is_null(False), Appearance.models == models)


def load_unknown(models: str, limit: int, has_face: bool = False) -> list[Looks]:
    """Get those without a name, the latest ones first.

    Args:
        models: What has made the numbers
        limit: How many to get at most
        has_face: Leave out those whose face nobody has seen
    """
    return _read(
        *([Appearance.faces.is_null(False)] if has_face else []),
        Appearance.person.is_null(),
        Appearance.time > time.time() - MAX_AGE,
        Appearance.models == models,
        # one that has a name from somebody else isn't unknown
        fn.EXISTS(
            Event.select(SQL("1")).where(
                Event.id == Appearance.event, Event.sub_label.is_null()
            )
        ),
        limit=limit,
    )


def _read(*wanted: Any, limit: int | None = None) -> list[Looks]:
    rows = (
        Appearance.select()
        .where(*wanted)
        .order_by(Appearance.time.desc())
        .limit(limit)
        .dicts()
    )
    return [_unpack(row) for row in cast(list[dict[str, Any]], rows)]


def _unpack(row: dict[str, Any]) -> Looks:
    faces = _to_numbers(row["faces"])
    return Looks(
        row["event"],
        row["time"],
        NO_FACES if faces is None else faces.reshape(-1, FACE_LENGTH),
        np.array(row["quality"] or [], np.float32),
        np.array(row["detail"] or [], np.float32),
        np.array(row["places"] or [], np.float32).reshape(-1, PLACE_LENGTH),
        _to_numbers(row["clothes"]),
        row["person"],
        bool(row["by_hand"]),
        frozenset(row["ruled_out"] or []),
    )


def _round(values: np.ndarray, digits: int) -> list[Any]:
    # as numbers with 64 bits, they are short if they are written down
    rounded: list[Any] = values.astype(float).round(digits).tolist()
    return rounded


def _pack(numbers: np.ndarray) -> bytes:
    return numbers.astype("<f2").tobytes()


def _to_numbers(data: bytes | None) -> np.ndarray | None:
    return None if data is None else np.frombuffer(data, "<f2").astype(np.float32)


def set_person(ids: Sequence[str], person: int | None, is_certain: bool) -> None:
    """Note who some of them are, as far as they were described already.

    Args:
        ids: The tracked objects
        person: The id of their KnownName, or None if they have no name any more
        is_certain: Whether somebody has said so
    """
    Appearance.update(person=person, by_hand=is_certain).where(
        Appearance.event << list(ids)
    ).execute()


def rule_out(id: str, person: int) -> None:
    """Note that somebody isn't who it seems."""
    row = Appearance.get_or_none(Appearance.event == id)

    if row is not None:
        Appearance.update(
            ruled_out=sorted({*(row.ruled_out or []), person}),
        ).where(Appearance.event == id).execute()


def replace_person(person: int, other: int | None) -> None:
    """Move everything that's known about somebody to another name, or forget it."""
    Appearance.update(person=other, by_hand=other is not None).where(
        Appearance.person == person
    ).execute()


def clean_up(models: str | None) -> None:
    """Forget those whose tracked object is gone.

    Only the faces of those stay who have a name, to recognize them the next time.

    Args:
        models: What describes people now. Numbers of others are of no use
    """
    is_gone = ~fn.EXISTS(Event.select(SQL("1")).where(Event.id == Appearance.event))
    is_useful = (
        Appearance.person.is_null(False)
        & Appearance.by_hand
        & Appearance.faces.is_null(False)
        & (Appearance.models == models)
    )
    Appearance.delete().where(is_gone, ~is_useful).execute()

    people = (
        Appearance.select(Appearance.person)
        .where(is_gone)
        .group_by(Appearance.person)
        .having(fn.COUNT(Appearance.event) > MAX_KEPT)
    )

    for person in [row.person for row in people]:
        kept = (
            Appearance.select(Appearance.event)
            .where(Appearance.person == person, is_gone)
            .order_by(Appearance.time.desc())
            .limit(MAX_KEPT)
        )
        Appearance.delete().where(
            Appearance.person == person, is_gone, Appearance.event.not_in(kept)
        ).execute()

    # clothes don't tell anything after such a long time
    Appearance.update(clothes=None).where(
        is_gone, Appearance.clothes.is_null(False)
    ).execute()


def forget_everything() -> None:
    """Delete all of the numbers."""
    Appearance.delete().execute()
