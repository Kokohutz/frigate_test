"""Decides when a camera may rest because nothing new moves in its picture.

Decoding video is most of what a camera costs while nothing happens, and all that
follows only confirms that nothing did. A video stream has a complete picture
every second or so, and in between only what changed since the picture before.
The complete ones can be decoded alone, at a small part of the cost. So that is
all a resting camera looks at. It keeps what comes in between the way the camera
sent it, and when a complete picture shows something new, everything since the
last one is decoded after all and goes through detection in order, with the times
at which it came in. Detection is a moment late then, but it misses nothing that
is in view for longer than the time between two complete pictures.

While somebody watches the camera on a device that follows everything that moves, it
may rest even though something does, see frigate.browser_detection.cover.

The capture process does the decoding, but only the detection process can tell
whether something is new. What they have to tell each other is in the notes.
"""

from collections import deque
from dataclasses import dataclass
from statistics import median
from struct import calcsize, pack_into, unpack_from
from typing import Any

from frigate.config import CameraConfig
from frigate.track.life import MOVED_OVERLAP
from frigate.util.image import FrameManager, intersection_over_union
from frigate.util.matching import Box

# seconds that a picture may be older than the one before it, because some cameras
# send them in another order than they were taken in
OUT_OF_ORDER = 1.0

# seconds without anything new after which a camera rests
REST_AFTER = 4.0
# seconds that somebody counts as watching a camera's pictures after getting one, and
# how soon they have to ask for the next one to count as watching at all
WATCHED_FOR = 3.0
WATCHING_INTERVAL = 2.0
# how much later than expected a complete picture may come, as a share of the time
# between two and in seconds
LATE_SHARE = 0.15
LATE_TIME = 0.1
# how many times in a row complete pictures have to come in time
STEADY_INTERVALS = 4
# The same while a device follows everything that moves: seconds after which a camera rests
# even though something does, and between two looks at it, or how many there may be if it
# doesn't send complete pictures more often. And how old such a picture may get until the
# device has told about it
COVERED_REST_AFTER = 0.3
COVERED_INTERVAL = 2.0
MAX_COVERED_INTERVAL = 4.0
MAX_COVERED_AGE = 3.5
# seconds before a look since when the device has to have followed something, so that it's
# no news to it that something moves
FOLLOWED_BEFORE = 0.5

# seconds over which the sizes of compressed pictures are added up, and how many
# of these sums from while nothing moved say what is usual
ALARM_WINDOW = 0.4
ALARM_MEMORY = 150
MIN_ALARM_MEMORY = 15
# how many times the usual sum, and the largest usual one, is an alarm
ALARM_FACTOR = 2.0
ALARM_MARGIN = 1.4

# a place where something was found is remembered for as long as it has been there, but
# for this many seconds at least and at most. And how many of them
MIN_PLACE_MEMORY = 60.0
MAX_PLACE_MEMORY = 600.0
MAX_PLACES = 50

# seconds until half of how a camera spent its time is forgotten
LOG_MEMORY = 600.0

# percent of a core that decoding may take where a graphics chip could do it instead,
# while the camera is awake and on average. A chip isn't free either: ffmpeg has to hand
# it the video and to get the pictures back, which took 7 to 8% on a small Intel server
MAX_AWAKE_COST = 25.0
MAX_COST = 10.0
# seconds of the camera being awake, and of all, over which that is measured. What is far
# too much is noticed sooner
AWAKE_TIME = 10.0
COST_TIME = 600.0


class _Note:
    """A number that the processes of a camera share."""

    def __init__(self, index: int) -> None:
        self.offset = index * calcsize("d")

    def __get__(self, notes: "RestNotes", owner: type | None = None) -> float:
        value: float = unpack_from("d", notes.buffer, self.offset)[0]
        return value

    def __set__(self, notes: "RestNotes", value: float) -> None:
        pack_into("d", notes.buffer, self.offset, value)


