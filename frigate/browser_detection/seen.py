"""What the devices that show the UI see on a camera.

They look at the live view, which often shows more than the pictures for detection,
and with a better model if they have a GPU. This finds out what the server has missed
and makes sure that it gets tracked and saved like everything else.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from frigate.browser_detection.looks import SeenObject, SeenReport
from frigate.config import CameraConfig
from frigate.util.image import calculate_region, intersection_over_union
from frigate.util.matching import Box, distance, pair_up
from frigate.util.object import is_object_filtered

# devices report twice a second while they see something
FRESH_TIME = 1.5
MEMORY = 300.0
MAX_PLACES = 30

# seconds between two looks at a place where the server finds nothing, which double
# with every try
MIN_DELAY = 1.0
MAX_DELAY = 120.0

# what the server doesn't find in this many tries is saved on the word of a device
# that has seen it for this long
MIN_TRIES = 2
MIN_SEEN_TIME = 2.0

# The live view may show a little more or less than the pictures for detection. Only
# in frames where a device and the server agree on a place, both show the same
SAME_PLACE_IOU = 0.5
MIN_AGREED_FRAMES = 5

# how far a detection may be from where a device sees the same object, in sizes of
# the object. The live view is behind, so that moving objects are off
SAME_OBJECT_DISTANCE = 1.0


@dataclass
class _Place:
    """An object as devices see it."""

    label: str
    score: float
    box: Box
    has_moved: bool
    is_proven: bool
    first_seen_at: float
    seen_at: float
    # when the server should look there next
    look_at: float
    delay: float = MIN_DELAY
    tries: int = 0


class SeenObjects:
    """Compares what devices see on a camera with what the server finds."""

    def __init__(self, camera_config: CameraConfig) -> None:
        """Set up without knowing anything.

        Args:
            camera_config: The camera's config, whose object filters may change
        """
        self.camera_config = camera_config
        self.places: list[_Place] = []
        self.agreed_frames = 0

    def note(self, reports: Iterable[SeenReport], now: float) -> None:
        """Take in what devices see.

        Args:
            reports: What they have reported
            now: The current time in seconds
        """
        for objects, is_proven in reports:
            seen = [(obj, box) for obj in objects if (box := self._box(obj))]
            known = pair_up(
                [(place.label, place.box) for place in self.places],
                [(obj.label, box) for obj, box in seen],
            )
            place_of = {j: self.places[i] for i, j in known.items()}

            for j, (obj, box) in enumerate(seen):
                place = place_of.get(j)

                if place is None:
                    self.places.append(
                        _Place(
                            obj.label,
                            obj.score,
                            box,
                            obj.has_moved,
                            is_proven,
                            first_seen_at=now,
                            seen_at=now,
                            look_at=now,
                        )
                    )
                    continue

                if now - place.seen_at > FRESH_TIME:
                    # it's back, or another one is at the same place
                    place.first_seen_at = now

                place.score = obj.score
                place.box = box
                place.has_moved = obj.has_moved
                place.is_proven = is_proven
                place.seen_at = now

        if self.places:
            self.places = [p for p in self.places if now - p.seen_at <= MEMORY]
            self.places = self.places[-MAX_PLACES:]

    def where_to_look(
        self, tracked_objects: Iterable[dict[str, Any]], now: float
    ) -> list[tuple[str, Box]]:
        """Choose places where the server might find something new.

        Args:
            tracked_objects: What the server tracks already
            now: The current time in seconds

        Returns:
            Labels and boxes of the objects that should be there
        """
        # things that never move are no news, like parked cars
        fresh = [place for place in self._fresh(now) if place.has_moved]

        if not any(place.look_at <= now for place in fresh):
            return []

        tracked = pair_up(
            [(place.label, place.box) for place in fresh],
            [(obj["label"], obj["box"]) for obj in tracked_objects],
        )
        chosen = []

        for i, place in enumerate(fresh):
            if i not in tracked and place.look_at <= now:
                place.look_at = now + place.delay
                place.delay = min(MAX_DELAY, place.delay * 2)
                place.tries += 1
                chosen.append((place.label, place.box))

        return chosen

    def agreed_score(self, label: str, score: float, box: Box, now: float) -> float:
        """How sure a detection is, considering that a device may see the same.

        Args:
            label: What the server's detector has found
            score: How sure it is
            box: Where that is in the frame
            now: The current time in seconds

        Returns:
            The higher score of both
        """
        for place in self._fresh(now):
            if (
                place.label == label
                and place.score > score
                and distance(box, place.box) <= SAME_OBJECT_DISTANCE
            ):
                score = place.score

        return score

    def missed(
        self, detections: Sequence[tuple[Any, ...]], now: float
    ) -> list[tuple[Any, ...]]:
        """Find what devices see for certain and the server can't find.

        Args:
            detections: Everything that the server knows to be in the frame
            now: The current time in seconds

        Returns:
            Further detections of the same form
        """
        fresh = self._fresh(now)

        if not fresh:
            return []

        found = [(detection[0], detection[2]) for detection in detections]
        pairs = pair_up([(place.label, place.box) for place in fresh], found)

        if any(
            intersection_over_union(fresh[i].box, found[j][1]) >= SAME_PLACE_IOU
            for i, j in pairs.items()
        ):
            self.agreed_frames += 1

        if self.agreed_frames < MIN_AGREED_FRAMES:
            return []

        return [
            self._as_detection(place)
            for i, place in enumerate(fresh)
            if place.is_proven
            and place.has_moved
            and place.tries >= MIN_TRIES
            and now - place.first_seen_at >= MIN_SEEN_TIME
            and i not in pairs
            # the server may have another opinion on what it is
            and not any(
                intersection_over_union(place.box, box) >= SAME_PLACE_IOU
                for _, box in found
            )
        ]

    def _fresh(self, now: float) -> list[_Place]:
        return [place for place in self.places if now - place.seen_at <= FRESH_TIME]

    def _box(self, obj: SeenObject) -> Box | None:
        """Where an object is in the frame, or None if it doesn't count there."""
        height, width = self.camera_config.frame_shape
        left, top, right, bottom = obj.box
        box = (
            round(left * width),
            round(top * height),
            min(width - 1, round(right * width)),
            min(height - 1, round(bottom * height)),
        )
        w, h = box[2] - box[0], box[3] - box[1]

        if (
            w <= 0
            or h <= 0
            or is_object_filtered(
                (obj.label, obj.score, box, w * h, w / h),
                self.camera_config.objects.track,
                self.camera_config.objects.filters,
            )
        ):
            return None

        return box

    def _as_detection(self, place: _Place) -> tuple[Any, ...]:
        x1, y1, x2, y2 = place.box
        w, h = x2 - x1, y2 - y1
        # snapshots show this part of the frame
        region = calculate_region(self.camera_config.frame_shape, x1, y1, x2, y2, 320)
        return (place.label, place.score, place.box, w * h, w / h, region)
