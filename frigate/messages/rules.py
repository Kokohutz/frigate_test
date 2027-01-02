"""Decides what people get a message about.

A rule is applied the same way to what the cameras see right now and to what's stored
from the last days. So the settings can show in advance what it would have done.
"""

from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Collection, Iterator, Mapping, Sequence
from datetime import UTC, datetime, time, timedelta, tzinfo
from types import MappingProxyType
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tzlocal import get_localzone

from frigate.config import CameraConfig, FrigateConfig
from frigate.config.messages import (
    LineDirectionEnum,
    MessageRuleConfig,
    WeekdayEnum,
    read_places,
)
from frigate.messages.places import Area, Line, Place, split
from frigate.parcels.kinds import LABELS as PACKAGES
from frigate.pictures.kinds import GROUPS
from frigate.plates.reading import normalize, pool
from frigate.util.time import get_normalized_tz_name

MINUTE = 60
HOUR = 60 * MINUTE
DAY = 24 * HOUR

# who's gone for less than this, in seconds, has been there all the time
SHORT_ABSENCE = 3.0
# what hasn't moved for longer than this at first, in seconds, was there before
ARRIVAL = 10.0

# A rule doesn't send more than this in an hour. It would only be a nuisance, and the
# messengers block who sends too much
MOST_PER_HOUR = 30

WEEKDAYS = list(WeekdayEnum)


class Sighting(NamedTuple):
    """An object that was in front of a camera, or a sound, as it's stored."""

    id: str
    camera: str
    label: str
    # who it is, or the logo on it
    name: str | None
    # its number plate
    plate: str | None
    start: float
    end: float
    zones: Collection[str]
    # what's unusual about it, if anything is
    unusual: Mapping[str, Any] | None
    # where it was when, each time it had moved on. Nobody knows that of a sound
    path: Sequence[tuple[float, Place]]
    # whether it's somebody who was seen well, and who is nobody with a name
    is_stranger: bool = False
    # the color and the type of a vehicle, or what kind of animal it is, if it's certain
    looks: Mapping[str, str] = MappingProxyType({})


class Hours:
    """The time of the day and the days of the week when a rule applies."""

    def __init__(self, rule: MessageRuleConfig, timezone: tzinfo) -> None:
        self.timezone = timezone
        self.start = time.fromisoformat(rule.start or "00:00")
        self.end = time.fromisoformat(rule.end or "00:00")
        self.days = {WEEKDAYS.index(day) for day in rule.days} or set(range(7))
        self.is_after_midnight = self.end <= self.start

    def cover(self, moment: float) -> bool:
        """Tell whether a moment is in that time."""
        local = datetime.fromtimestamp(moment, self.timezone)
        now = local.time()

        if self.start <= now and (self.is_after_midnight or now < self.end):
            return local.weekday() in self.days

        if self.is_after_midnight and now < self.end:
            # it began the day before
            return (local.weekday() - 1) % 7 in self.days

        return False

    def between(self, start: float, end: float) -> Iterator[tuple[float, float]]:
        """Get when that time began and ended, as often as it ended between two times."""
        day = datetime.fromtimestamp(start, self.timezone).date() - timedelta(days=1)

        while (
            begin := datetime.combine(day, self.start, self.timezone)
        ).timestamp() < end:
            last_day = day + timedelta(days=1) if self.is_after_midnight else day
            finish = datetime.combine(last_day, self.end, self.timezone).timestamp()

            if day.weekday() in self.days and start < finish <= end:
                yield begin.timestamp(), finish

            day += timedelta(days=1)


class Follower(ABC):
    """Follows one object and notices each moment when it does what a rule is about."""

    @abstractmethod
    def move(self, time: float, place: Place, zones: Collection[str]) -> list[float]:
        """Go on to the next place of the object, and get the moments until then."""

    def wait(self, time: float, zones: Collection[str]) -> list[float]:
        """Get the moments until a time when it's still about where it was."""
        return []

    def leave(self, time: float) -> list[float]:
        """Get the moments until it's gone."""
        return []

    def is_there(self, time: float) -> bool:
        """Tell whether it's where the rule is about, even if it doesn't move."""
        return False

    def times(self, until: float) -> list[tuple[float, float]]:
        """Get from when until when it was where the rule is about, up to a time."""
        return []


