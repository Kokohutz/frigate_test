"""What the database says about the recordings in a folder."""

import os
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from peewee import Expression, ModelSelect, Value, fn

from frigate.models import Recordings


def below(folder: str) -> Expression:
    """The recordings whose files are in a folder.

    "0" is the character after "/". This can use the index on the path, which
    LIKE can't.
    """
    return between(f"{folder}/", f"{folder}0")


def outside(folders: Iterable[str]) -> Expression | None:
    """The recordings that are in none of these folders. None if that's all of them."""
    where: Expression | None = None

    for folder in folders:
        where = ~below(folder) if where is None else where & ~below(folder)

    return where


def between(first: str, last: str) -> Expression:
    """The recordings with a path between these two, which puts the oldest first."""
    return (Recordings.path > first) & (Recordings.path < last)


def hour_folder(root: str, time: datetime) -> str:
    """The folder that recordings of this time go to."""
    return f"{root}/{time.astimezone(UTC):%Y-%m-%d/%H}"


def column(query: "ModelSelect[Any]") -> list[Any]:
    """The values of a query for a single column."""
    return [row[0] for row in query.tuples()]


def known(paths: list[str]) -> set[str]:
    """Those of these files that the database knows."""
    return set(
        column(Recordings.select(Recordings.path).where(Recordings.path << paths))
    )


def ends(folder: str, count: int = 1) -> tuple[list[Any], list[Any]]:
    """The oldest and the newest recordings in a folder."""
    recordings = Recordings.select(Recordings.path, Recordings.start_time).where(
        below(folder)
    )
    return (
        list(recordings.order_by(Recordings.path).limit(count)),
        list(recordings.order_by(Recordings.path.desc()).limit(count)),
    )


def span(folder: str) -> tuple[float | None, float | None]:
    """When the oldest and the newest recording in a folder start.

    Below an hour, their paths are sorted by camera, not by time.
    """
    times: list[float | None] = []

    for found, pick in zip(ends(folder), (fn.MIN, fn.MAX)):
        hour = os.path.dirname(os.path.dirname(found[0].path)) if found else ""
        times.append(
            Recordings.select(pick(Recordings.start_time)).where(below(hour)).scalar()
            if hour
            else None
        )

    return times[0], times[1]


def count_and_size(where: Expression) -> tuple[int, float]:
    """How many recordings there are, and how much they take in MiB."""
    count, size = (
        Recordings.select(fn.COUNT(Recordings.id), fn.SUM(Recordings.segment_size))
        .where(where)
        .scalar(as_tuple=True)
    )
    return count, size or 0.0


def point_to(old: str, new: str, ids: list[str]) -> None:
    """These recordings aren't in one folder any more, but in the other one."""
    path = Value(new).concat(fn.SUBSTR(Recordings.path, len(old) + 1))
    Recordings.update({Recordings.path: path}).where(
        Recordings.id << ids, below(old)
    ).execute()
