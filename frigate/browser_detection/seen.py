"""What the devices that show the UI see on a camera.

They look at the live view, which often shows more than the pictures for detection,
and with a better model if they have a GPU. This finds out what the server has missed
and makes sure that it gets tracked and saved like everything else.
"""

import math
from collections import deque
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from frigate.browser_detection.delay import DELAYS, KnownObjects, LiveDelay
from frigate.browser_detection.looks import SeenObject, SeenReport
from frigate.config import CameraConfig
from frigate.util.image import calculate_region, intersection_over_union
from frigate.util.matching import Box, distance, pair_up
from frigate.util.object import is_object_filtered

# devices report twice a second while they see something
FRESH_TIME = 1.5
MEMORY = 300.0
MAX_OBJECTS = 40

# how much of an object's way counts, and what it takes to judge by it
PATH_TIME = 3.0
MIN_PATH_TIME = 1.0
# how many seconds to continue a way at the same speed at most
MAX_AHEAD = 3.0
# sizes of the object per second. Slower ones tell nothing about the delay
MIN_SPEED = 0.4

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

# how far a detection may be from where a device should see the same object, in sizes
# of the object
SAME_OBJECT_DISTANCE = 1.0
# The same if the device is to be believed about what it is. Things of another size count
# as further away, up to one that has 1.6 times the height
MAX_UNLIKENESS = 0.5
# the server knows an object if it was near for this share of the way
KNOWN_SHARE = 0.5
# reports come at this pace, so that nothing changes in between
JUDGE_INTERVAL = 0.5


def _unlikeness(box: Box, expected: Box) -> float:
    """How much the place and the height of an object differ from another one's."""
    height, expected_height = max(1, box[3] - box[1]), max(1, expected[3] - expected[1])
    return distance(box, expected) + abs(math.log(height / expected_height))


@dataclass
class _Object:
    """An object as a device sees it."""

    device: int
    label: str
    score: float
    has_moved: bool
    is_proven: bool
    first_seen_at: float
    # when the server should look for it next
    look_at: float
    delay: float = MIN_DELAY
    tries: int = 0
    # whether the server knows it, and when that was found out
    is_known: bool = False
    judged_at: float | None = None
    # where it was at which time
    path: deque[tuple[float, Box]] = field(default_factory=deque)

    @property
    def seen_at(self) -> float:
        return self.path[-1][0]

    @property
    def box(self) -> Box:
        return self.path[-1][1]

    def speed(self) -> tuple[float, float]:
        """Pixels per second over the last second or so."""
        time, box = self.path[-1]
        before, old = next(
            (step for step in reversed(self.path) if time - step[0] >= MIN_PATH_TIME),
            self.path[0],
        )

        if time <= before:
            return 0.0, 0.0

        return (
            (box[0] + box[2] - old[0] - old[2]) / 2 / (time - before),
            (box[3] - old[3]) / (time - before),
        )

    def is_moving(self) -> bool:
        """Whether it changes its place right now."""
        left, top, right, bottom = self.box
        dx, dy = self.speed()
        return (
            max(abs(dx) / max(1, right - left), abs(dy) / max(1, bottom - top))
            >= MIN_SPEED
        )


