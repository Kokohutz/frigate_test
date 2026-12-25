"""Learns what usually happens in front of a camera, so that the rest stands out.

For each camera and each kind of object, it remembers for four weeks at which hours some
of them were at which places, and how long they stayed. There's no model involved, it
only counts days: what happened on hardly any of them is unusual. That's little work and
a few hundred bytes a day.

Counting days also limits by itself how often something gets pointed out, as what happens
often has soon happened on several days.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, NamedTuple

import numpy as np

HOURS = 24
ROWS, COLUMNS = 18, 32
CELLS = HOURS * ROWS * COLUMNS

# how many days count
DAYS = 28
# fewer don't tell what's usual
MIN_DAYS = 7
# it's unusual if it happened on less than one of so many days
RARE = 25

# how much of a path has to be where others don't go, in widths of the picture
MIN_STRETCH = 0.1
# how far beside a path others count as well, in cells
NEAR = 1
NEAR_AT_THAT_HOUR = 3
# If others only go there at other hours, that means something if they do so on most days,
# or if there's hardly anybody anywhere at that hour
BUSY = 0.6
QUIET = 0.4

# who stays that much longer than nearly everybody else, and at least so many seconds
LONGER = 3.0
MIN_STAY = 60.0
# what's still normal after a user said so about a shorter stay
A_BIT_LONGER = 1.5
# how long they stayed is counted on a logarithmic scale, two for each doubling
STAYS = 48

# Where people wander about, it's usual that some go where nobody went before. So it first
# tries out on some how many it would point out, and keeps quiet if those were too many
MIN_TRIED = 20
MAX_SHARE = 0.05
# if there's more in a day, it's no longer worth pointing out
MAX_A_DAY = 10

# Everything else has to move first, by this share of the picture's width. It may have been
# there for long, like a parked car that was out of sight for a moment
ALWAYS_COUNT = ("person",)
MIN_MOVE = 0.1

# where something was at what time, as shares of the picture's width and height
Path = Sequence[Sequence[Any]]


class Reason(str, Enum):
    # there's hardly ever one of them
    kind = "kind"
    # there's hardly ever one of them at that hour, or not at that place
    time = "time"
    # others don't go there
    place = "place"
    # others don't stay that long
    stay = "stay"


REASONS = list(Reason)


class Finding(NamedTuple):
    """What's unusual about an object."""

    reason: Reason
    # when that became clear
    time: float
    # how many days it's compared with
    days: int
    # on how many of them there was another, if that's what is unusual
    seen: int | None = None
    # how long nearly all others stayed at most, in seconds
    usual: float | None = None


class Accepted(NamedTuple):
    """Something that a user has called normal. It then counts as if it had also happened
    on some of the days before, until it's forgotten like them."""

    # of the object
    id: str
    # what was unusual about it
    reason: Reason
    # when they said so
    time: float
    # how long it stayed, in seconds, and where it went
    stay: float
    path: Path


class Steps(NamedTuple):
    """The places along a path, half a cell apart."""

    hours: np.ndarray
    rows: np.ndarray
    columns: np.ndarray
    # between two of them, in widths of the picture
    length: float
    # how much of the picture it crosses, in widths as well
    extent: float


