"""Changes names everywhere at once: in tracked objects, their history, and review items."""

from collections.abc import Collection, Iterable
from typing import Any, cast

from peewee import SQL, Value, chunked, fn

from frigate.models import Event, ReviewSegment, Timeline
from frigate.names import known
from frigate.names.kinds import labels_of
from frigate.track.object_processing import REVIEW_MARGIN

# how many objects to change with one query
BATCH = 500

# models are never that certain, only somebody who has typed it in
GIVEN = 1.0


def give(events: list[Event], name: str | None, score: float = GIVEN) -> None:
    """Tell who some objects are.

    Args:
        events: The objects
        name: What they are called, or None to take their names away
        score: How certain that is
    """
    _change_objects([str(event.id) for event in events], name, score)
    former = {str(event.sub_label) for event in events if event.sub_label}
    _change_reviews(_find_reviews_of(events), former, name)


def rename(kind: str, name: str, new_name: str | None) -> list[dict[str, Any]] | None:
    """Change a name wherever it is.

    Args:
        kind: What it's the name of
        name: What it's called until now
        new_name: What to call it from now on. If somebody has this name already, both
            are the same one afterwards. None takes the name away

    Returns:
        Each object that has another name now, and when it was gone. None if nobody is
        called that
    """
    objects = known.read(
        Event.select(Event.id, Event.end_time).where(
            Event.label << labels_of(kind), Event.sub_label == name
        )
    )

    if not known.rename(kind, name, new_name) and not objects:
        return None

    if objects:
        # it stays as certain as it was
        _change_objects([object["id"] for object in objects], new_name, None)
        _change_reviews(_find_reviews_with(name), {name}, new_name)

    return objects


def _change_objects(ids: list[str], name: str | None, score: float | None) -> None:
    """Change the name of some objects.

    Args:
        ids: Which ones
        name: What they are called, or None to take their names away
        score: How certain that is, or None if that stays the same
    """
    changes: dict[Any, Any] = {Event.sub_label: name}

    if name is not None and score is None:
        # what was noted before they had a name stays like that
        has_name: Any = fn.json_type(Timeline.data, "$.sub_label") == "array"
        history = fn.json_set(Timeline.data, "$.sub_label[0]", name)
    else:
        has_name = Value(True)
        history = Timeline.data.update({"sub_label": name and [name, score]})
        changes[Event.data] = Event.data.update({"sub_label_score": name and score})

    for batch in chunked(ids, BATCH):
        Event.update(changes).where(Event.id << batch).execute()
        Timeline.update({Timeline.data: history}).where(
            Timeline.source_id << batch, has_name
        ).execute()


def _find_reviews_of(events: list[Event]) -> Iterable[ReviewSegment]:
    """Find the review items that some objects are part of."""
    found: dict[str, ReviewSegment] = {}

    for event in events:
        start = cast(float, event.start_time)
        end = cast(float | None, event.end_time) or start
        reviews = ReviewSegment.select(ReviewSegment.id, ReviewSegment.data).where(
            # looking into all of them would take long
            ReviewSegment.camera == event.camera,
            ReviewSegment.start_time <= end + REVIEW_MARGIN,
            ReviewSegment.end_time >= start - REVIEW_MARGIN,
            SQL("json_extract(data, '$.detections') LIKE ?", [f'%"{event.id}"%']),
        )
        found.update((review.id, review) for review in reviews)

    return found.values()


def _find_reviews_with(name: str) -> Iterable[ReviewSegment]:
    """Find the review items of somebody."""
    return list(
        ReviewSegment.raw(
            "SELECT id, data FROM reviewsegment WHERE EXISTS "
            "(SELECT 1 FROM json_each(data, '$.sub_labels') WHERE value = ?)",
            name,
        )
    )


def _change_reviews(
    reviews: Iterable[ReviewSegment], former: Collection[str], new_name: str | None
) -> None:
    """Change names in review items, after they have changed in the objects.

    Args:
        reviews: The review items
        former: What the ones were called until now that have changed
        new_name: What all of them are called now
    """
    for review in reviews:
        data = review.data
        ids = data.get("detections") or []
        objects = known.read(
            Event.select(Event.label, Event.sub_label).where(Event.id << ids)
        )
        names = [object["sub_label"] for object in objects]

        if len(objects) == len(ids):
            data["objects"] = [
                f"{object['label']}-verified"
                if object["sub_label"]
                else object["label"]
                for object in objects
            ]
        else:
            # nobody knows any more who those were that are gone
            names += [
                new_name if name in former else name
                for name in data.get("sub_labels") or []
            ]

        data["sub_labels"] = list(dict.fromkeys(filter(None, names)))
        ReviewSegment.update(data=data).where(ReviewSegment.id == review.id).execute()
