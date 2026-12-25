"""Follows objects through the pictures of a recording and finds out which are new.

There's only a picture every second or two. Somebody who walks has moved on by a few
times their own width until the next one, a car by many. On the other hand, a single
wrong detection doesn't matter as long as nothing similar is in the pictures around it.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from statistics import median
from typing import NamedTuple

import numpy as np

from frigate.second_look.looks import Area

# models don't agree on what these are, and neither do people from far away
SIMILAR_LABELS = (
    {"car", "truck", "bus", "motorcycle", "van", "school_bus"},
    {"dog", "cat", "bear", "horse", "sheep", "cow", "goat", "fox", "raccoon", "deer"},
)

# boxes that overlap this much show the same object
SAME_BOX_IOU = 0.5
# or if most of the smaller one is inside of the larger one, which isn't much larger
SAME_BOX_INSIDE = 0.85
SAME_BOX_SHARE = 0.25
# how close to the border of a closer look something counts as cut off, in its sizes
CUT_OFF = 0.01

# after so many seconds, it would be a guess that it's still the same object
MAX_GAP = 5.0
# How far an object may be from where it's expected: that many times its longer side,
# plus some for each second. Somebody who runs makes two body heights a second
MAX_JUMP = 0.5
MAX_SPEED = 2.0
# how many times larger it may get until the next picture
MAX_GROWTH = 2.5

# How often an object has to be found, which is once more if others are around that it
# could be mixed up with
MIN_SIGHTINGS = 2
# What drives by may only be in a single picture, where it has to be this sure
SINGLE_SCORE = 0.85
# how far it must get, in times of its longer side
MIN_MOVED = 0.3
# Mistakes usually stay where they are. What gets this far, and is seen this often on its
# way, is real even if no picture shows it clearly. So its score may be this much lower
FOLLOWED_SIGHTINGS = 5
FOLLOWED_WAY = 1.0
FOLLOWED_BONUS = 0.15

# The time of a recording and that of live detection are up to this far apart
MAX_DELAY = 3.0
DELAY_STEP = 0.25
DELAYS = np.arange(-MAX_DELAY, MAX_DELAY + DELAY_STEP / 2, DELAY_STEP)
# It takes some sightings of objects that move to find out how far exactly. With the
# right delay, they are close to known ones, and closer than with others
MIN_COMPARED = 10
MIN_CLOSENESS = 0.45
MIN_CONTRAST = 1.5
MIN_WAY = 1.0
DELAY_PRECISION = 0.5

# how far from the way of a known object something may be to count as the same, in its
# own widths and heights. On top comes how exact the way was noted
KNOWN_DISTANCE = (1.0, 0.5)
PATH_PRECISION = 0.05
# how much of its way that has to be the case for
KNOWN_SHARE = 1 / 3
# what overlaps with something known this much is probably only another part of it
KNOWN_OVERLAP = 0.6


class Detection(NamedTuple):
    """Something that a model has found in a picture."""

    label: str
    score: float
    box: Area


class Picture(NamedTuple):
    """What was found in one picture of a recording."""

    time: float
    detections: list[Detection]


class Sighting(NamedTuple):
    """Where an object was at some time, and how sure the model was."""

    time: float
    score: float
    box: Area


@dataclass
class FoundObject:
    """An object with all pictures that it was found in."""

    label: str
    sightings: list[Sighting] = field(default_factory=list)

    @property
    def start(self) -> float:
        return self.sightings[0].time

    @property
    def end(self) -> float:
        return self.sightings[-1].time

    @property
    def score(self) -> float:
        """How sure the model usually was."""
        return median(sighting.score for sighting in self.sightings)

    @property
    def best(self) -> Sighting:
        """Where there's the most to see of it."""
        return max(self.sightings, key=lambda s: s.score * math.sqrt(_area(s.box)))