class Stay(Follower):
    """Notices when an object has been somewhere for long enough, and each move after.

    So a car that's parked there isn't news when a rule's time begins, but it is when it
    leaves.
    """

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        # since when it has been there, and when it left
        self.since: float | None = None
        self.left: float | None = None
        self.was_long = False
        # the times it was there for long enough before
        self.before: list[tuple[float, float]] = []

    def _go_in(self, time: float) -> None:
        if self.since is None or (
            self.left is not None and time - self.left >= SHORT_ABSENCE
        ):
            self.before = self.times(time)
            self.since = time
            self.was_long = False

        self.left = None

    def _go_out(self, time: float) -> None:
        if self.left is None:
            self.left = time

    def _get_moments(self, now: float, has_moved: bool = False) -> list[float]:
        if self.since is None:
            return []

        moments = []

        if not self.was_long:
            if (now if self.left is None else self.left) - self.since < self.seconds:
                return []

            self.was_long = True
            moments.append(self.since + self.seconds)

        if has_moved and self.left is None and now not in moments:
            moments.append(now)

        return moments

    def wait(self, time: float, zones: Collection[str]) -> list[float]:
        return self._get_moments(time)

    def leave(self, time: float) -> list[float]:
        return self._get_moments(time)

    def is_there(self, time: float) -> bool:
        return (
            self.since is not None
            and self.left is None
            and time - self.since >= self.seconds
        )

    def times(self, until: float) -> list[tuple[float, float]]:
        if self.since is None:
            return self.before

        begin = self.since + self.seconds
        end = until if self.left is None else self.left
        return self.before if end < begin else [*self.before, (begin, end)]


class Anywhere(Stay):
    """Notices an object wherever it is in the picture."""

    def __init__(self, seconds: float, start: float) -> None:
        super().__init__(seconds)
        self._go_in(start)

    def move(self, time: float, place: Place, zones: Collection[str]) -> list[float]:
        return self._get_moments(time, has_moved=True)


class InZones(Stay):
    """Notices an object in some zones. Whether it's in there depends on more than its
    place, so that's known already."""

    def __init__(self, seconds: float, zones: Collection[str]) -> None:
        super().__init__(seconds)
        self.zones = frozenset(zones)

    def _look(self, time: float, zones: Collection[str]) -> None:
        if self.zones.isdisjoint(zones):
            self._go_out(time)
        else:
            self._go_in(time)

    def move(self, time: float, place: Place, zones: Collection[str]) -> list[float]:
        self._look(time, zones)
        return self._get_moments(time, has_moved=True)

    def wait(self, time: float, zones: Collection[str]) -> list[float]:
        self._look(time, zones)
        return self._get_moments(time)


class InAreas(Stay):
    """Notices an object in some areas that are given by their corners."""

    def __init__(self, seconds: float, areas: Sequence[Area], start: float) -> None:
        super().__init__(seconds)
        self.areas = areas
        self.last_time = start
        self.last_place: Place | None = None

    def move(self, time: float, place: Place, zones: Collection[str]) -> list[float]:
        last_time, last_place = self.last_time, self.last_place or place
        self.last_time, self.last_place = time, place
        moments = []

        # it may have been in there and out again on its way
        for share, is_in in split(last_place, place, self.areas):
            at = last_time + (time - last_time) * share

            if is_in:
                self._go_in(at)
            else:
                self._go_out(at)

            moments += self._get_moments(at)

        return moments + self._get_moments(time, has_moved=True)


class Crossing(Follower):
    """Notices when an object crosses a line."""

    def __init__(self, line: Line, direction: LineDirectionEnum) -> None:
        self.line = line
        self.direction = direction

    def _get_moments(self, crossed: tuple[float, bool] | None) -> list[float]:
        if crossed is None:
            return []

        time, is_left = crossed
        side = LineDirectionEnum.left if is_left else LineDirectionEnum.right
        return [time] if self.direction in (side, LineDirectionEnum.any) else []

    def move(self, time: float, place: Place, zones: Collection[str]) -> list[float]:
        return self._get_moments(self.line.move(time, place))

    def leave(self, time: float) -> list[float]:
        return self._get_moments(self.line.settle())


