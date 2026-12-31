"""Lets a camera rest while a viewing device follows what moves there.

A device that shows the live view decodes all of it anyway, and looks for objects in many
of the pictures. If it tells what it follows, the server doesn't have to do the same once
more. It can keep to the complete pictures of the stream then, as it does while nothing
happens, see frigate.camera.resting. In these it looks for itself as always. The device
adds what was in between: who is who, where they went, and since when they are there.

So nothing is made up by a device. And as soon as it has nothing more to say, the server
goes through everything since the last complete picture, so that nothing is missing.

That takes a device that sees what the server sees. It has shown that while the camera
was awake, when both have looked at the same moments.
"""

from bisect import bisect_left
from collections import deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from math import floor, hypot
from typing import Any, NamedTuple

import numpy as np

from frigate.browser_detection.clock import MAX_AHEAD, PictureClock, TinyCopies, shrink
from frigate.browser_detection.looks import SeenObject, SeenReport, TrackedLooks
from frigate.browser_detection.seen import SeenObjects
from frigate.camera.resting import FOLLOWED_BEFORE
from frigate.config import CameraConfig
from frigate.track import Claim, Sight
from frigate.util.image import calculate_region
from frigate.util.matching import Box
from frigate.util.object import is_certain, is_object_filtered

# seconds without a word from a device until the server goes on alone, and how far behind
# its word may be
MAX_SILENCE = 2.0
MAX_LAG = 2.5
# how many looks a device needs at least, in so many seconds of its video, and how far
# apart two of them can be so that it's known what was in between
MIN_LOOKS = 4
STEADY_TIME = 2.0
MAX_GAP = 1.0
# a look also tells about a moment that is only this far from it
NEAR = 0.1
# seconds around a moment in which a device may lose sight of something
BLINK = 0.5
# seconds of looks to remember
MEMORY = 12.0

# How often a camera may wake up in so many seconds for somebody who the server doesn't know:
# so that it knows of them sooner than from the next complete picture, and so that it knows
# of them at all if they are gone by then
MAX_CALLS = 4
MAX_RETURNS = 6
CALL_TIME = 60.0

# A device may lose somebody and find them again under another number. That's likely if they
# appear within so many seconds, almost where they were and about as tall. So not further
# away than this many times their height, plus as many times more per second
MAX_AWAY = 1.5
SAME_STEP = 0.05
SAME_PACE = 0.1
SAME_HEIGHT = 1.3
# It's possible up to this distance. That isn't enough to take them for the same, but for
# the camera not to wake up, as it may know them already
MAX_STEP = 0.3
MAX_PACE = 0.3

# overlap at which a device and the server mean the same object in the same moment, how
# much is added if they already did, and taken away if they disagree on what it is
SAME_OBJECT_IOU = 0.3
KNOWN_BONUS = 0.2
OTHER_LABEL = 0.2
# below this overlap with where it was, an object is on the move
STILL_IOU = 0.8
# overlap at which something of another kind is in the way of an object
SAME_PLACE_IOU = 0.6

# Seconds between two tiny copies of the server's pictures, and between two comparisons,
# at least. With 5 pictures per second, these are every one and every second one
COPY_INTERVAL = 0.15
COMPARE_INTERVAL = 0.35
# How many of the server's latest objects a device is judged by. It's trusted if it had
# this share of them, until it has less than the other one
MIN_COMPARED = 10
MAX_COMPARED = 60
TRUSTED_SHARE = 0.75
DOUBTED_SHARE = 0.5
# another device of the same kind doesn't have to show it again, but starts with this many
# of the objects that the last one was judged by. And of how many kinds that's remembered
MAX_INHERITED = 20
MAX_KINDS = 20

# how long a device has to follow somebody new so that one look of the server is enough,
# or that all pictures are worth it if there is no sign of them in the complete ones
MIN_FOLLOWED = 0.5
MIN_FOLLOWED_LOOKS = 3
# an object that stays where it is goes on for so many seconds if the server doesn't find
# it any more, but the device does
MAX_UNFOUND = 20.0

# seconds to do without devices after they didn't say anything in time, which double if
# that happens again soon
MIN_PAUSE = 10.0
MAX_PAUSE = 300.0
RELAPSE_AFTER = 120.0

Place = tuple[float, float, float, float]


class _Look(NamedTuple):
    """What a device has followed in one picture."""

    # when the picture is shown in its video
    time: float
    # by their numbers, with the boxes in pixels of the server's pictures
    objects: dict[int, SeenObject]


class _Known(NamedTuple):
    """Something that the server has found in one picture."""

    # its ID, None if it takes more pictures to be sure of it
    id: str | None
    label: str
    box: Box
    # whether a device is judged by it, and whether the server has to go on by itself as
    # long as no device follows it
    counts: bool
    matters: bool