class KnownObject(NamedTuple):
    """An object that was found and saved before."""

    label: str
    start: float
    end: float
    # time and place of its bottom center, whenever it had moved on
    path: list[tuple[float, float, float]]
    id: str = ""
    # who has found it, if not the server itself
    found_by: str | None = None
    # who or what it is, if somebody has recognized it
    name: str | None = None

    def is_around(self, obj: FoundObject) -> bool:
        """Whether it could be mixed up with another object."""
        return (
            are_similar(self.label, obj.label)
            and self.start <= obj.end + MAX_DELAY
            and self.end >= obj.start - MAX_DELAY
        )


def are_similar(label: str, other: str) -> bool:
    """Whether two labels may mean the same object."""
    return label == other or any(
        label in group and other in group for group in SIMILAR_LABELS
    )


def combine_looks(
    looks: Iterable[tuple[Area, Sequence[Detection]]],
) -> list[Detection]:
    """Combine what was found in several looks at the same picture.

    Args:
        looks: The part of the picture that each one showed, and what was found in it

    Returns:
        Every object once, as it was recognized best
    """
    found = [
        detection
        for area, detections in looks
        for detection in detections
        # what matters is in the middle of at least one of them
        if not _is_cut_off(detection.box, area)
    ]
    kept: list[Detection] = []

    for detection in sorted(found, key=lambda d: -d.score):
        if not any(
            are_similar(detection.label, other.label)
            and _is_same_box(detection.box, other.box)
            for other in kept
        ):
            kept.append(detection)

    return kept


def follow(pictures: Iterable[Picture], aspect: float) -> list[FoundObject]:
    """Find out which detections belong to the same object.

    Args:
        pictures: What was found in each of them, in their order
        aspect: Width of the pictures divided by their height

    Returns:
        The objects with all their sightings
    """
    times: list[float] = []
    done: list[FoundObject] = []
    active: list[FoundObject] = []

    for time, detections in pictures:
        times.append(time)
        done += [obj for obj in active if time - obj.end > MAX_GAP]
        active = [obj for obj in active if time - obj.end <= MAX_GAP]
        fits = sorted(
            (how_far, i, j)
            for i, obj in enumerate(active)
            for j, detection in enumerate(detections)
            if (how_far := _how_far(obj, detection, time, aspect)) <= 1
        )
        used_objects: set[int] = set()
        used_detections: set[int] = set()

        for _, i, j in fits:
            if i not in used_objects and j not in used_detections:
                used_objects.add(i)
                used_detections.add(j)
                _, score, box = detections[j]
                active[i].sightings.append(Sighting(time, score, box))

        active += [
            FoundObject(label, [Sighting(time, score, box)])
            for j, (label, score, box) in enumerate(detections)
            if j not in used_detections
        ]

    for obj in done + active:
        _drop_strays(obj, times)

    return done + active


def find_new(
    pictures: Sequence[Picture], known: Sequence[KnownObject], aspect: float
) -> list[FoundObject]:
    """Find objects that weren't known before.

    Args:
        pictures: What was found in each of them, in their order
        known: The objects that were on the camera around that time
        aspect: Width of the pictures divided by their height

    Returns:
        Objects which went another way than the known ones
    """
    objects = follow(pictures, aspect)

    if not objects or not known:
        return objects

    owners = np.repeat(np.arange(len(objects)), [len(o.sightings) for o in objects])
    sightings = [s for obj in objects for s in obj.sightings]
    times = np.array([s.time for s in sightings])
    boxes = np.array([s.box for s in sightings])
    labels = [objects[owner].label for owner in owners]
    distances = _distances_to(known, labels, times, boxes)
    is_moving = np.array([way(obj, aspect) >= MIN_WAY for obj in objects])[owners]
    delay = _find_delay(distances[:, is_moving])

    if delay is None:
        # it could be any of those which were there a bit earlier or later
        is_known = (distances <= 1).any(axis=(0, 2))
        shares = np.bincount(owners, is_known) / np.bincount(owners)
        return [
            obj
            for obj, share in zip(objects, shares, strict=True)
            if share <= KNOWN_SHARE
        ]

    nearest = distances[:, :, np.abs(DELAYS - delay) <= DELAY_PRECISION].min(axis=2)
    is_known = _pair_up(nearest, times, boxes)
    # among many others, it's easier to follow somebody without them
    left = [
        Picture(
            float(time),
            [
                Detection(labels[i], sightings[i].score, sightings[i].box)
                for i in np.flatnonzero((times == time) & ~is_known)
            ],
        )
        for time in np.unique(times)
    ]
    return follow(left, aspect)


