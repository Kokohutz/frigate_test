"""Keeps the names that somebody has given, with a picture of each."""

import time
from collections.abc import Collection
from typing import Any, cast

from peewee import SQL, NodeList, fn

from frigate.models import Event, KnownName
from frigate.names.kinds import kind_of, labels_of
from frigate.names.pictures import make_picture
from frigate.people import store as people
from frigate.plates import store as plates

MAX_NAMES = 200

# seconds in which somebody notices that they have made a mistake
UNDO_TIME = 600.0


def list_known(
    label: str | None, cameras: Collection[str], sees_all: bool, logos: Collection[str]
) -> list[dict[str, Any]]:
    """Find out who has a name.

    Args:
        label: Only those that a model may call this, None for everybody
        cameras: The cameras that the user may see
        sees_all: Whether these are all there are
        logos: What's saved in the same place, but isn't a name

    Returns:
        How often each of them was seen, and when and where that was the last time.
        That one is first that was seen last. Those that weren't seen for so long that
        nothing of it is left are at the end
    """
    seen = _find_seen(label, cameras, logos)
    kept = _find_kept(label)

    # those from before there were pictures
    if new := [key for key, row in kept.items() if not row.picture_of and key in seen]:
        for key in new:
            keep(key[1], list(Event.select().where(Event.id == seen[key]["last_id"])))

        kept = _find_kept(label)

    names = []

    for key in {**seen, **kept}:
        row = kept.get(key)
        # somebody at a camera that this user can't see isn't of their business
        may_see = sees_all or (row is not None and row.camera in cameras)

        if key not in seen and not may_see:
            continue

        names.append(
            {
                "kind": key[0],
                "name": key[1],
                **seen.get(
                    key,
                    {
                        "label": labels_of(key[0])[0],
                        "count": 0,
                        "last_seen": None,
                        "last_id": None,
                        "camera": None,
                    },
                ),
                # a new address for each picture, so that browsers can keep it
                "picture": f"{row.id}-{row.picture_of}"
                if row is not None and row.picture_of and may_see
                else None,
            }
        )

    def order(name: dict[str, Any]) -> tuple[float, float]:
        row = kept.get((name["kind"], name["name"]))
        return -(name["last_seen"] or 0), -cast(float, row.created_at if row else 0)

    return sorted(names, key=order)[:MAX_NAMES]


def _find_seen(
    label: str | None, cameras: Collection[str], logos: Collection[str]
) -> dict[tuple[str, str], dict[str, Any]]:
    """Look for names in the tracked objects that there are at the moment."""
    # with the plus, SQLite doesn't look for it in an index of the cameras, but uses the
    # one that has everything that this needs
    camera = NodeList((SQL("+"), Event.camera))
    query = (
        # SQLite takes the other columns from the row with the latest time
        Event.select(
            Event.label,
            Event.sub_label.alias("name"),
            fn.COUNT(Event.id).alias("count"),
            fn.MAX(Event.start_time).alias("last_seen"),
            Event.id.alias("last_id"),
            Event.camera,
        )
        .where(
            Event.sub_label.is_null(False),
            Event.sub_label != "",
            Event.sub_label.not_in(list(logos)),
            camera << list(cameras),
            *([] if label is None else [Event.label << labels_of(kind_of(label))]),
        )
        .group_by(Event.label, Event.sub_label)
    )
    seen: dict[tuple[str, str], dict[str, Any]] = {}

    for row in read(query):
        key = (kind_of(row["label"]), row.pop("name"))
        other = seen.get(key)

        if other is None:
            seen[key] = row
        else:
            # a model wasn't sure whether it's a dog or a cat
            newest = max(row, other, key=lambda seen: seen["last_seen"])
            seen[key] = {**newest, "count": row["count"] + other["count"]}

    return seen


def read(query: Any) -> list[dict[str, Any]]:
    """Get only what was selected, which is quicker than making objects of it."""
    return list(query.dicts())