def day_and_hour(time: float) -> tuple[int, int]:
    """Get the number of a day, and the hour. That's UTC, so another time zone in the
    settings doesn't matter. The hour that summer time takes doesn't either, as an hour
    earlier or later is about the same time here."""
    return divmod(int(time // 3600), HOURS)


def _go_along(path: Path) -> Steps:
    places = np.array([place for place, _ in path], np.float64)
    # as if the picture had 16:9
    x, y = places[:, 0], places[:, 1]
    extent = float(np.hypot(np.ptp(x), np.ptp(y) * 9 / 16))
    at = np.zeros(1)
    length = 0.0

    if len(path) > 1:
        lengths = np.hypot(np.diff(x), np.diff(y) * 9 / 16)
        distances = np.concatenate([[0.0], np.cumsum(lengths)])
        count = max(2, int(distances[-1] * COLUMNS * 2) + 1)
        wanted = np.linspace(0, distances[-1], count)
        length = float(wanted[1])
        at = np.interp(wanted, distances, np.arange(len(path)))
        x = np.interp(wanted, distances, x)
        y = np.interp(wanted, distances, y)

    # A path gets a point whenever something has moved on. So if it stood around before
    # that, it went there around the time of the later point
    hours = np.array([day_and_hour(time)[1] for _, time in path])
    return Steps(
        hours[np.ceil(at).astype(int)],
        np.clip((y * ROWS).astype(int), 0, ROWS - 1),
        np.clip((x * COLUMNS).astype(int), 0, COLUMNS - 1),
        length,
        extent,
    )


def _mark(cells: np.ndarray, path: Path) -> None:
    """Note where something went, a bit for each place and hour."""
    steps = _go_along(path)
    marks = (steps.hours * ROWS + steps.rows) * COLUMNS + steps.columns
    bits = (128 >> (marks & 7)).astype(np.uint8)
    np.bitwise_or.at(cells, marks >> 3, bits)


def _add_nearby(
    values: np.ndarray, axis: int, reach: int, wrap: bool = False
) -> np.ndarray:
    """Add what's up to so many cells away along an axis."""
    result = values.copy()

    for distance in range(1, reach + 1):
        for shift in (-distance, distance):
            moved = np.roll(values, shift, axis)

            if not wrap:
                edge = [slice(None)] * values.ndim
                edge[axis] = slice(0, shift) if shift > 0 else slice(shift, None)
                moved[tuple(edge)] = False

            result |= moved

    return result


def _longest(is_odd: np.ndarray) -> int:
    """How many in a row there are at most."""
    edges = np.flatnonzero(np.diff(np.concatenate([[False], is_odd, [False]])))
    return int((edges[1::2] - edges[::2]).max(initial=0))


@dataclass
class Day:
    """What one kind of objects did in front of a camera on one day."""

    # at which hours it was watched
    watched: np.ndarray = field(default_factory=lambda: np.zeros(HOURS, np.bool_))
    # who was where at which hour, a bit for each, if there was one at all
    cells: np.ndarray | None = None
    # how many stayed for how long
    stays: np.ndarray = field(default_factory=lambda: np.zeros(STAYS, np.uint16))
    # how many it was tried out on, and how many of them stood out for each reason
    tried: int = 0
    odd: np.ndarray = field(default_factory=lambda: np.zeros(len(REASONS), np.uint16))

    def add(self, stay: float, path: Path) -> None:
        """Note how long something stayed, and where it went."""
        if self.cells is None:
            self.cells = np.zeros(CELLS // 8, np.uint8)

        _mark(self.cells, path)
        self.stays[min(STAYS - 1, int(2 * np.log2(max(1.0, stay))))] += 1


@dataclass
class Usual:
    """What the days before one have in common."""

    day: int
    # on how many days it was watched, for each hour
    watched: np.ndarray = field(default_factory=lambda: np.zeros(HOURS, np.uint16))
    # on how many days there was one: at all, for each hour, for each place, for both
    days: int = 0
    hours: np.ndarray = field(default_factory=lambda: np.zeros(HOURS, np.uint16))
    places: np.ndarray = field(
        default_factory=lambda: np.zeros((ROWS, COLUMNS), np.uint16)
    )
    both: np.ndarray = field(
        default_factory=lambda: np.zeros((HOURS, ROWS, COLUMNS), np.uint16)
    )
    # how long nearly everybody stayed at most, and what a user has accepted, in seconds
    stay: float | None = None
    accepted: float = 0.0
    # how many it was tried out on, and how many of them stood out for each reason
    tried: int = 0
    odd: np.ndarray = field(default_factory=lambda: np.zeros(len(REASONS), np.uint32))

    def add(self, cells: np.ndarray, days: int = 1) -> None:
        """Add where they were on some days."""
        bits = np.unpackbits(cells).view(np.bool_)
        marks = bits.reshape(HOURS, ROWS, COLUMNS)
        places = _add_nearby(_add_nearby(marks.any(axis=0), 0, NEAR), 1, NEAR)
        # an hour earlier or later is about the same time
        around = _add_nearby(marks, 0, 1, wrap=True)
        hours = around.any(axis=(1, 2))

        for axis in (1, 2):
            around = _add_nearby(around, axis, NEAR_AT_THAT_HOUR)

        self.days += days
        self.hours += hours * np.uint16(days)
        self.places += places * np.uint16(days)
        self.both += around * np.uint16(days)

    def compare(
        self, stay: float, path: Path, is_fixed: bool, has_to_move: bool
    ) -> Iterator[tuple[Reason, bool, int | None]]:
        """Get everything that's unusual about an object, whether that's certain, and on
        how many days there was another. If it isn't certain, there might just be a lot
        of coming and going."""
        steps = _go_along(path)

        if has_to_move and steps.extent < MIN_MOVE:
            return

        _, hour = day_and_hour(path[-1][1])
        known = int(self.watched[hour])
        rare = known // RARE

        if self.days <= rare:
            yield Reason.kind, True, self.days
            return

        if self.hours[hour] <= rare:
            yield Reason.time, True, int(self.hours[hour])
            return

        if is_fixed and steps.length > 0:
            needed = MIN_STRETCH / steps.length
            places = self.places[steps.rows, steps.columns]

            if _longest(places <= rare) >= needed:
                yield Reason.place, False, int(places[places <= rare].max())
            else:
                then = self.both[steps.hours, steps.rows, steps.columns]
                is_odd = then <= rare
                is_busy = places >= BUSY * known
                is_quiet = self.hours[steps.hours] <= QUIET * known

                if _longest(is_odd & (is_busy | is_quiet)) >= needed:
                    yield Reason.time, False, int(then[is_odd].max())

        if self.stay is not None and stay >= max(
            MIN_STAY, LONGER * self.stay, A_BIT_LONGER * self.accepted
        ):
            yield Reason.stay, False, None


class Habit:
    """What one kind of objects usually does in front of a camera."""

    def __init__(self) -> None:
        self.days: dict[int, Day] = {}
        self.accepted: dict[str, Accepted] = {}
        self._usual: Usual | None = None

    def on(self, day: int) -> Day:
        if day not in self.days:
            self.days[day] = Day()

            for number in [number for number in self.days if number < day - DAYS]:
                del self.days[number]

            for id, one in list(self.accepted.items()):
                if day_and_hour(one.time)[0] < day - DAYS:
                    del self.accepted[id]

        return self.days[day]

    def before(self, day: int) -> Usual:
        """What was usual on the days before that one."""
        if self._usual is None or self._usual.day != day:
            self._usual = self._sum_up(day)

        return self._usual

    def add(self, day: int, stay: float, path: Path) -> None:
        self.on(day).add(stay, path)

        if self._usual is not None and day < self._usual.day:
            self._usual = None

    def accept(self, accepted: Accepted) -> None:
        self.accepted[accepted.id] = accepted
        self._usual = None

    def take_back(self, id: str) -> bool:
        self._usual = None
        return self.accepted.pop(id, None) is not None

    def _sum_up(self, day: int) -> Usual:
        usual = Usual(day)
        stays = np.zeros(STAYS, np.uint32)

        for number, one in self.days.items():
            if not day - DAYS <= number < day:
                continue

            usual.watched += one.watched
            usual.tried += one.tried
            usual.odd += one.odd
            stays += one.stays

            if one.cells is not None:
                usual.add(one.cells)

        for accepted in self.accepted.values():
            if day_and_hour(accepted.time)[0] < day - DAYS:
                continue

            if accepted.reason == Reason.stay:
                usual.accepted = max(usual.accepted, accepted.stay)
            else:
                cells = np.zeros(CELLS // 8, np.uint8)
                _mark(cells, accepted.path)
                usual.add(cells, DAYS // RARE + 1)

        if stays.any():
            most = np.searchsorted(np.cumsum(stays), stays.sum() * 0.98)
            usual.stay = float(2 ** ((most + 1) / 2))

        return usual


class Habits:
    """What usually happens in front of all cameras."""

    def __init__(self) -> None:
        # for each camera and each kind of object
        self.habits: dict[tuple[str, str], Habit] = {}

    def of(self, camera: str, kind: str) -> Habit:
        return self.habits.setdefault((camera, kind), Habit())

    def watch(self, camera: str, kinds: Iterable[str], time: float) -> None:
        """Note that objects of these kinds would be seen at that time."""
        day, hour = day_and_hour(time)

        for kind in kinds:
            self.of(camera, kind).on(day).watched[hour] = True

    def learn(
        self,
        camera: str,
        kind: str,
        start: float,
        end: float,
        path: Path,
        is_fixed: bool = True,
    ) -> None:
        """Learn from an object that has left.

        Args:
            camera: The camera's name
            kind: What it is
            start: When it came
            end: When it left
            path: Where it went
            is_fixed: Whether the camera always looks at the same place
        """
        habit = self.of(camera, kind)
        day, _ = day_and_hour(end)
        usual = habit.before(day)

        if usual.watched[day_and_hour(path[-1][1])[1]] >= MIN_DAYS:
            today = habit.on(day)
            today.tried += 1

            for reason, _, _ in usual.compare(
                end - start, path, is_fixed, kind not in ALWAYS_COUNT
            ):
                today.odd[REASONS.index(reason)] += 1

        habit.add(day, end - start, path)

    def judge(
        self,
        camera: str,
        kind: str,
        start: float,
        now: float,
        path: Path,
        is_fixed: bool = True,
    ) -> Finding | None:
        """Find out whether something's unusual about an object that is there.

        Args:
            camera: The camera's name
            kind: What it is
            start: When it came
            now: What time it is
            path: Where it went so far
            is_fixed: Whether the camera always looks at the same place

        Returns:
            What's unusual, None if nothing is or if that can't be told yet
        """
        habit = self.habits.get((camera, kind))

        if habit is None:
            return None

        day, _ = day_and_hour(now)
        usual = habit.before(day)
        known = int(usual.watched[day_and_hour(path[-1][1])[1]])

        if known < MIN_DAYS:
            return None

        today = habit.on(day)
        tried = usual.tried + today.tried
        odd = usual.odd + today.odd

        for reason, is_certain, seen in usual.compare(
            now - start, path, is_fixed, kind not in ALWAYS_COUNT
        ):
            index = REASONS.index(reason)
            is_rare = tried >= MIN_TRIED and odd[index] <= tried * MAX_SHARE

            if (is_certain or is_rare) and today.odd[index] < MAX_A_DAY:
                stay = usual.stay if reason == Reason.stay else None
                return Finding(reason, now, known, seen, stay)

        return None