def _distances_to(
    known: Sequence[KnownObject],
    labels: Sequence[str],
    times: np.ndarray,
    boxes: np.ndarray,
) -> np.ndarray:
    """Compare where objects were with where the known ones were.

    Returns:
        For each known object, each sighting and each of the DELAYS how far they were
        apart, as a share of what's possible for the same object
    """
    moments = times[:, None] + DELAYS
    x, y = (boxes[:, 0] + boxes[:, 2]) / 2, boxes[:, 3]
    max_x = KNOWN_DISTANCE[0] * (boxes[:, 2] - boxes[:, 0]) + PATH_PRECISION
    max_y = KNOWN_DISTANCE[1] * (boxes[:, 3] - boxes[:, 1]) + PATH_PRECISION
    distances = np.full((len(known), *moments.shape), np.inf)

    for i, other in enumerate(known):
        may_be_same = np.array([are_similar(label, other.label) for label in labels])

        if not other.path or not may_be_same.any():
            continue

        path = np.array(other.path)
        there = np.maximum(
            np.abs(np.interp(moments, path[:, 0], path[:, 1]) - x[:, None])
            / max_x[:, None],
            np.abs(np.interp(moments, path[:, 0], path[:, 2]) - y[:, None])
            / max_y[:, None],
        )
        is_present = (moments >= other.start - DELAY_PRECISION) & (
            moments <= other.end + DELAY_PRECISION
        )
        distances[i] = np.where(is_present & may_be_same[:, None], there, np.inf)

    return distances


def _find_delay(distances: np.ndarray) -> float | None:
    """Find the delay with which objects are where the known ones are."""
    if distances.shape[1] < MIN_COMPARED:
        return None

    closeness = np.maximum(0, 1 - distances).max(axis=0).mean(axis=0)
    best = closeness.argmax()

    if closeness[best] < max(MIN_CLOSENESS, MIN_CONTRAST * closeness.mean()):
        return None

    return float(DELAYS[best])


