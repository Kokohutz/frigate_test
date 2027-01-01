"""Decides which recordings somebody listens to next.

What was recorded a moment ago comes first, as somebody may still have to know about it.
Then it's the turn of those that stand out, see ear.py, the most remarkable ones first.
Nobody listens to the others later on. There are thousands of them every day.
"""

import time
from collections.abc import Collection
from typing import Any, cast

from peewee import SQL, fn

from frigate.models import Event, Recordings
from frigate.sounds.ear import REMARKABLE

# seconds in which it's worth it to listen to everything
FRESH = 600.0
# after that, nobody listens to a recording anymore
MAX_AGE = 2 * 86400.0

# just like the index says, or SQLite doesn't use it
IS_WAITING = SQL("sound > 0")


def choose(
    cameras: Collection[str], count: int, busy: Collection[str]
) -> list[Recordings]:
    """Find recordings that nobody has listened to yet.

    Args:
        cameras: The cameras that somebody wants to hear
        count: How many to find at most
        busy: The ids of those that others are listening to

    Returns:
        Those first that matter the most
    """
    since = time.time() - FRESH
    is_open = [
        IS_WAITING,
        Recordings.camera << list(cameras),
        Recordings.id.not_in(list(busy)),
    ]
    found = _find(
        count,
        cast(Any, Recordings.start_time).desc(),
        *is_open,
        Recordings.start_time > since,
    )

    if len(found) < count:
        found += _find(
            count - len(found),
            cast(Any, Recordings.sound).desc(),
            *is_open,
            Recordings.start_time.between(time.time() - MAX_AGE, since),
            Recordings.sound >= REMARKABLE,
        )

    return found


def _find(count: int, order: Any, *wanted: Any) -> list[Recordings]:
    return list(
        Recordings.select(
            Recordings.id,
            Recordings.camera,
            Recordings.path,
            Recordings.start_time,
            Recordings.end_time,
        )
        .where(*wanted)
        .order_by(order)
        .limit(count)
    )


def count_waiting(cameras: Collection[str]) -> int:
    """Count the recordings that somebody should listen to."""
    now = time.time()
    return int(
        Recordings.select()
        .where(
            IS_WAITING,
            Recordings.camera << list(cameras),
            Recordings.start_time > now - MAX_AGE,
            (Recordings.start_time > now - FRESH) | (Recordings.sound >= REMARKABLE),
        )
        .count()
    )


def finish(id: str, loudness: float | None, is_measured: bool) -> None:
    """Note that somebody has listened to a recording.

    Args:
        id: The recording
        loudness: dBFS of what was recognized in it, or None if that's nothing
        is_measured: Whether the server measures by itself how loud the camera is
    """
    Recordings.update(sound=0).where(Recordings.id == id).execute()

    if loudness is not None:
        _set_level(min(-1, round(loudness)), Recordings.id == id, is_measured)
    elif not is_measured:
        _set_level(0, Recordings.id == id, False)


def give_up(measured: Collection[str]) -> None:
    """Leave out those that nobody has listened to in time.

    Args:
        measured: The cameras whose loudness the server measures by itself
    """
    now = time.time()
    old = Recordings.start_time < now - MAX_AGE
    _set_level(0, old & IS_WAITING & Recordings.camera.not_in(list(measured)), False)
    Recordings.update(sound=0).where(
        IS_WAITING,
        old | ((Recordings.start_time < now - FRESH) & (Recordings.sound < REMARKABLE)),
    ).execute()


def _set_level(level: int, wanted: Any, is_measured: bool) -> None:
    """Note how loud recordings are, which is also what keeps them if nothing moves.

    Args:
        level: dBFS, or 0 if there was no reason to keep them because of their sound
        wanted: Which recordings
        is_measured: Whether the server's own measurement has to stay, if there is one
    """
    Recordings.update(dBFS=level).where(
        wanted,
        *([fn.COALESCE(Recordings.dBFS, 0) == 0] if is_measured else []),
        *([~_has_sound()] if level == 0 else []),
    ).execute()


def _has_sound() -> Any:
    """Describe those for a query in which a sound is known, from whomever."""
    return fn.EXISTS(
        Event.select(SQL("1")).where(
            Event.camera == Recordings.camera,
            Event.start_time <= Recordings.end_time,
            fn.COALESCE(Event.end_time, Recordings.end_time) >= Recordings.start_time,
            fn.json_extract(Event.data, "$.type") == "audio",
        )
    )