class SeenObjects:
    """Compares what devices see on a camera with what the server finds."""

    def __init__(self, camera_config: CameraConfig, is_exact: bool = False) -> None:
        """Set up without knowing anything.

        Args:
            camera_config: The camera's config, whose object filters may change
            is_exact: Whether reports come with the time of the pictures that they are
                about, by the clock of the server. Otherwise that has to be found out
        """
        self.camera_config = camera_config
        self.is_exact = is_exact
        # by device and the number that it has given to the object
        self.objects: dict[tuple[int, int], _Object] = {}
        self.known = KnownObjects()
        self.delays: dict[int, LiveDelay] = {}
        # moving objects of devices that may be ahead, which get compared a bit later
        self.uncompared: deque[tuple[float, int, list[tuple[str, Box]]]] = deque()
        self.agreed_frames = 0
        # what should be in the frame that was asked for last
        self.present: list[tuple[_Object, Box]] = []
        self.present_at: float | None = None

    def note(self, reports: Iterable[SeenReport], now: float) -> None:
        """Take in what devices see.

        Args:
            reports: What they have reported
            now: The current time in seconds
        """
        self.present_at = None

        for device, objects, is_proven in reports:
            moving = []

            for seen in objects:
                box = self._box(seen)

                if box is None:
                    continue

                obj = self.objects.get((device, seen.number))

                if obj is None:
                    obj = self._start(device, seen, box, is_proven, now)

                obj.label = seen.label
                obj.score = seen.score
                obj.has_moved = seen.has_moved
                obj.is_proven = is_proven
                obj.path.append((now, box))

                while now - obj.path[0][0] > PATH_TIME:
                    obj.path.popleft()

                if obj.is_moving():
                    moving.append((obj.label, box))

            if moving and not self.is_exact:
                self.uncompared.append((now, device, moving))

        if len(self.objects) > MAX_OBJECTS or any(
            now - obj.seen_at > MEMORY for obj in self.objects.values()
        ):
            latest = sorted(self.objects.items(), key=lambda item: -item[1].seen_at)
            self.objects = {
                key: obj
                for key, obj in latest[:MAX_OBJECTS]
                if now - obj.seen_at <= MEMORY
            }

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
        due = [
            (obj, box)
            for obj, box in self._present(now)
            if obj.has_moved and obj.look_at <= now
        ]

        if not due:
            return []

        tracked = pair_up(
            [(obj.label, box) for obj, box in due],
            [(obj["label"], obj["box"]) for obj in tracked_objects],
        )
        chosen: list[tuple[str, Box]] = []

        for i, (obj, box) in enumerate(due):
            # without the delay, where it should be is only a guess
            if i in tracked or (
                self._delay_of(obj.device) is None and self._is_known(obj, now)
            ):
                continue

            obj.look_at = now + obj.delay
            obj.delay = min(MAX_DELAY, obj.delay * 2)
            obj.tries += 1

            if not self._is_same(obj.label, box, chosen):
                chosen.append((obj.label, box))

        return chosen

    def agreed_scores(
        self, found: Sequence[tuple[str, float, Box]], now: float
    ) -> list[float]:
        """How sure detections are, considering that devices may see the same.

        Whoever a device sees is only one of them. Otherwise, somebody who walks past a
        coat would make a person of it.

        Args:
            found: Label, score and box in the frame of what the server's detector has
                found in one picture
            now: The current time in seconds

        Returns:
            The higher score of both, for each of them
        """
        scores = [score for _, score, _ in found]
        present = self._present(now) if found else []
        fits = sorted(
            (unlikeness, i, j)
            for i, (obj, place) in enumerate(present)
            for j, (label, _, box) in enumerate(found)
            if obj.label == label
            and (unlikeness := _unlikeness(box, place)) <= MAX_UNLIKENESS
        )
        matched: set[int] = set()
        # every device may see the same object
        raised: set[tuple[int, int]] = set()

        for _, i, j in fits:
            obj = present[i][0]

            if i in matched or (obj.device, j) in raised:
                continue

            matched.add(i)
            raised.add((obj.device, j))
            scores[j] = max(scores[j], obj.score)

        return scores

    def missed(
        self,
        detections: Sequence[tuple[Any, ...]],
        now: float,
        added: Collection[tuple[str, Box]] = (),
    ) -> list[tuple[Any, ...]]:
        """Find what devices see for certain and the server can't find.

        Args:
            detections: Everything that the server knows to be in the frame
            now: The current time in seconds
            added: Labels and boxes of those that it knows only from devices

        Returns:
            Further detections of the same form
        """
        found = [(detection[0], detection[2]) for detection in detections]
        self.known.add([item for item in found if item not in added], now)
        self._compare(now)
        present = self._present(now)

        if not present:
            return []

        pairs = pair_up([(obj.label, box) for obj, box in present], found)

        if any(
            intersection_over_union(present[i][1], found[j][1]) >= SAME_PLACE_IOU
            for i, j in pairs.items()
        ):
            self.agreed_frames += 1

        if self.agreed_frames < MIN_AGREED_FRAMES:
            return []

        missed: list[tuple[_Object, Box]] = []

        for i, (obj, box) in enumerate(present):
            if (
                obj.is_proven
                and obj.has_moved
                and obj.tries >= MIN_TRIES
                and now - obj.first_seen_at >= MIN_SEEN_TIME
                and i not in pairs
                # the server may have another opinion on what it is
                and not any(
                    intersection_over_union(box, other) >= SAME_PLACE_IOU
                    for _, other in found
                )
                # another device may have told the same
                and not self._is_same(
                    obj.label, box, [(other.label, place) for other, place in missed]
                )
                and not self._is_known(obj, now)
            ):
                missed.append((obj, box))

        return [self._as_detection(obj, box) for obj, box in missed]

    def _start(
        self, device: int, seen: SeenObject, box: Box, is_proven: bool, now: float
    ) -> _Object:
        """Begin to follow an object."""
        obj = _Object(
            device,
            seen.label,
            seen.score,
            seen.has_moved,
            is_proven,
            first_seen_at=now,
            look_at=now + MIN_PATH_TIME,
        )

        # the server may have looked there in vain before
        for other in self.objects.values():
            if (
                now - other.seen_at > FRESH_TIME
                and other.label == seen.label
                and distance(box, other.box) <= SAME_OBJECT_DISTANCE
                and other.tries > obj.tries
            ):
                obj.tries = other.tries
                obj.delay = other.delay
                obj.look_at = max(obj.look_at, other.look_at)

        self.objects[device, seen.number] = obj
        return obj

    def _compare(self, now: float) -> None:
        """Learn about the delay of devices from their latest reports."""
        # a device that's ahead has seen what the server gets to see only now
        while self.uncompared and now - self.uncompared[0][0] >= -DELAYS[0]:
            time, device, moving = self.uncompared.popleft()
            delay = self.delays.setdefault(device, LiveDelay())
            delay.compare(
                *self.known.closeness([(time, label, box) for label, box in moving])
            )

    def _present(self, now: float) -> list[tuple[_Object, Box]]:
        """Everything that should be in the current frame, and where."""
        if self.present_at == now:
            return self.present

        height, width = self.camera_config.frame_shape
        self.present = []
        self.present_at = now

        for obj in self.objects.values():
            if now - obj.seen_at > FRESH_TIME:
                continue

            ahead = now - obj.seen_at + (self._delay_of(obj.device) or 0.0)
            ahead = max(-MAX_AHEAD, min(MAX_AHEAD, ahead))
            left, top, right, bottom = obj.box
            dx, dy = (round(speed * ahead) for speed in obj.speed())
            box = (
                max(0, left + dx),
                max(0, top + dy),
                min(width - 1, right + dx),
                min(height - 1, bottom + dy),
            )

            # it may have left the frame since then
            if (box[2] - box[0]) * 2 >= right - left and (
                box[3] - box[1]
            ) * 2 >= bottom - top:
                self.present.append((obj, box))

        return self.present

    def _delay_of(self, device: int) -> float | None:
        """How far a device is behind, or None if that isn't clear yet."""
        if self.is_exact:
            return 0.0

        delay = self.delays.get(device)
        return None if delay is None else delay.seconds

    def _is_known(self, obj: _Object, now: float) -> bool:
        """Whether something that the server has found went the same way.

        That doesn't rely on the delay, which can change at any time.
        """
        if obj.judged_at is not None and now - obj.judged_at < JUDGE_INTERVAL:
            return obj.is_known

        closeness, is_known = self.known.closeness(
            [(time, obj.label, box) for time, box in obj.path]
        )
        compared = is_known.sum(axis=0)
        near = (closeness > 0).sum(axis=0)
        is_comparable = compared >= max(1, KNOWN_SHARE * len(obj.path))
        obj.is_known = bool((near >= KNOWN_SHARE * compared)[is_comparable].any())
        obj.judged_at = now
        return obj.is_known

    @staticmethod
    def _is_same(label: str, box: Box, others: Iterable[tuple[str, Box]]) -> bool:
        return any(
            label == other and distance(box, place) <= SAME_OBJECT_DISTANCE
            for other, place in others
        )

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

    def _as_detection(self, obj: _Object, box: Box) -> tuple[Any, ...]:
        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        # snapshots show this part of the frame
        region = calculate_region(self.camera_config.frame_shape, x1, y1, x2, y2, 320)
        return (obj.label, obj.score, box, w * h, w / max(1, h), region)