def _overlaps(boxes: Sequence[Place], others: Sequence[Place]) -> np.ndarray:
    """Intersection over union of each box with each of the others."""
    a = np.array(boxes, np.float64).reshape(-1, 1, 4)
    b = np.array(others, np.float64).reshape(1, -1, 4)
    size = np.minimum(a[..., 2:], b[..., 2:]) - np.maximum(a[..., :2], b[..., :2])
    shared = np.clip(size, 0, None).prod(axis=2)
    areas = [(c[..., 2:] - c[..., :2]).prod(axis=2) for c in (a, b)]
    overlaps: np.ndarray = shared / np.maximum(areas[0] + areas[1] - shared, 1e-6)
    return overlaps


def _distance(box: Place, other: Place) -> float:
    """How far something has gone, in relation to its size."""
    (a, b, c, d), (e, f, g, h) = box, other
    size = max(1.0, c - a, d - b, g - e, h - f)
    return hypot(e + g - a - c, f + h - b - d) / 2 / size


def _overlap(box: Place, other: Place) -> float:
    return float(_overlaps([box], [other])[0, 0])


def _has_moved(before: Place, now: Place) -> bool:
    return _overlap(before, now) < SAME_OBJECT_IOU


class _Viewer:
    """What one device tells about the camera."""

    def __init__(
        self, frame_shape: tuple[int, int], make: str, had: Iterable[bool]
    ) -> None:
        """Set up for a device that has just begun to tell.

        Args:
            frame_shape: Height and width of the server's pictures
            make: What kind of device it is
            had: Whether an earlier one had what the server has found, if it was trusted
        """
        self.height, self.width = frame_shape
        self.make = make
        self.stream: int | None = None
        self.clock = PictureClock()
        self.looks: list[_Look] = []
        # The device's numbers for objects aren't used here, as it may lose somebody and
        # find them again under another one. These are the ones here for those of the
        # device, with the last time that it used them, and where each was last seen
        self.count = 0
        self.numbers: dict[int, tuple[int, float]] = {}
        self.last: dict[int, Sight] = {}
        # when something last moved there, and where everything was before
        self.moved_at: float | None = None
        self.moves: dict[int, Place] = {}
        # when it was last heard of, by the clock of the server
        self.heard_at = float("-inf")

        # the numbers of the server's objects, and those that the server has tried to find
        # in all the pictures
        self.links: dict[str, int] = {}
        self.tried: set[int] = set()
        # whether it had what the server has found, for the latest ones
        self.had = deque(had, MAX_COMPARED)
        self.is_trusted = bool(self.had)
        self.compared_until = float("-inf")
        # time of the last picture in which the server was alone with something
        self.alone_at = float("-inf")

    def hear(self, told: TrackedLooks, copies: TinyCopies) -> None:
        """Take in what it tells.

        Args:
            told: What it has followed since the last time
            copies: Tiny copies of the server's pictures
        """
        if told.is_over:
            # the video may go on later, with the same clock
            self._forget()
            self.heard_at = float("-inf")
            return

        if told.stream != self.stream:
            self.stream = told.stream
            self.clock = PictureClock()
            self._forget()

        if told.tiny_copy is not None:
            self.clock.note(*told.tiny_copy, told.at)

        self.clock.compare(copies, told.at)
        self.heard_at = told.at

        for time, seen in told.looks:
            if self.looks and time <= self.looks[-1].time:
                if self.looks[-1].time - time <= MAX_GAP:
                    continue

                # somebody went back in the video
                self._forget()

            objects = self._recognize(time, [self._in_pixels(obj) for obj in seen])
            self.looks.append(_Look(time, objects))
            self._watch(time, objects)

        while self.looks and self.looks[-1].time - self.looks[0].time > MEMORY:
            del self.looks[0]

        self.tried &= {number for look in self.looks for number in look.objects}

    def _forget(self) -> None:
        """Forget what it has followed, as it goes on with another part of its video."""
        self.looks.clear()
        self.numbers.clear()
        self.last.clear()
        self.moves.clear()
        self.tried.clear()
        self.moved_at = None

    def _watch(self, time: float, objects: dict[int, SeenObject]) -> None:
        """Find out whether something moves right now."""
        self.moves = {
            number: self.moves.get(number, obj.box) for number, obj in objects.items()
        }

        for number, obj in objects.items():
            if obj.is_sure and _overlap(self.moves[number], obj.box) < STILL_IOU:
                self.moved_at = time
                self.moves[number] = obj.box

    def _recognize(self, time: float, seen: list[SeenObject]) -> dict[int, SeenObject]:
        """Find out who was there before, also if the device has lost them in between."""
        self.numbers = {
            its: known
            for its, known in self.numbers.items()
            if time - known[1] <= MEMORY
        }
        numbers: dict[int, int] = {}

        # those that were there just now first, as somebody else may have been taken for
        # one that the device finds again later
        for its, (number, _) in sorted(
            (
                (obj.number, self.numbers[obj.number])
                for obj in seen
                if obj.number in self.numbers
            ),
            key=lambda known: known[1][1],
            reverse=True,
        ):
            if number not in numbers.values():
                numbers[its] = number

        lost = {
            number: sight
            for number, sight in self.last.items()
            if number not in numbers.values() and time - sight.time <= MAX_AWAY
        }
        boxes = {obj.number: obj.box for obj in seen if obj.number not in numbers}
        distances = sorted(
            (_distance(sight.box, box), its, number)
            for its, box in boxes.items()
            for number, sight in lost.items()
        )
        # who they may have been
        others: dict[int, int] = {}

        for distance, its, number in distances:
            away = time - lost[number].time
            heights = [box[3] - box[1] for box in (lost[number].box, boxes[its])]

            if (
                its in others
                or number in others.values()
                or distance > MAX_STEP + MAX_PACE * away
            ):
                continue

            others[its] = number

            if distance <= SAME_STEP + SAME_PACE * away and max(
                heights
            ) <= SAME_HEIGHT * min(heights):
                numbers[its] = number

        known = self.tried.union(self.links.values())

        for its in boxes.keys() - numbers.keys():
            self.count += 1
            numbers[its] = self.count

            if others.get(its) in known:
                self.tried.add(self.count)

        self.numbers |= {its: (number, time) for its, number in numbers.items()}
        objects = {
            numbers[obj.number]: obj._replace(number=numbers[obj.number])
            for obj in seen
        }
        self.last = lost | {
            number: Sight(time, obj.box) for number, obj in objects.items()
        }
        return objects

    def _in_pixels(self, obj: SeenObject) -> SeenObject:
        left, top, right, bottom = obj.box
        return obj._replace(
            box=(
                left * self.width,
                top * self.height,
                right * self.width,
                bottom * self.height,
            )
        )

    @property
    def until(self) -> float | None:
        """Up to which time it has told everything, None if nobody knows."""
        if self.clock.offset is None or not self.looks:
            return None

        return self.looks[-1].time + self.clock.offset

    def has_told(self, since: float, until: float) -> bool:
        """Whether it has told everything between two times."""
        offset = self.clock.offset

        if offset is None:
            return False

        times = [
            look.time + offset
            for look in self.looks
            if since - MAX_GAP <= look.time + offset <= until + MAX_GAP
        ]
        return (
            bool(times)
            and times[0] <= since + NEAR
            and times[-1] >= until - NEAR
            and all(b - a <= MAX_GAP for a, b in zip(times, times[1:]))
        )

    @property
    def share(self) -> float:
        """How much of what the server has found it had, too."""
        return sum(self.had) / max(1, len(self.had))

    def is_ready(self, now: float) -> bool:
        """Whether its word is worth something right now."""
        until = self.until

        if until is None or not self.is_trusted or now - self.heard_at > MAX_SILENCE:
            return False

        latest = self.looks[-1].time
        return (
            -MAX_AHEAD <= self.heard_at - until <= MAX_LAG
            and sum(latest - look.time < STEADY_TIME for look in self.looks)
            >= MIN_LOOKS
        )

    def at(self, time: float) -> dict[int, SeenObject] | None:
        """What it has followed at a time of the server, None if it can't tell."""
        if self.clock.offset is None or not self.looks:
            return None

        shown = time - self.clock.offset
        index = bisect_left(self.looks, shown, key=lambda look: look.time)

        if index == 0:
            first = self.looks[0]
            return first.objects if first.time - shown <= NEAR else None

        if index == len(self.looks):
            last = self.looks[-1]
            return last.objects if shown - last.time <= NEAR else None

        before, after = self.looks[index - 1 : index + 1]

        if after.time - before.time > MAX_GAP:
            return None

        share = (shown - before.time) / (after.time - before.time)
        near, far = (before, after) if share < 0.5 else (after, before)
        there = dict(near.objects)

        for number in near.objects.keys() & far.objects.keys():
            a, b = before.objects[number].box, after.objects[number].box
            left, top, right, bottom = (p + share * (q - p) for p, q in zip(a, b))
            there[number] = there[number]._replace(box=(left, top, right, bottom))

        return there

    def around(self, time: float) -> set[int]:
        """The numbers of everything that it follows about then."""
        offset = self.clock.offset or 0.0
        return {
            number
            for look in self.looks
            if abs(look.time + offset - time) <= BLINK
            for number in look.objects
        }

    def appearances(
        self, since: float, until: float
    ) -> tuple[dict[int, Sight], dict[int, Sight]]:
        """When and where everything was first and last seen between two times."""
        offset = self.clock.offset or 0.0
        moments = [(since, self.at(since) or {})] + [
            (look.time + offset, look.objects)
            for look in self.looks
            if since < look.time + offset < until
        ]
        first: dict[int, Sight] = {}
        last: dict[int, Sight] = {}

        for time, objects in moments:
            for number, obj in objects.items():
                last[number] = Sight(time, obj.box)
                first.setdefault(number, last[number])

        return first, last

    def follow(self, number: int, time: float) -> tuple[float, int]:
        """Since when it has followed an object up to a time, and in how many looks."""
        offset = self.clock.offset or 0.0
        since, count = time - offset, 0

        for look in reversed(self.looks):
            if look.time > time - offset + NEAR:
                continue

            if number in look.objects:
                since = min(since, look.time)
                count += 1
            elif since - look.time > MAX_GAP:
                break

        return since + offset, count

    def compare(self, time: float, known: Sequence[_Known], is_alone: bool) -> None:
        """Compare with what the server has found at a time, if it has told about that.

        Args:
            time: The time of the server's picture
            known: The objects in there
            is_alone: Whether that is one of few pictures that the server looks at
        """
        there = self.at(time)
        self.compared_until = max(self.compared_until, time)

        if there is None:
            return

        pairs = self.pair_up(known, there)
        taken = set(pairs.values())
        ids = {obj.id for obj in known}
        self.links = {
            obj_id: number
            for obj_id, number in self.links.items()
            # the device has it elsewhere at the same time, so it's somebody else
            if number not in taken and not (number in there and obj_id in ids)
        } | {obj.id: pairs[i] for i, obj in enumerate(known) if obj.id and i in pairs}
        self.had.extend(i in pairs for i, obj in enumerate(known) if obj.counts)

        if not is_alone:
            self.tried |= there.keys() - taken

        if any(
            obj.matters
            and i not in pairs
            # it may only have lost sight of it for a moment
            and self.links.get(obj.id or "") not in self.around(time)
            for i, obj in enumerate(known)
        ):
            self.alone_at = max(self.alone_at, time)

        if len(self.had) < MIN_COMPARED:
            return

        if not self.is_trusted:
            self.is_trusted = self.share >= TRUSTED_SHARE
        elif self.share < DOUBTED_SHARE:
            self.is_trusted = False
            # it has to show all of it again
            self.had.clear()

    def pair_up(
        self, known: Sequence[_Known], there: dict[int, SeenObject]
    ) -> dict[int, int]:
        """Find out which numbers the device has for the server's objects.

        Args:
            known: The objects of the server
            there: Those of the device, by their numbers

        Returns:
            The numbers, by the positions of the server's objects in their list
        """
        if not known or not there:
            return {}

        numbers = list(there)
        fits = _overlaps(
            [obj.box for obj in known], [obj.box for obj in there.values()]
        )
        is_other = fits < SAME_OBJECT_IOU

        for i, obj in enumerate(known):
            for j, number in enumerate(numbers):
                fits[i, j] += KNOWN_BONUS * (self.links.get(obj.id or "") == number)
                fits[i, j] -= OTHER_LABEL * (there[number].label != obj.label)

        fits[is_other] = -1
        pairs: dict[int, int] = {}

        while fits.max() > 0:
            i, j = divmod(int(fits.argmax()), len(numbers))
            pairs[i] = numbers[j]
            fits[i, :] = fits[:, j] = -1

        return pairs