class RestNotes:
    """What the processes of a camera tell each other about resting and keeping up.

    They are in shared memory, because the capture process looks at them for every
    compressed picture.
    """

    # by the capture process: time of the picture that a resting camera asks about
    looked_at = _Note(0)

    # by the detection process: times of the last picture that it is done with, of
    # the last one that it wants to see everything before of, and of the last one
    # with something going on
    seen_at = _Note(1)
    news_at = _Note(2)
    busy_at = _Note(3)

    # by all processes that show pictures: when somebody last watched the camera
    watched_at = _Note(4)

    # by the capture process, for the statistics: whether it decodes the stream
    # itself, whether the camera rests, seconds between two complete pictures, share
    # of the last minutes that the camera rested, and percent of a core that
    # capturing takes while it is awake and while it rests
    decodes = _Note(5)
    resting = _Note(6)
    interval = _Note(7)
    rested = _Note(8)
    awake_cost = _Note(9)
    resting_cost = _Note(10)

    # by the watchdog: whether it turned out that only ffmpeg can decode the stream
    unfit = _Note(11)

    # by the capture process: whether there's too little time to look at all pictures
    is_short = _Note(12)

    # by the capture process, if it decodes the stream itself: size of the camera's
    # pictures, and how many of them there are per second
    width = _Note(13)
    height = _Note(14)
    fps = _Note(15)

    # by the watchdog: whether the stream is too much for the CPU, so that a graphics
    # chip decodes it instead
    on_chip = _Note(16)

    # by the detection process: number of the device that follows everything that moves
    # there, 0 if there's none, when it last did, and time of the last picture in which
    # something moved, no matter who follows it
    covered_by = _Note(17)
    followed_at = _Note(18)
    moving_at = _Note(19)

    # by the capture process: whether the sizes of the compressed pictures suggest that
    # something has begun to move
    is_alarmed = _Note(20)

    # by the capture process, for the statistics: seconds of video so far of which
    # detection only got a complete picture now and then
    left_out = _Note(21)

    SIZE = 22 * calcsize("d")

    def __init__(self, buffer: Any, frame_manager: FrameManager) -> None:
        self.buffer = buffer
        # the memory is only open for as long as this exists
        self.frame_manager = frame_manager

    @property
    def is_covered(self) -> bool:
        """Whether a device follows everything that moves there."""
        return self.covered_by > 0

    @staticmethod
    def name(camera: str) -> str:
        """What the frame manager calls the notes of a camera."""
        return f"{camera}_frame_rest"

    @classmethod
    def create(cls, frame_manager: FrameManager, camera: str) -> None:
        """Set up blank notes for a camera.

        Notes that exist are kept and wiped: when a camera is started again, the other
        processes still have them open.
        """
        buffer: Any = frame_manager.create(cls.name(camera), cls.SIZE)

        if len(buffer) < cls.SIZE:
            # left behind by a version that noted less
            frame_manager.delete(cls.name(camera))
            buffer = frame_manager.create(cls.name(camera), cls.SIZE)

        buffer[: cls.SIZE] = bytes(cls.SIZE)

    @classmethod
    def open(cls, frame_manager: FrameManager, camera: str) -> "RestNotes | None":
        """The notes of a camera, None if it has none."""
        buffer = frame_manager.write(cls.name(camera))
        return None if buffer is None else cls(buffer, frame_manager)


def rest_limit(config: CameraConfig) -> float:
    """Seconds that may pass between two looks at a camera, 0 if it may not rest."""
    cpu_saver = config.detect.cpu_saver

    if not cpu_saver.rest:
        return 0.0

    # a camera counts as offline when its last picture is too old
    return float(min(cpu_saver.max_delay, config.ffmpeg.retry_interval / 2))


def look_limit(config: CameraConfig, notes: RestNotes, interval: float | None) -> float:
    """Seconds that may pass between two looks at a camera as things are now.

    Args:
        config: The camera's config
        notes: Its notes
        interval: Seconds between two complete pictures, if that's known
    """
    limit = rest_limit(config)

    if limit <= 0 or not notes.is_covered:
        return limit

    longest = covered_limit(config, interval)
    # what is going on has to be seen this often, whatever may be missed otherwise
    return longest if notes.moving_at >= notes.looked_at else max(limit, longest)


def covered_limit(config: CameraConfig, interval: float | None) -> float:
    """Seconds that may pass between two looks while a device follows what moves."""
    longest = max(COVERED_INTERVAL, min(MAX_COVERED_INTERVAL, interval or 0.0))
    return min(longest, float(config.ffmpeg.retry_interval / 2))


def can_be_covered(config: CameraConfig, notes: RestNotes) -> bool:
    """Whether it would help a camera if a device follows everything that moves."""
    return (
        notes.decodes > 0
        and rest_limit(config) > 0
        and config.detect.cpu_saver.rest_while_watched
        and config.detect.enabled
        # any of the pictures might be the one where these can be read
        and not config.face_recognition.enabled
        and not config.lpr.enabled
    )


def late_after(interval: float) -> float:
    """Seconds after which something is late that should come at an interval."""
    return interval * (1 + LATE_SHARE) + LATE_TIME


@dataclass
class _Place:
    """Where something was found."""

    box: tuple[int, ...]
    since: float
    seen_at: float

    @property
    def memory(self) -> float:
        """Seconds that this is worth remembering when there is nothing any more."""
        stood_for = self.seen_at - self.since
        return max(MIN_PLACE_MEMORY, min(MAX_PLACE_MEMORY, stood_for))