def _find_kept(label: str | None) -> dict[tuple[str, str], KnownName]:
    """Look for names that somebody has given, whether or not they were seen lately."""
    rows = KnownName.select(
        # only the pictures take time
        KnownName.id,
        KnownName.kind,
        KnownName.name,
        KnownName.created_at,
        KnownName.picture_of,
        KnownName.camera,
    )

    if label is not None:
        rows = rows.where(KnownName.kind == kind_of(label))

    return {(row.kind, row.name): row for row in rows}


def keep(name: str, events: list[Event]) -> None:
    """Remember somebody, also for when the recordings of them are gone.

    Args:
        name: What they are called
        events: Where they were seen
    """
    for kind in {kind_of(str(event.label)) for event in events}:
        row = KnownName.get_or_none(KnownName.kind == kind, KnownName.name == name)

        if row is not None and row.picture is not None:
            continue

        same = [event for event in events if kind_of(str(event.label)) == kind]
        best = max(same, key=_rate)
        picture = make_picture(best)

        if row is not None and picture is None:
            continue

        KnownName.insert(
            kind=kind,
            name=name,
            created_at=time.time(),
            picture=picture,
            picture_of=None if picture is None else best.id,
            camera=best.camera,
        ).on_conflict(
            conflict_target=[KnownName.kind, KnownName.name],
            preserve=[KnownName.picture, KnownName.picture_of, KnownName.camera],
        ).execute()


def _rate(event: Event) -> tuple[bool, float]:
    """Tell how well somebody can be seen."""
    box = (event.data or {}).get("box") or [0, 0, 0, 0]
    return bool(event.has_snapshot), box[2] * box[3]


def set_picture(event: Event) -> bool:
    """Show somebody the way they are in this picture.

    Args:
        event: Where they were seen. It has to have their name

    Returns:
        Whether there is a picture
    """
    picture = make_picture(event)

    if picture is None:
        return False

    KnownName.insert(
        kind=kind_of(str(event.label)),
        name=event.sub_label,
        created_at=time.time(),
        picture=picture,
        picture_of=event.id,
        camera=event.camera,
    ).on_conflict(
        conflict_target=[KnownName.kind, KnownName.name],
        preserve=[KnownName.picture, KnownName.picture_of, KnownName.camera],
    ).execute()
    return True


def forget_picture(id: str) -> None:
    """Don't show anybody as they are in this picture, as it shows somebody else.

    Args:
        id: The tracked object that it's from
    """
    KnownName.update(picture=None, picture_of=None).where(
        KnownName.picture_of == id
    ).execute()


def drop(names: Collection[str]) -> None:
    """Forget names that somebody has only just come up with, if nobody has them any more.

    Args:
        names: Those that somebody has taken back
    """
    rows = KnownName.select(KnownName.id, KnownName.kind, KnownName.name).where(
        KnownName.name << list(names), KnownName.created_at > time.time() - UNDO_TIME
    )

    for row in rows:
        is_used = (
            Event.select(Event.id)
            .where(Event.sub_label == row.name, Event.label << labels_of(row.kind))
            .exists()
        )

        if not is_used:
            KnownName.delete().where(KnownName.id == row.id).execute()
            _replace(row.id, None)


def _replace(id: int, other: int | None) -> None:
    """Move everything that's known about a name to another one, or forget it."""
    people.replace_person(id, other)
    plates.replace_vehicle(id, other)


def rename(kind: str, name: str, new_name: str | None) -> bool:
    """Call somebody something else, or forget them.

    Args:
        kind: What it's the name of
        name: What it's called until now
        new_name: What to call it from now on. None if nobody needs it any more

    Returns:
        Whether they were known
    """
    row = KnownName.get_or_none(KnownName.kind == kind, KnownName.name == name)

    if row is None or new_name == name:
        return row is not None

    other = KnownName.get_or_none(KnownName.kind == kind, KnownName.name == new_name)

    if new_name is not None and other is None:
        KnownName.update(name=new_name).where(KnownName.id == row.id).execute()
        return True

    if other is not None and other.picture is None:
        KnownName.update(
            picture=row.picture, picture_of=row.picture_of, camera=row.camera
        ).where(KnownName.id == other.id).execute()

    KnownName.delete().where(KnownName.id == row.id).execute()
    _replace(row.id, None if other is None else other.id)
    return True