class Cover:
    """Knows what devices follow on a camera, and whether that's enough to rest."""

    def __init__(self, camera_config: CameraConfig) -> None:
        """Set up without any device.

        Args:
            camera_config: The camera's config, which may change
        """
        self.camera_config = camera_config
        self.viewers: dict[int, _Viewer] = {}
        # by the kind of device, whether one that is trusted had what the server has found
        self.records: dict[str, list[bool]] = {}
        # the device whose word counts
        self.chosen: int | None = None
        # tiny copies of the server's pictures, to know the time of those of devices
        self.copies = TinyCopies()
        self.copied_at = float("-inf")

        # what the server has found, until the devices have told about that moment
        self.found: deque[tuple[float, list[_Known], bool]] = deque()
        # the time of the last picture that it went through, when it has last found each
        # of its objects itself, and where each was when it was last found at all
        self.last_time = float("-inf")
        self.found_at: dict[str, float] = {}
        self.anchors: dict[str, Sight] = {}
        # up to which time it's told where objects were in the pictures left out since then
        self.stepped_until = float("-inf")

        # when the camera was woken up for somebody who the server didn't know, who was
        # still there or already gone
        self.calls: deque[float] = deque()
        self.returns: deque[float] = deque()

        # for what the server can't find
        self.seen = SeenObjects(camera_config, is_exact=True)
        self.told_until = float("-inf")

        self.paused_until = float("-inf")
        self.pause = MIN_PAUSE

    # What there is to know

    def hear(self, told: Iterable[TrackedLooks]) -> None:
        """Take in what devices tell.

        Args:
            told: Everything since the last time
        """
        for looks in told:
            if looks.stream is None:
                self.viewers.pop(looks.device, None)
                continue

            viewer = self.viewers.get(looks.device)

            if viewer is None:
                viewer = _Viewer(
                    self.camera_config.frame_shape,
                    looks.make,
                    self.records.get(looks.make, ()),
                )
                self.viewers[looks.device] = viewer

            viewer.hear(looks, self.copies)

        self._compare()

    def see(self, time: float, frame: np.ndarray) -> None:
        """Remember what a picture of the server looks like.

        Args:
            time: The picture's time
            frame: The picture in I420
        """
        if self.viewers and not 0 <= time - self.copied_at < COPY_INTERVAL:
            self.copied_at = time
            self.copies.add(time, shrink(frame[: self.camera_config.frame_shape[0]]))

    def note(
        self,
        time: float,
        tracked_objects: Mapping[str, dict[str, Any]],
        found: Iterable[tuple[Any, ...]],
        others: Sequence[tuple[str | None, Box]],
        is_alone: bool,
    ) -> None:
        """Remember what the server knows after a picture, to compare it with devices.

        Args:
            time: The picture's time
            tracked_objects: Everything that it tracks now
            found: What it has found itself this time
            others: Whatever doesn't just stand around, with IDs or None if it isn't
                sure of it yet
            is_alone: Whether that is one of few pictures that the server looks at
        """
        own = {tuple(detection[2]): (detection[0], detection[1]) for detection in found}
        self.found_at = {
            obj_id: time
            if own.get(tuple(obj["box"]), ("",))[0] == obj["label"]
            else self.found_at.get(obj_id, time)
            for obj_id, obj in tracked_objects.items()
        }
        self.last_time = time

        if not self.viewers:
            self.found.clear()
            return

        if self.found and 0 <= time - self.found[-1][0] < COMPARE_INTERVAL:
            return

        known = self._known(time, tracked_objects, own, others)
        self.found.append((time, known, is_alone))

        while not 0 <= time - self.found[0][0] <= MEMORY:
            self.found.popleft()

        for viewer in self.viewers.values():
            viewer.links = {
                obj_id: number
                for obj_id, number in viewer.links.items()
                if obj_id in tracked_objects
            }

        self._compare()

    def _known(
        self,
        time: float,
        tracked_objects: Mapping[str, dict[str, Any]],
        own: dict[tuple[Any, ...], tuple[str, float]],
        others: Sequence[tuple[str | None, Box]],
    ) -> list[_Known]:
        """What the server knows to be in the picture that it just went through."""
        threshold = self.camera_config.detect.stationary.threshold or 0
        filters = self.camera_config.objects.filters
        going_on = {obj_id for obj_id, _ in others if obj_id is not None}
        known: list[_Known] = []

        for obj_id, obj in tracked_objects.items():
            if obj["frame_time"] != time or obj.get("is_waiting"):
                continue

            label, box = obj["label"], obj["box"]
            # what stands around may be a thing that the device knows better than that
            counts = (
                is_certain((label, obj["score"]), filters)
                and obj["motionless_count"] < threshold
                and own.get(tuple(box), ("",))[0] == label
            )
            matters = counts and obj_id in going_on
            known.append(_Known(obj_id, label, box, counts, matters))

        for unsure_id, box in others:
            found = own.get(tuple(box)) if unsure_id is None else None

            if found is not None and is_certain(found, filters):
                known.append(_Known(None, found[0], box, False, True))

        return known

    def _compare(self) -> None:
        for viewer in self.viewers.values():
            until = viewer.until

            for time, known, is_alone in self.found if until is not None else ():
                if viewer.compared_until < time <= (until or 0.0) + NEAR:
                    viewer.compare(time, known, is_alone)
                    self._remember(viewer)

    def _remember(self, viewer: _Viewer) -> None:
        """Remember how well this kind of device does, for the next one."""
        self.records.pop(viewer.make, None)

        if viewer.is_trusted:
            self.records[viewer.make] = list(viewer.had)[-MAX_INHERITED:]

        if len(self.records) > MAX_KINDS:
            del self.records[next(iter(self.records))]

    # Whether the camera may rest

    @property
    def _viewer(self) -> _Viewer | None:
        return None if self.chosen is None else self.viewers.get(self.chosen)

    def is_on(self, now: float) -> bool:
        """Whether a device tells enough to go without most of the pictures.

        Args:
            now: The current time
        """
        if now < self.paused_until:
            return False

        viewer = self._viewer

        # another device has other numbers for everything, so there's no change without need
        if viewer is None or not viewer.is_ready(now):
            ready = {
                device: other
                for device, other in self.viewers.items()
                if other.is_ready(now)
            }
            self.chosen = max(
                ready, key=lambda device: ready[device].share, default=None
            )

        return self.chosen is not None

    def reaches(self, time: float) -> bool:
        """Whether the device has told everything up to a time."""
        until = None if self._viewer is None else self._viewer.until
        return until is not None and until >= time - NEAR

    def has_told(self, time: float) -> bool:
        """Whether it has told everything between the last picture and this time."""
        viewer = self._viewer
        return viewer is not None and viewer.has_told(self.last_time, time)

    def fail(self, now: float) -> None:
        """Do without devices for a while, as they didn't say anything in time."""
        if now - self.paused_until > RELAPSE_AFTER:
            self.pause = MIN_PAUSE

        self.paused_until = now + self.pause
        self.pause = min(MAX_PAUSE, 2 * self.pause)
        self.chosen = None

    @property
    def alone_at(self) -> float:
        """Time of the last picture with somebody who only the server followed."""
        viewer = self._viewer
        return self.last_time if viewer is None else viewer.alone_at

    @property
    def followed_at(self) -> float:
        """Time of the last picture in which the device followed something that moved."""
        viewer = self._viewer
        moved_at = None if viewer is None else viewer.moved_at

        if viewer is None or moved_at is None or viewer.clock.offset is None:
            return 0.0

        return moved_at + viewer.clock.offset

    @property
    def is_following(self) -> bool:
        """Whether it has followed anything that moved since the last picture.

        If it hasn't told about that time yet, its last word counts.
        """
        until = None if self._viewer is None else self._viewer.until
        since = self.last_time if until is None else min(self.last_time, until)
        return self.followed_at >= since - FOLLOWED_BEFORE

    # In a picture of a camera that rests

    def catch_up(self, time: float) -> None:
        """Go through what the device has seen since the last picture.

        Args:
            time: The time of the current picture
        """
        viewer = self._viewer

        if viewer is None or viewer.clock.offset is None or self.chosen is None:
            return

        for look in viewer.looks:
            moment = look.time + viewer.clock.offset

            if self.told_until < moment <= time + NEAR:
                sure = [
                    self._in_shares(obj) for obj in look.objects.values() if obj.is_sure
                ]
                self.seen.note([SeenReport(self.chosen, sure, True)], moment)

        self.told_until = time + NEAR

    def _in_shares(self, obj: SeenObject) -> SeenObject:
        height, width = self.camera_config.frame_shape
        left, top, right, bottom = obj.box
        return obj._replace(
            box=(left / width, top / height, right / width, bottom / height)
        )

    def _strangers(self, until: float) -> dict[int, list[float]]:
        """Find out who the device follows for certain, but the server doesn't know.

        Args:
            until: Up to which time

        Returns:
            When the device has seen them since the last picture, by its numbers for them
        """
        viewer = self._viewer
        offset = None if viewer is None else viewer.clock.offset

        if viewer is None or offset is None:
            return {}

        known = viewer.tried.union(viewer.links.values())
        times: dict[int, list[float]] = {}

        for look in viewer.looks:
            if self.last_time < look.time + offset < until:
                for number, obj in look.objects.items():
                    if (
                        number not in known
                        and obj.is_sure
                        and obj.has_moved
                        and self._counts(obj)
                    ):
                        times.setdefault(number, []).append(look.time + offset)

        return times

    def _wake_for(
        self, strangers: Iterable[int], times: deque[float], limit: int, now: float
    ) -> bool:
        """Wake up the camera for somebody, unless that has happened too often."""
        while times and not 0 <= now - times[0] <= CALL_TIME:
            times.popleft()

        numbers = set(strangers)

        if not numbers or len(times) >= limit or self._viewer is None:
            return False

        times.append(now)
        self._viewer.tried |= numbers
        return True

    def is_anyone_missing(self, time: float) -> bool:
        """Whether somebody was there after the last picture, but is gone in this one.

        Args:
            time: The time of the current picture
        """
        there = (self._viewer.at(time) if self._viewer is not None else None) or {}
        missing = [
            number
            for number, times in self._strangers(time).items()
            if number not in there
            and len(times) >= MIN_FOLLOWED_LOOKS
            and times[-1] - times[0] >= MIN_FOLLOWED
        ]
        return self._wake_for(missing, self.returns, MAX_RETURNS, time)

    def call(self, now: float) -> float | None:
        """Decide whether the camera should wake up for somebody who has just come.

        Args:
            now: The current time

        Returns:
            Since when they are there, None if it shouldn't
        """
        strangers = self._strangers(now)

        if not self._wake_for(strangers, self.calls, MAX_CALLS, now):
            return None

        return min(times[0] for times in strangers.values())

    def _counts(self, obj: SeenObject) -> bool:
        """Whether the camera is to track such an object, by its settings."""
        box = tuple(round(side) for side in obj.box)
        w, h = box[2] - box[0], box[3] - box[1]
        objects = self.camera_config.objects
        return (
            w > 0
            and h > 0
            and not is_object_filtered(
                (obj.label, obj.score, box, w * h, w / h),
                objects.track,
                objects.filters,
            )
        )

    def places(
        self, time: float, tracked_objects: Mapping[str, dict[str, Any]]
    ) -> dict[str, Sight]:
        """Tell where objects have got to that have moved since the last picture.

        Args:
            time: The time of the current picture, up to which the device has told
            tracked_objects: What the server tracks, as it was in the last picture

        Returns:
            Where the device has seen them last until then, by their IDs
        """
        self._find_anchors(tracked_objects)
        viewer = self._viewer
        there = None if viewer is None else viewer.at(time)

        if viewer is None or there is None:
            return {}

        _, last = viewer.appearances(self.last_time, time)
        last |= {number: Sight(time, obj.box) for number, obj in there.items()}
        boxes = self._move(
            viewer,
            tracked_objects,
            {number: sight.box for number, sight in last.items()},
        )
        return {
            obj_id: Sight(last[viewer.links[obj_id]].time, box)
            for obj_id, box in boxes.items()
        }

    def steps(
        self, time: float | None, tracked_objects: Mapping[str, dict[str, Any]]
    ) -> Iterator[tuple[float, dict[str, Box]]]:
        """Tell where objects were in the pictures that the server has left out.

        Each is only told once, as soon as the device knows it.

        Args:
            time: The time of the current picture, None if there is none
            tracked_objects: What the server tracks, as it was in the last picture

        Returns:
            For the time of each picture, the boxes of those that the device has seen, by
            their IDs
        """
        viewer = self._viewer

        if viewer is None or viewer.until is None:
            return

        self._find_anchors(tracked_objects)

        for moment in self._left_out(self.stepped_until, viewer.until, time):
            self.stepped_until = moment
            there = viewer.at(moment) or {}
            boxes = self._move(
                viewer,
                tracked_objects,
                {number: obj.box for number, obj in there.items()},
            )

            if boxes:
                yield moment, boxes

    def _left_out(
        self, since: float, until: float, time: float | None
    ) -> Iterator[float]:
        """The times of the pictures that the server has left out since the last one.

        Args:
            since: After which time
            until: Up to which time
            time: The time of the current picture, None if there is none
        """
        # nobody remembers what was that long ago, or there wasn't any picture yet
        if until - self.last_time > MEMORY:
            return

        fps = self.camera_config.detect.fps
        first = floor(max(0.0, since - self.last_time) * fps + 0.01) + 1
        last = floor((until - self.last_time) * fps + 0.01)

        for count in range(first, last + 1):
            moment = self.last_time + count / fps

            if time is None or time - moment > 0.5 / fps:
                yield moment

    def _find_anchors(self, tracked_objects: Mapping[str, dict[str, Any]]) -> None:
        """Remember where each object was when it was last found."""
        self.anchors = {
            obj_id: self.anchors[obj_id]
            if obj_id in self.anchors and self.anchors[obj_id].time >= obj["frame_time"]
            else Sight(obj["frame_time"], obj["box"])
            for obj_id, obj in tracked_objects.items()
        }

    def _move(
        self,
        viewer: _Viewer,
        tracked_objects: Mapping[str, dict[str, Any]],
        there: Mapping[int, Place],
    ) -> dict[str, Box]:
        """Tell where objects are if a device sees them there.

        Args:
            viewer: The device
            tracked_objects: What the server tracks, as it was in the last picture
            there: Where the device sees something, by its numbers

        Returns:
            Their boxes by their IDs, without those that only stand around
        """
        threshold = self.camera_config.detect.stationary.threshold or 0
        # most of them were found in the same picture
        seen: dict[float, dict[int, SeenObject]] = {}
        boxes: dict[str, Box] = {}

        for obj_id, obj in tracked_objects.items():
            number = viewer.links.get(obj_id, -1)
            now = there.get(number)

            if now is None:
                continue

            time, box = self.anchors[obj_id]

            if time not in seen:
                seen[time] = viewer.at(time) or {}

            before = seen[time][number].box if number in seen[time] else None

            # its box only trembles
            if obj["motionless_count"] >= threshold and (
                before is None or not _has_moved(before, now)
            ):
                continue

            place = self._follow(box, before, now)

            if place is not None:
                boxes[obj_id] = place

        return boxes

    def _follow(self, box: Place, before: Place | None, now: Place) -> Box | None:
        """Move a box in the same way as the device's box for the same object.

        The device may use another model, whose boxes are always a bit larger, say.
        """
        height, width = self.camera_config.frame_shape
        sides = list(now)

        for i in (0, 1) if before is not None else ():
            assert before is not None
            growth = (now[i + 2] - now[i]) / max(1.0, before[i + 2] - before[i])
            size = (box[i + 2] - box[i]) * min(2.0, max(0.5, growth))
            moved = (now[i] + now[i + 2] - before[i] - before[i + 2]) / 2
            center = (box[i] + box[i + 2]) / 2 + moved
            sides[i], sides[i + 2] = center - size / 2, center + size / 2

        left, top = max(0, round(sides[0])), max(0, round(sides[1]))
        right, bottom = (
            min(width - 1, round(sides[2])),
            min(height - 1, round(sides[3])),
        )
        return (left, top, right, bottom) if left < right and top < bottom else None

    def vouch(
        self,
        time: float,
        detections: Sequence[tuple[Any, ...]],
        tracked_objects: Mapping[str, dict[str, Any]],
    ) -> list[tuple[Any, ...]]:
        """Find objects that the server has missed this time, but the device hasn't.

        Args:
            time: The time of the current picture
            detections: What the server has found
            tracked_objects: What it tracks, where the device has moved it to

        Returns:
            Detections for them
        """
        viewer = self._viewer
        there = None if viewer is None else viewer.at(time)

        if viewer is None or not there:
            return []

        missed = []

        for obj_id, obj in tracked_objects.items():
            now = there.get(viewer.links.get(obj_id, -1))

            if now is None or not now.is_sure:
                continue

            box: Box = obj["box"]
            overlaps = _overlaps([box], [detection[2] for detection in detections])[0]

            # two of a kind that are this close can't be told apart
            if any(
                overlap
                >= (SAME_OBJECT_IOU if detection[0] == obj["label"] else SAME_PLACE_IOU)
                for overlap, detection in zip(overlaps, detections)
            ):
                continue

            before = (viewer.at(self.last_time) or {}).get(now.number)

            if (
                before is not None
                and not _has_moved(before.box, now.box)
                and time - self.found_at.get(obj_id, time) > MAX_UNFOUND
            ):
                continue

            w, h = box[2] - box[0], box[3] - box[1]
            region = calculate_region(self.camera_config.frame_shape, *box, 320)
            missed.append(
                (obj["label"], obj["score"], box, w * h, w / max(1, h), region)
            )

        return missed

    def claims(
        self, time: float, detections: Sequence[tuple[Any, ...]]
    ) -> dict[Box, Claim]:
        """Tell who is who in the picture, as the device has seen those in between.

        Args:
            time: The time of the current picture
            detections: Everything that is in there

        Returns:
            What it knows about them, by their boxes
        """
        viewer = self._viewer
        there = None if viewer is None else viewer.at(time)

        if viewer is None or not there:
            return {}

        first, last = viewer.appearances(self.last_time, time)
        ids = {number: obj_id for obj_id, number in viewer.links.items()}
        found = [_Known(None, d[0], d[2], False, False) for d in detections]
        filters = self.camera_config.objects.filters
        claims: dict[Box, Claim] = {}

        for i, number in viewer.pair_up(found, there).items():
            began = first.get(number, Sight(time, found[i].box))
            obj_id = ids.get(number)
            since: float | None = None
            way: tuple[tuple[float, Box], ...] = ()

            if obj_id is None:
                followed_since, looks = viewer.follow(number, time)

                # either of them can be sure, as both have seen it
                if is_certain(detections[i], filters) or (
                    there[number].is_sure
                    and time - followed_since >= MIN_FOLLOWED
                    and looks >= MIN_FOLLOWED_LOOKS
                ):
                    # the server has looked at the picture before that, too
                    since = max(followed_since, self.last_time)
                    way = self._way_to(viewer, found[i].box, there[number], since, time)

            claims[found[i].box] = Claim(
                obj_id,
                frozenset(
                    other
                    for other, its in viewer.links.items()
                    if its in last and last[its].time >= began.time
                ),
                began,
                since,
                way,
            )

        return claims

    def _way_to(
        self, viewer: _Viewer, box: Box, now: SeenObject, since: float, time: float
    ) -> tuple[tuple[float, Box], ...]:
        """Tell how somebody new has got to where the server has found them.

        Args:
            viewer: The device that has seen it
            box: Where that is
            now: How the device sees them there
            since: Since when it follows them
            time: The time of the current picture

        Returns:
            Where they were at the times of the pictures that were left out
        """
        way = []

        for moment in self._left_out(since - NEAR, time, time):
            before = (viewer.at(moment) or {}).get(now.number)
            place = None if before is None else self._follow(box, now.box, before.box)

            if place is not None:
                way.append((moment, place))

        return tuple(way)