def _pair_up(distances: np.ndarray, times: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """Find out which sightings show the known objects, where each is only one of them.

    Args:
        distances: For each known object and each sighting
        times: When the sightings were
        boxes: Where they were

    Returns:
        Whether each of the sightings shows something that's known
    """
    is_known = np.zeros(len(times), dtype=bool)

    for time in np.unique(times):
        here = np.flatnonzero(times == time)
        near = distances[:, here]
        used: set[int] = set()
        paired: list[int] = []

        for flat in near.argsort(axis=None):
            i, j = divmod(int(flat), len(here))

            if near[i, j] > 1:
                break

            if i not in used and here[j] not in paired:
                used.add(i)
                paired.append(int(here[j]))

        is_known[paired] = True

        for sighting in here:
            is_known[sighting] |= any(
                _overlap(boxes[sighting], boxes[other]) >= KNOWN_OVERLAP
                for other in paired
            )

    return is_known


def find_same(
    objects: Sequence[FoundObject], known: Sequence[KnownObject], aspect: float
) -> list[KnownObject | None]:
    """Find the known objects that were there for longer than anybody has noticed.

    Args:
        objects: Objects that aren't where a known one is at the same time
        known: The objects that were on the camera around that time
        aspect: Width of the pictures divided by their height

    Returns:
        For each object the known one that starts where it went, or ends where it came
        from, or None
    """
    fits = []

    for i, obj in enumerate(objects):
        for j, other in enumerate(known):
            if not other.path or not are_similar(obj.label, other.label):
                continue

            for is_start, sighting, (_, x, y), gap in (
                (True, obj.sightings[-1], other.path[0], other.start - obj.end),
                (
                    False,
                    obj.sightings[0],
                    other.path[-1],
                    obj.start - other.path[-1][0],
                ),
            ):
                left, _, right, bottom = sighting.box
                distance = math.hypot(((left + right) / 2 - x) * aspect, bottom - y)
                limit = _side(sighting.box, aspect) * (
                    MAX_JUMP + MAX_SPEED * max(0, gap)
                )

                if -DELAY_PRECISION <= gap <= MAX_GAP and distance <= limit:
                    fits.append((distance / limit, i, j, is_start))

    same: list[KnownObject | None] = [None] * len(objects)
    used: set[tuple[int, bool]] = set()

    # nobody can go on as two others
    for _, i, j, is_start in sorted(fits):
        if same[i] is None and (j, is_start) not in used:
            same[i] = known[j]
            used.add((j, is_start))

    return same


def is_where(obj: FoundObject, other: KnownObject) -> bool:
    """Whether an object is where a known one was at exactly the same time.

    Args:
        obj: The object
        other: A known one that was found in the same recordings, so there's no delay

    Returns:
        True if it's the same object, even if it was there for longer
    """
    together = [
        sighting
        for sighting in obj.sightings
        if other.start <= sighting.time <= other.end
    ]

    if not together:
        return False

    distances = _distances_to(
        [other],
        [obj.label] * len(together),
        np.array([sighting.time for sighting in together]),
        np.array([sighting.box for sighting in together]),
    )
    now = len(DELAYS) // 2
    return bool((distances[0, :, now] <= 1).mean() > 0.5)


def compare(
    pictures: Sequence[Picture], known: Sequence[KnownObject]
) -> tuple[int, int]:
    """Find out how much of what's known was found again.

    Args:
        pictures: What was found in each of them, in their order
        known: The objects that were on the camera around that time

    Returns:
        How many known objects should have been found, and how many were
    """
    expected = [
        other
        for other in known
        if other.path
        and sum(other.start <= picture.time <= other.end for picture in pictures)
        >= MIN_SIGHTINGS
    ]
    found = [(d, time) for time, detections in pictures for d in detections]

    if not expected or not found:
        return len(expected), 0

    distances = _distances_to(
        expected,
        [detection.label for detection, _ in found],
        np.array([time for _, time in found]),
        np.array([detection.box for detection, _ in found]),
    )
    return len(expected), int((distances <= 1).any(axis=(1, 2)).sum())


def is_convincing(
    obj: FoundObject, threshold: float, has_others: bool, aspect: float
) -> bool:
    """Whether an object was found clearly enough to save it.

    Args:
        obj: The object
        threshold: How sure it has to be overall
        has_others: Whether similar objects were on the camera at the same time
        aspect: Width of the pictures divided by their height

    Returns:
        False if it may be a mistake, or something that's always there
    """
    if len(obj.sightings) == 1:
        # it was gone in the next picture, so it did move
        return not has_others and obj.score >= max(threshold, SINGLE_SCORE)

    return (
        len(obj.sightings) >= MIN_SIGHTINGS + has_others
        and certainty(obj, aspect) >= threshold
        and way(obj, aspect) >= MIN_MOVED
    )


def certainty(obj: FoundObject, aspect: float) -> float:
    """How sure it is that an object is what it seems to be, given all its pictures.

    Args:
        obj: The object
        aspect: Width of the pictures divided by their height

    Returns:
        A score like the thresholds in the settings
    """
    is_followed = (
        len(obj.sightings) >= FOLLOWED_SIGHTINGS and way(obj, aspect) >= FOLLOWED_WAY
    )
    return obj.score + FOLLOWED_BONUS * is_followed


def way(obj: FoundObject, aspect: float) -> float:
    """How far an object got from where it was first, in times of its longer side."""
    first = obj.sightings[0].box
    return max(
        _distance(first, sighting.box, aspect) / _side(sighting.box, aspect)
        for sighting in obj.sightings
    )


def _drop_strays(obj: FoundObject, times: Sequence[float]) -> None:
    """Remove unsure sightings from the start and end, if there's a gap in between."""
    for end, neighbor in ((0, 1), (-1, -2)):
        if len(obj.sightings) < MIN_SIGHTINGS + 1:
            return

        last, before = obj.sightings[end], obj.sightings[neighbor]
        start, stop = sorted((last.time, before.time))

        if last.score < obj.score and any(start < time < stop for time in times):
            obj.sightings.remove(last)


def _how_far(
    obj: FoundObject, detection: Detection, time: float, aspect: float
) -> float:
    """Rate how well a detection continues an object's way.

    Returns:
        0 if it's exactly as expected, and more than 1 if it can't be the same object
    """
    last = obj.sightings[-1]
    gap = time - last.time
    side = _side(last.box, aspect)
    growth = abs(math.log(max(1e-6, _side(detection.box, aspect)) / max(1e-6, side)))

    if not are_similar(obj.label, detection.label) or growth > math.log(MAX_GROWTH):
        return math.inf

    limit = side * (MAX_JUMP + MAX_SPEED * gap)
    distance = _distance(last.box, detection.box, aspect)

    if len(obj.sightings) > 1:
        # it probably goes on like before, but may also have stopped
        before = obj.sightings[-2]
        ahead = gap / (last.time - before.time)
        expected = tuple(
            now + (now - old) * ahead
            for old, now in zip(before.box, last.box, strict=True)
        )
        distance = min(distance, _distance(expected, detection.box, aspect))

    return distance / limit + growth / 4


def _distance(box: Sequence[float], other: Sequence[float], aspect: float) -> float:
    """The distance between where two boxes meet the ground, in heights of the picture."""
    return math.hypot(
        (box[0] + box[2] - other[0] - other[2]) / 2 * aspect, box[3] - other[3]
    )


def _side(box: Sequence[float], aspect: float) -> float:
    """The longer side of a box, in heights of the picture."""
    return max((box[2] - box[0]) * aspect, box[3] - box[1])


def _area(box: Sequence[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _is_cut_off(box: Area, area: Area) -> bool:
    """Whether a closer look may only show a part of an object."""
    x, y = (area[2] - area[0]) * CUT_OFF, (area[3] - area[1]) * CUT_OFF
    return (
        (area[0] > 0 and box[0] < area[0] + x)
        or (area[1] > 0 and box[1] < area[1] + y)
        or (area[2] < 1 and box[2] > area[2] - x)
        or (area[3] < 1 and box[3] > area[3] - y)
    )


def _shared_area(box: Sequence[float], other: Sequence[float]) -> float:
    return max(0.0, min(box[2], other[2]) - max(box[0], other[0])) * max(
        0.0, min(box[3], other[3]) - max(box[1], other[1])
    )


def _overlap(box: Sequence[float], other: Sequence[float]) -> float:
    """How much of the smaller box is inside of the other one."""
    return _shared_area(box, other) / max(1e-9, min(_area(box), _area(other)))


def _is_same_box(box: Area, other: Area) -> bool:
    shared = _shared_area(box, other)
    smaller, larger = sorted((_area(box), _area(other)))
    return shared >= SAME_BOX_IOU * (smaller + larger - shared) or (
        shared >= SAME_BOX_INSIDE * smaller and smaller >= SAME_BOX_SHARE * larger
    )