@dataclass
class _Follower:
    """What there is to know about something that the tracker follows."""

    first_box: tuple[int, ...]
    has_moved: bool = False
    # whether it has gone so far that nothing of it is where it was at first. What only
    # looks different from picture to picture never does that
    has_left: bool = False
    # whether detection was sure about it at least once
    is_certain: bool = False


class StandingThings:
    """Knows what only stands around, however often detection changes its mind about it.

    A coat on a rack or a car that is parked in the dark is found in one picture and not
    in the next, and its box is never quite the same. For the tracker, that's something
    that moves, vanishes and comes back, for hours. So this goes by the place: where
    something has been for a while, it's nothing new that it's still there. Unless it
    has come from somewhere else, as people take the same way as others before them.
    """

    def __init__(self) -> None:
        self.places: list[_Place] = []
        self.objects: dict[str, _Follower] = {}
        self.now = 0.0

    def what_else(
        self, tracker: Any, now: float, config: CameraConfig
    ) -> list[tuple[str | None, Box]]:
        """Find everything that doesn't just stand there.

        Args:
            tracker: The camera's tracker
            now: Time of the last picture that it was given
            config: The camera's config

        Returns:
            The IDs, None for what the tracker isn't sure of yet, and boxes
        """
        self._forget(now, tracker.tracked_objects)
        threshold = config.detect.stationary.threshold or 0
        settled_after = threshold / config.detect.fps
        # all of the places have to be noted
        others: list[tuple[str | None, Box]] = [
            (None, box)
            for box in tracker.untracked_object_boxes
            if self._stood_for(box, True) < settled_after
        ]

        for obj_id, obj in tracker.tracked_objects.items():
            box = obj["box"]
            is_found = tracker.disappeared.get(obj_id, 0) == 0
            stood_for = self._stood_for(box, is_found)
            known = self.objects.setdefault(obj_id, _Follower(tuple(box)))
            overlap = intersection_over_union(box, known.first_box)
            known.has_moved |= overlap < MOVED_OVERLAP
            known.has_left |= overlap == 0

            if is_found and not known.is_certain:
                filters = config.objects.filters.get(obj["label"])
                known.is_certain = not filters or obj["score"] >= filters.threshold

            if (
                obj["motionless_count"] < threshold
                and (known.has_left or stood_for < settled_after)
            ) or (
                # it's somebody, and they should be searched for in every picture
                not is_found and known.has_moved and known.is_certain
            ):
                others.append((obj_id, box))

        return others

    def _stood_for(self, box: Any, is_found: bool) -> float:
        """Seconds since something was first found where a box is."""
        for place in self.places:
            if _is_same_place(box, place.box):
                break
        else:
            place = _Place(tuple(box), self.now, self.now)
            self.places.append(place)

        if is_found:
            place.seen_at = self.now

        return self.now - place.since

    def _forget(self, now: float, tracked_objects: dict[str, Any]) -> None:
        if now < self.now - OUT_OF_ORDER:
            # the clock was set back
            self.places.clear()

        self.now = now
        self.objects = {
            obj_id: known
            for obj_id, known in self.objects.items()
            if obj_id in tracked_objects
        }
        places = [place for place in self.places if now - place.seen_at < place.memory]
        # where something is found most often comes first, as it's searched for the most
        places.sort(key=lambda place: place.seen_at, reverse=True)
        self.places = places[:MAX_PLACES]


def _is_same_place(box: Any, other: Any) -> bool:
    """Whether something that was in one box and is in another has hardly moved."""
    return bool(intersection_over_union(box, other) >= MOVED_OVERLAP)


class PicturePicker:
    """Picks the pictures of a stream that detection gets, at its frame rate."""

    def __init__(self, fps: float) -> None:
        self.fps = fps
        self.time: float | None = None
        # pictures that detection should have got by now, compared to what it did
        self.owed = 1.0

    def pick(self, time: float) -> bool:
        """Whether detection gets the picture from this time in the stream."""
        if self.time is None or time < self.time - OUT_OF_ORDER:
            # it's the first one, or the clock of the stream was set anew
            self.owed = 1.0
            self.time = time
        elif time > self.time:
            self.owed = min(1.0, self.owed + (time - self.time) * self.fps)
            self.time = time

        if self.owed < 0.5:
            return False

        self.owed -= 1
        return True

    def continue_after(self, time: float) -> None:
        """Go on as if the picture from this time had been the last one."""
        self.time = time
        self.owed = 0.0


