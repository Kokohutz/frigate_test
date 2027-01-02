"""Decides whom to look at next.

Those come first whom somebody has given a name, as others are compared with them. Then
it's the turn of those who were recognized live, as that may have been somebody else than
the one in the picture that's saved. After that come those without a name, the latest ones
first.
"""

import time
from collections.abc import Collection
from typing import Any, NamedTuple, cast

from peewee import SQL, fn

from frigate.models import Appearance, Event, KnownName
from frigate.names.kinds import PEOPLE
from frigate.people.store import DAY, MAX_AGE, MAX_TRIES, TAPPED, Stage

# what models call a person of whom there's more to see than the face
LABEL = "person"

# So many sightings of somebody are enough to know their face. But what they wear today is
# something new each time
MAX_PER_PERSON = 30

# until then, their recordings aren't complete
MIN_AGE = 30.0


class Progress(NamedTuple):
    """How many people were looked at."""

    done: int
    waiting: int


def choose(models: str, stage: Stage, busy: Collection[str]) -> list[Event]:
    """Find somebody who wasn't described yet.

    Args:
        models: What describes them
        stage: What has to be looked at. Those are left out for whom that's done
        busy: The ids of those that others are looking at

    Returns:
        Their tracked object, or nobody if all are done
    """
    is_open = [Event.id.not_in(list(busy)), ~_is_done(models, stage)]
    event = (
        _choose_named(models, stage, is_open)
        or _latest(_was_only_recognized_live(), *is_open)
        or _latest(
            Event.sub_label.is_null(),
            Event.start_time > time.time() - MAX_AGE,
            *is_open,
        )
    )
    return [] if event is None else [event]


def _choose_named(models: str, stage: Stage, is_open: list[Any]) -> Event | None:
    rows = (
        Appearance.select(
            Appearance.person, fn.COUNT(Appearance.event).alias("sightings")
        )
        .where(
            Appearance.by_hand, Appearance.stage >= stage, Appearance.models == models
        )
        .group_by(Appearance.person)
        .dicts()
    )
    done = {row["person"]: row["sightings"] for row in cast(Any, rows)}
    people = KnownName.select(KnownName.id, KnownName.name).where(
        KnownName.kind == PEOPLE
    )

    # whoever was looked at the least comes first, which helps the most
    for person in sorted(people, key=lambda person: done.get(person.id, 0)):
        event = _latest(
            Event.sub_label == person.name,
            # models are never that certain, only somebody who has entered it
            fn.json_extract(Event.data, "$.sub_label_score") == 1,
            *(
                [Event.start_time > time.time() - DAY]
                if done.get(person.id, 0) >= MAX_PER_PERSON
                else []
            ),
            *is_open,
        )

        if event is not None:
            return event

    return None


def _latest(*wanted: Any) -> Event | None:
    event: Event | None = (
        Event.select()
        .where(Event.label == LABEL, *wanted, Event.end_time < time.time() - MIN_AGE)
        .order_by(Event.start_time.desc())
        .first()
    )
    return event


def _was_only_recognized_live() -> Any:
    """Describe those for a query who have a name that nobody has made sure of so far."""
    return Event.id << (
        Appearance.select(Appearance.event).where(
            Appearance.person.is_null(False), Appearance.stage == Stage.NOTHING
        )
    )


def _is_done(models: str, stage: Stage) -> Any:
    """Describe those for a query that nobody has to look at any more."""
    return fn.EXISTS(
        Appearance.select(SQL("1")).where(
            Appearance.event == Event.id,
            ((Appearance.stage >= stage) & (Appearance.models == models))
            | (Appearance.tries >= MAX_TRIES),
        )
    )


def get_progress(models: str) -> Progress:
    """Count those who were looked at, and those who still have to wait."""
    since = time.time() - MAX_AGE
    done = (
        Appearance.select()
        .where(
            Appearance.stage > Stage.NOTHING,
            Appearance.models == models,
            Appearance.time > since,
            # those are looked at once more in the recordings
            fn.INSTR(Appearance.event, TAPPED) == 0,
        )
        .count()
    )
    waiting = (
        Event.select(Event.id)
        .where(
            Event.label == LABEL,
            Event.sub_label.is_null() | _was_only_recognized_live(),
            Event.start_time > since,
            ~_is_done(models, Stage.SNAPSHOT),
        )
        .count()
    )
    return Progress(done, waiting)
