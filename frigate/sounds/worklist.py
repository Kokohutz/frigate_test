"""Decides which recordings somebody listens to next.

What was recorded a moment ago comes first, as somebody may still have to know about it.
Then it's the turn of those that sound unusual, see ear.py, the most remarkable ones first.
Nobody listens to the others later on. There are thousands of them every day.
"""

import time
from collections.abc import Collection
from enum import Enum, auto
from typing import Any, cast

from peewee import SQL, fn

from frigate.models import Event, Recordings
from frigate.sounds.ear import REMARKABLE, UNUSUAL

# seconds in which it's worth it to listen to everything
FRESH = 600.0
# after that, nobody listens to a recording anymore
MAX_AGE = 2 * 86400.0

# seconds that an event of a sound doesn't exceed, even if a dog barks all night
LONGEST_SOUND = 86400.0

# just like the index says, or SQLite doesn't use it
IS_WAITING = SQL("sound > 0")


class Scope(Enum):
    """What somebody has the time for."""

    # everything from a moment ago, and what's unusual from before
    ALL = auto()
    # only what's unusual
    UNUSUAL = auto()
    # only what was remarkable a moment ago
    URGENT = auto()


# what a recording from a moment ago has to be rated at least
_LOWEST = {Scope.ALL: 0.0, Scope.UNUSUAL: UNUSUAL, Scope.URGENT: REMARKABLE}


def choose(
    cameras: Collection[str], count: int, busy: Collection[str], scope: Scope
) -> list[Recordings]:
    """Find recordings that nobody has listened to yet.

    Args:
        cameras: The cameras that somebody wants to hear
        count: How many to find at most
        busy: The ids of those that others are listening to
        scope: Which ones come into question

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
        Recordings.sound >= _LOWEST[scope],
    )

    if len(found) < count and scope != Scope.URGENT:
        found += _find(
            count - len(found),
            cast(Any, Recordings.sound).desc(),
            *is_open,
            Recordings.start_time.between(time.time() - MAX_AGE, since),
            Recordings.sound >= UNUSUAL,
        )

    return found


def find_rating(cameras: Collection[str], busy: Collection[str]) -> float:
    """Tell how remarkable the most remarkable recording is that still waits.

    Args:
        cameras: The cameras that somebody wants to hear
        busy: The ids of those that don't come into question

    Returns:
        Its rating, see ear.py, or 0 if there's none
    """
    found = (
        Recordings.select(Recordings.sound)
        .where(
            IS_WAITING,
            Recordings.camera << list(cameras),
            Recordings.id.not_in(list(busy)),
            Recordings.start_time > time.time() - MAX_AGE,
        )
        .order_by(cast(Any, Recordings.sound).desc())
        .limit(1)
        .scalar()
    )
    return float(found or 0)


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
            (Recordings.start_time > now - FRESH) | (Recordings.sound >= UNUSUAL),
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


def tidy_up(measured: Collection[str]) -> None:
    """Do what has to be done from time to time.

    That's leaving out those that nobody has listened to in time. Besides, what came right
    after a sound is still kept, as nobody knew yet that it was over.

    Args:
        measured: The cameras whose loudness the server measures by itself
    """
    now = time.time()
    others = Recordings.camera.not_in(list(measured))
    old = Recordings.start_time < now - MAX_AGE
    _set_level(0, old & IS_WAITING & others, False)
    Recordings.update(sound=0).where(
        IS_WAITING,
        old | ((Recordings.start_time < now - FRESH) & (Recordings.sound < UNUSUAL)),
    ).execute()
    _set_level(
        0,
        (Recordings.start_time > now - MAX_AGE)
        & (Recordings.sound == 0)
        & (Recordings.dBFS < 0)
        & others
        & _has_sound(FRESH),
        False,
    )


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


def _has_sound(before: float = 0) -> Any:
    """Describe those for a query in which a sound is known, from whomever.

    Args:
        before: How many seconds ago it may have been over when the recording began
    """
    return fn.EXISTS(
        Event.select(SQL("1")).where(
            Event.camera == Recordings.camera,
            # the first one is only there so that it doesn't read years of events
            Event.start_time.between(
                Recordings.start_time - LONGEST_SOUND, Recordings.end_time
            ),
            fn.COALESCE(Event.end_time, Recordings.end_time)
            >= Recordings.start_time - before,
            fn.json_extract(Event.data, "$.type") == "audio",
        )
    )