def _simplify(plate: str) -> str:
    """Write a license plate so that it's the same however somebody enters it."""
    return pool(normalize(plate))


class Rule:
    """A rule of the settings, ready to be applied."""

    def __init__(self, config: MessageRuleConfig, timezone: tzinfo) -> None:
        self.config = config
        self.hours = Hours(config, timezone)
        self.line = read_places(config.line)
        self.area = read_places(config.area)
        self.zones = frozenset(config.zones)
        self.names = frozenset(name.casefold() for name in config.names)
        # somebody may enter a plate with spaces, or with an O instead of a zero
        self.plates = frozenset(_simplify(name) for name in config.names) - {""}
        # a red or blue one that's a pickup
        self.looks: dict[str, set[str]] = {}

        for look in config.looks:
            self.looks.setdefault(GROUPS[look], set()).add(look)

    def is_for(self, camera: CameraConfig, label: str) -> bool:
        """Tell whether it's about such objects or sounds in front of a camera."""
        config = self.config
        labels: Collection[str] = config.sounds or config.objects

        if not labels and label in PACKAGES:
            # Whoever has brought it is news already
            return False

        return (
            (not config.cameras or camera.name in config.cameras)
            and (not labels or label in labels)
            and (not self.zones or not self.zones.isdisjoint(camera.zones))
        )

    def fits(
        self,
        name: str | None,
        plate: str | None,
        is_unusual: bool,
        is_stranger: bool,
        looks: Mapping[str, str] = MappingProxyType({}),
    ) -> bool:
        """Tell whether it's about somebody with this name or license plate, or about
        something that looks like that. All of it is often only known after a while, and
        what's unusual only turns out then, too."""
        if self.config.only_unusual and not is_unusual:
            return False

        if any(looks.get(group) not in wanted for group, wanted in self.looks.items()):
            return False

        if self.config.strangers:
            return not name and (is_stranger or bool(plate))

        return (
            not self.names
            or (name or "").casefold() in self.names
            or _simplify(plate or "") in self.plates
        )

    def when_certain(self, moment: float, unusual: Mapping[str, Any] | None) -> float:
        """Get when it was certain that something is what the rule is about."""
        if unusual and self.config.only_unusual:
            return max(moment, float(unusual["time"]))

        return moment

    def follow(self, camera: CameraConfig, start: float) -> Follower:
        """Begin to follow an object that's in front of a camera since some time."""
        stays = self.config.stays

        if self.zones:
            return InZones(stays, self.zones)

        if self.area:
            return InAreas(stays, [self.area], start)

        if self.line:
            width, height = _get_size(camera)
            return Crossing(Line(self.line, width / height), self.config.direction)

        return Anywhere(stays, start)

    def moments_of(self, sighting: Sighting, camera: CameraConfig) -> list[float]:
        """Get when a stored object did what the rule is about, or when a sound began."""
        if self.config.sounds:
            is_meant = self.is_for(camera, sighting.label)
            return (
                [sighting.start]
                if is_meant and self.hours.cover(sighting.start)
                else []
            )

        moments, _ = self._go_after(sighting, camera)
        times = [time for time, _ in sighting.path]
        # The first two places are always noted, the others only after it has moved
        since = get_arrival(sighting.start, times[0], times[min(2, len(times) - 1)])
        return [
            self.when_certain(moment, sighting.unusual)
            for moment in moments
            if moment >= since and self.hours.cover(moment)
        ]

    def was_there(
        self, sighting: Sighting, camera: CameraConfig, start: float, end: float
    ) -> bool:
        """Tell whether a stored object did what the rule is about between two times,
        or was where it's about."""
        moments, times = self._go_after(sighting, camera)
        return any(start <= moment < end for moment in moments) or any(
            begin < end and finish >= start for begin, finish in times
        )

    def _go_after(
        self, sighting: Sighting, camera: CameraConfig
    ) -> tuple[list[float], list[tuple[float, float]]]:
        """Get the moments of a stored object, and the times when it was there."""
        if not self.is_for(camera, sighting.label) or not self.fits(
            sighting.name,
            sighting.plate,
            sighting.unusual is not None,
            sighting.is_stranger,
            sighting.looks,
        ):
            return [], []

        followers = [self.follow(camera, sighting.start)]

        if self.zones:
            zones = self.zones.intersection(sighting.zones, camera.zones)

            if not zones:
                return [], []

            # It was in there for sure, even if its path was only noted beside them
            areas = [_get_area(camera, zone) for zone in zones]
            followers = [
                InAreas(self.config.stays, areas, sighting.start),
                Anywhere(self.config.stays, sighting.start),
            ]

        for follower in followers:
            moments = [
                moment
                for time, place in sighting.path
                for moment in follower.move(time, place, ())
            ] + follower.leave(sighting.end)

            if moments:
                return moments, follower.times(sighting.end)

        return [], []