class Rhythm:
    """Keeps track of how often a stream has a complete picture."""

    def __init__(self) -> None:
        self.intervals: deque[float] = deque(maxlen=STEADY_INTERVALS)
        self.last: float | None = None

    def add(self, time: float) -> None:
        """Take note of when a complete picture came in."""
        if self.last is not None and time > self.last:
            self.intervals.append(time - self.last)

        self.last = time

    @property
    def interval(self) -> float | None:
        """The longest recent time between two, None while there are too few."""
        return max(self.intervals) if len(self.intervals) == STEADY_INTERVALS else None

    def longest(self, now: float) -> float:
        """The longest recent time without one so far, which may still go on."""
        current = 0.0 if self.last is None else now - self.last
        return max(*self.intervals, current, 0.0)

    def keeps_up(self, limit: float) -> bool:
        """Whether complete pictures come at least this often, in seconds."""
        return self.interval is not None and self.interval <= late_after(limit)


class SizeAlarm:
    """Notices when the compressed pictures of a still scene suddenly get bigger.

    A camera that sends no more than it has to needs next to nothing for a scene
    that stands still, and several times as much once something moves. That gives
    away even what is gone again before the next complete picture. Many cameras use
    up the same data rate all the time though, and noise at night takes as much as
    movement does. What's usual for them is close to the most they ever send, so
    for them this stays silent.
    """

    def __init__(self) -> None:
        self.usual: deque[int] = deque(maxlen=ALARM_MEMORY)
        self.limit = float("inf")
        self.restart()

    def restart(self) -> None:
        """Start to add up anew, but keep what is usual."""
        self.sizes: deque[tuple[float, int]] = deque()
        self.total = 0
        self.sampled_at: float | None = None
        # the largest sum since the alarm went off, 0 while it hasn't
        self.peak = 0

    def add(self, time: float, size: int) -> bool:
        """Take in a compressed picture that isn't a complete one.

        Args:
            time: When it came in, in seconds
            size: Its size in bytes

        Returns:
            Whether the alarm is on, because some were much bigger than usual
        """
        self.sizes.append((time, size))
        self.total += size

        while time - self.sizes[0][0] >= ALARM_WINDOW:
            self.total -= self.sizes.popleft()[1]

        if self.sampled_at is None:
            self.sampled_at = time

        if self.peak or self.total > self.limit:
            self.peak = max(self.peak, self.total)
            return True

        if time - self.sampled_at >= ALARM_WINDOW:
            self.sampled_at = time
            self._accept(self.total)

        return False

    def dismiss(self) -> None:
        """Count all that came in while the alarm was on as usual, say due to rain."""
        if self.peak:
            self._accept(self.peak)

    def _accept(self, total: int) -> None:
        self.usual.append(total)

        if len(self.usual) >= MIN_ALARM_MEMORY:
            self.limit = max(
                ALARM_FACTOR * median(self.usual), ALARM_MARGIN * max(self.usual)
            )


class RestLog:
    """Measures how much a camera rested lately, and what capturing takes."""

    def __init__(self) -> None:
        # by whether the camera was resting
        self.seconds = {True: 0.0, False: 0.0}
        self.costs = {True: (0.0, 0.0), False: (0.0, 0.0)}
        # all of them, with nothing forgotten
        self.total = 0.0

    def add(self, resting: bool, seconds: float, cpu_seconds: float) -> None:
        """Take in how a stretch of time was spent."""
        self.total += seconds
        keep = 0.5 ** (seconds / LOG_MEMORY)

        for state in self.seconds:
            self.seconds[state] *= keep

        self.seconds[resting] += seconds
        spent, of = self.costs[resting]
        self.costs[resting] = (spent * keep + cpu_seconds, of * keep + seconds)

    @property
    def rested(self) -> float:
        """Share of the time that the camera rested."""
        total = sum(self.seconds.values())
        return self.seconds[True] / total if total else 0.0

    def cost(self, resting: bool) -> float:
        """Percent of a core that capturing took, 0 while that isn't known."""
        spent, of = self.costs[resting]
        return 100 * spent / of if of >= 1 else 0.0

    def excess(self) -> float:
        """Percent of a core that capturing takes if that's too much, otherwise 0."""
        spent, of = self.costs[False]
        # as if it had taken nothing at all in what's left of the time to measure
        awake = 100 * spent / max(of, AWAKE_TIME)

        if awake > MAX_AWAKE_COST:
            return self.cost(False)

        usual = self.rested * self.cost(True) + (1 - self.rested) * self.cost(False)
        return usual if self.total >= COST_TIME and usual > MAX_COST else 0.0