def get_arrival(start: float, noticed: float, moved: float) -> float:
    """Get from when on it's news what an object does.

    That's from the moment it comes into view. But something that doesn't move for a
    while then, like a parked car, was there before. It's only news once it moves.

    Args:
        start: When it was detected
        noticed: When its first place was noted
        moved: When it had moved
    """
    return start if moved - noticed <= ARRIVAL else moved


def get_timezone(config: FrigateConfig) -> tzinfo:
    """Get the time zone of the rules, which is the one that people live in."""
    for name in (config.messages.timezone, config.ui.timezone):
        try:
            if name:
                return ZoneInfo(get_normalized_tz_name(name))
        except ValueError:
            # the web app takes others as well
            pass

    try:
        return get_localzone()
    except (ValueError, ZoneInfoNotFoundError):
        return UTC


def _get_size(camera: CameraConfig) -> tuple[int, int]:
    """Get the size of the picture. It's only unknown while a camera is being set up."""
    return camera.detect.width or 16, camera.detect.height or 9


def _get_area(camera: CameraConfig, zone: str) -> Area:
    width, height = _get_size(camera)
    return [(x / width, y / height) for x, y in camera.zones[zone].contour.tolist()]


class Quiet:
    """Keeps a rule from telling too much."""

    def __init__(self, pause: float) -> None:
        self.pause = pause
        # when there was something to tell about each camera
        self.told: dict[str, deque[float]] = {}
        self.times: deque[float] = deque(maxlen=MOST_PER_HOUR)
        # whom nobody was told about since the last message, by camera
        self.missed: dict[str, set[str]] = {}

    def ask(self, camera: str, object_id: str, moment: float) -> int | None:
        """Ask whether there may be a message.

        Returns:
            How many others there have been since the last message about the camera, None
            if there may be no message yet
        """
        told = self.told.setdefault(camera, deque(maxlen=MOST_PER_HOUR))
        missed = self.missed.setdefault(camera, set())

        # some are only recognized after others who came later
        if any(abs(moment - other) < self.pause for other in told) or (
            len(self.times) == MOST_PER_HOUR and moment - self.times[0] < HOUR
        ):
            missed.add(object_id)
            return None

        told.append(moment)
        self.times.append(moment)
        more = len(missed - {object_id})
        missed.clear()
        return more


class Quiets:
    """Has a Quiet for everything that a rule is about.

    Each sound has its own one. A dog mustn't be the reason that nobody hears of a smoke
    alarm. It's the same with packages: that one was left mustn't be the reason that nobody
    hears of the thief.
    """

    def __init__(self, config: MessageRuleConfig) -> None:
        self.are_sounds = bool(config.sounds)
        self.pause = config.pause * MINUTE
        self.quiets: dict[str, Quiet] = {}

    def get(self, label: str) -> Quiet:
        """Get the one for an object or a sound."""
        key = label if self.are_sounds or label in PACKAGES else ""
        return self.quiets.setdefault(key, Quiet(self.pause))
