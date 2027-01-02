"""Applies the rules for messages to what the cameras see right now."""

import functools
import logging
import math
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import tzinfo
from typing import Concatenate, ParamSpec, Protocol

from frigate.camera.state import CameraState
from frigate.config import FrigateConfig
from frigate.config.messages import MessageRuleConfig
from frigate.const import REPLAY_CAMERA_PREFIX
from frigate.messages.findings import Absence, Finding
from frigate.messages.history import (
    find_nameless,
    get_cameras,
    load_sighting,
    was_anybody_there,
)
from frigate.messages.picture import Shot, load_picture, load_snapshot
from frigate.messages.rules import (
    DAY,
    HOUR,
    MINUTE,
    Follower,
    Quiets,
    Rule,
    Sighting,
    get_arrival,
    get_timezone,
)
from frigate.track.tracked_object import TrackedObject

logger = logging.getLogger(__name__)

P = ParamSpec("P")

# Who's just coming into view is often only half in the picture. So many seconds later,
# there's a better one
PICTURE_WAIT = 2.0
# but one that's older than this, in seconds, shows something else
PICTURE_AGE = 10.0

# seconds between two looks at the clock
CLOCK_INTERVAL = 5.0
# seconds between two notes that the cameras are watched, while a rule needs to know
NOTE_INTERVAL = 5 * MINUTE
# If Frigate wasn't running when a time ended, it's only told for so many seconds
STILL_NEWS = 12 * HOUR
# a camera without a picture for so many seconds has a problem
LONG_GAP = 60.0
# Who has left already may still be recognized. It's news if that was so many seconds ago,
# which is long enough for the next batch at Modal
LATE_NEWS = 3 * HOUR
# So many seconds after there's an event of a sound, it has the picture of its moment, see
# frigate.sounds.keeper
SOUND_PICTURE_WAIT = 5.0
# So many strangers are remembered. They may have been noticed before there's anything to
# tell about them
MAX_STRANGERS = 1000


class Teller(Protocol):
    """Tells people what the rules have found."""

    def tell(self, finding: Finding | Absence) -> None: ...

    def is_paused(self) -> bool:
        """Whether nobody wants to hear anything right now."""

    def get_watched(self) -> float | None:
        """Get until when the cameras were watched before Frigate was started."""

    def set_watched(self, moment: float) -> None:
        """Remember until when they were watched."""


class _LiveRule:
    """A rule and what has come of it until now."""

    def __init__(
        self, config: MessageRuleConfig, timezone: tzinfo, checked_until: float
    ) -> None:
        self.rule = Rule(config, timezone)
        self.config = config
        self.quiets = Quiets(config)
        # where it has seen somebody last of whom it has told, by camera and name: when that
        # was, and which object
        self.told: dict[tuple[str, str], tuple[float, str]] = {}
        # what somebody did before isn't news
        self.since = time.time()
        # when somebody was there last, for rules that tell about nobody
        self.seen = -math.inf
        self.checked_until = checked_until

    def note_told(
        self, camera: str, name: str | None, plate: str | None, moment: float, id: str
    ) -> None:
        """Remember whom it has told about, for as long as others may find them, too."""
        since = time.time() - DAY
        self.told = {who: last for who, last in self.told.items() if last[0] > since}
        self.told[camera, name or plate or id] = (moment, id)

    def was_told(
        self, camera: str, name: str | None, plate: str | None, moment: float, id: str
    ) -> bool:
        """Tell whether it's no news that somebody was there at a moment, as it has told
        about them since then, or about the same object."""
        last, other = self.told.get((camera, name or plate or id), (0.0, ""))
        # they may have got their name since then
        return moment <= last or any(id == told for _, told in self.told.values())


@dataclass
class _Follow:
    """How far a rule has followed an object."""

    live: _LiveRule
    # None if the rule isn't about such objects
    follower: Follower | None
    # how many of the noted places it knows
    places: int = 0
    # when the object did what the rule is about, while it isn't certain yet that it's
    # the right one
    moments: list[float] = field(default_factory=list)
    is_told: bool = False

    @property
    def is_open(self) -> bool:
        """Whether there can be news although the object doesn't move."""
        return (
            self.follower is not None
            and not self.is_told
            and bool(self.live.config.stays or self.live.config.nobody or self.moments)
        )


@dataclass
class _Watched:
    """An object in front of a camera."""

    state: CameraState
    obj: TrackedObject
    # what it did before isn't news
    since: float
    follows: dict[str, _Follow] = field(default_factory=dict)


@dataclass
class _Waiting:
    """A message that waits for a good picture."""

    finding: Finding
    watched: _Watched
    until: float
    # what there was at first
    shot: Shot | None


@dataclass
class _Heard:
    """A message about a sound that waits for the picture of its moment."""

    finding: Finding
    until: float


def _survives(
    method: Callable[Concatenate["Watcher", P], None],
) -> Callable[Concatenate["Watcher", P], None]:
    """Go on if something's wrong with a rule. Everything else about the objects is
    handled in the same thread."""

    @functools.wraps(method)
    def wrapper(self: "Watcher", *args: P.args, **kwargs: P.kwargs) -> None:
        try:
            method(self, *args, **kwargs)
        except Exception:
            # this may happen for every picture of a camera
            if time.monotonic() - self.last_error > MINUTE:
                self.last_error = time.monotonic()
                logger.exception("Unable to apply the rules for messages")

    return wrapper


class Watcher:
    """Finds out what people want to know. It belongs to the thread that handles the
    objects, so nothing in here can be used by others."""

    def __init__(self, get_config: Callable[[], FrigateConfig], teller: Teller) -> None:
        self.get_config = get_config
        self.teller = teller
        self.config: FrigateConfig | None = None
        self.rules: list[_LiveRule] = []
        # by camera and id
        self.objects: defaultdict[str, dict[str, _Watched]] = defaultdict(dict)
        # the objects that are nobody with a name for sure, the last one at the end
        self.strangers: dict[str, None] = {}
        self.waiting: list[_Waiting] = []
        self.heard: list[_Heard] = []

        self.started = time.time()
        # until when the cameras were watched before
        self.watched_until = teller.get_watched()
        self.next_look = self.next_note = 0.0
        self.last_error = -math.inf
        # when each camera had its last picture, and when it had none for a long time
        self.last_pictures: dict[str, float] = {}
        self.gaps: defaultdict[str, deque[tuple[float, float]]] = defaultdict(
            lambda: deque(maxlen=100)
        )

    # Called by the thread that handles the objects

    @_survives
    def check(self, state: CameraState, obj: TrackedObject) -> None:
        """Look at an object that has moved or changed."""
        self._refresh()

        if self.rules and _counts(obj):
            self._follow(self._get_watched(state, obj))

    @_survives
    def leave(self, state: CameraState, obj: TrackedObject) -> None:
        """Look at an object for the last time."""
        self._refresh()

        try:
            if self.rules and _counts(obj):
                watched = self._get_watched(state, obj)
                self._follow(watched, is_gone=True)
                self._send_waiting(watched)
        finally:
            self.objects[state.name].pop(obj.obj_data["id"], None)

    def meet_stranger(self, id: str, is_stranger: bool) -> None:
        """Note that somebody is nobody with a name for sure, or that this was wrong."""
        self.strangers.pop(id, None)

        if is_stranger:
            self.strangers[id] = None

            if len(self.strangers) > MAX_STRANGERS:
                del self.strangers[next(iter(self.strangers))]

            # whoever is still there is noticed with the next picture
            self.recognize(id)

    @_survives
    def recognize(self, id: str) -> None:
        """Look at somebody again of whom it has only turned out who it is, that it's a
        stranger, or what they look like, after they had left."""
        self._refresh()
        # the others have been applied already, whoever it was
        rules = [
            live
            for live in self.rules
            if live.rule.names or live.config.strangers or live.config.looks
        ]
        sighting = load_sighting(self.get_config(), id) if rules else None

        if sighting is None:
            return

        sighting = sighting._replace(is_stranger=id in self.strangers)

        for live in rules:
            self._tell_late(live, sighting)

    @_survives
    def find(self, id: str) -> None:
        """Look at something that was only found in recordings."""
        self._refresh()
        sighting = load_sighting(self.get_config(), id) if self.rules else None

        if sighting is None:
            return

        for live in self.rules:
            self._tell_late(live, sighting)

    @_survives
    def hear(self, camera: str, label: str, id: str, moment: float) -> None:
        """Look at a sound.

        Args:
            camera: Where it could be heard
            label: What it was
            id: Its event
            moment: When it began, which may have been a while ago
        """
        self._refresh()
        camera_config = self.get_config().cameras.get(camera)

        if camera_config is None or self.teller.is_paused():
            return

        for live in self.rules:
            if (
                not live.config.sounds
                or not live.rule.is_for(camera_config, label)
                or not live.rule.hours.cover(moment)
                or moment <= max(live.since, time.time() - LATE_NEWS)
            ):
                continue

            more = live.quiets.get(label).ask(camera, id, moment)

            if more is not None:
                finding = Finding(
                    rule=live.config,
                    camera=camera,
                    object_id=id,
                    label=label,
                    name=None,
                    plate=None,
                    time=moment,
                    more=more,
                )
                until = time.monotonic() + SOUND_PICTURE_WAIT
                self.heard.append(_Heard(finding, until))

    @_survives
    def watch(self, state: CameraState, now: float) -> None:
        """Go on with the objects of a camera after each picture."""
        camera = self.get_config().cameras.get(state.name)

        if camera is None or not camera.detect.enabled:
            return

        last = self.last_pictures.get(state.name, self.started)
        self.last_pictures[state.name] = now

        if now - last > LONG_GAP:
            self.gaps[state.name].append((last, now))

        for watched in self.objects[state.name].values():
            if any(follow.is_open for follow in watched.follows.values()):
                self._follow(watched)

    @_survives
    def tick(self) -> None:
        """Do what's due. That's called at least once a second, even if there are no
        pictures."""
        if self.waiting:
            self._send_waiting()

        if self.heard:
            self._send_heard()

        if time.monotonic() >= self.next_look:
            self.next_look = time.monotonic() + CLOCK_INTERVAL
            self._refresh()
            self._check_times([live for live in self.rules if live.config.nobody])

    @_survives
    def finish(self) -> None:
        """Send the messages that still wait for a better picture."""
        for one in self.waiting:
            self.teller.tell(replace(one.finding, shot=_choose_shot(one)))

        self.waiting = []
        self._send_heard(is_last_chance=True)

    # Following objects

    def _refresh(self) -> None:
        """Use the current settings. What rules know stays, unless they've changed."""
        config = self.get_config()

        if config is self.config:
            return

        is_start, self.config = self.config is None, config
        timezone = get_timezone(config)
        known = {live.config.name: live for live in self.rules}
        now = time.time()
        # a time may have ended while Frigate was restarted
        checked_until = (
            max(self.watched_until, now - STILL_NEWS)
            if is_start and self.watched_until
            else now
        )
        self.rules = []

        for rule in config.messages.rules:
            if not rule.enabled:
                continue

            live = known.get(rule.name)

            if (
                live is None
                or live.config != rule
                or live.rule.hours.timezone != timezone
            ):
                live = _LiveRule(rule, timezone, checked_until)

            self.rules.append(live)

        for camera in self.objects.keys() - config.cameras.keys():
            del self.objects[camera]

    def _get_watched(self, state: CameraState, obj: TrackedObject) -> _Watched:
        objects = self.objects[state.name]
        id = obj.obj_data["id"]

        if id not in objects:
            start, now = obj.obj_data["start_time"], obj.obj_data["frame_time"]
            since = get_arrival(start, obj.path_data[0][1], now)
            objects[id] = _Watched(state, obj, since)

        return objects[id]

    def _follow(self, watched: _Watched, is_gone: bool = False) -> None:
        """Apply all rules to what an object has done since the last time."""
        obj = watched.obj

        for live in self.rules:
            name = live.config.name
            follow = watched.follows.get(name)

            if follow is None or follow.live is not live:
                camera = obj.camera_config
                follower = (
                    live.rule.follow(camera, obj.obj_data["start_time"])
                    if live.rule.is_for(camera, obj.obj_data["label"])
                    else None
                )
                follow = watched.follows[name] = _Follow(live, follower)

            if follow.follower is not None and not follow.is_told:
                self._go_on(watched, follow, follow.follower, is_gone)

    def _go_on(
        self, watched: _Watched, follow: _Follow, follower: Follower, is_gone: bool
    ) -> None:
        obj, live = watched.obj, follow.live
        zones = obj.current_zones
        # it may be out of view already, but that's only certain a while later
        last_seen = obj.obj_data["frame_time"]
        moments = [
            moment
            for place, time in obj.path_data[follow.places :]
            for moment in follower.move(time, place, zones)
        ]
        follow.places = len(obj.path_data)
        moments += (
            follower.leave(last_seen) if is_gone else follower.wait(last_seen, zones)
        )

        follow.moments += [
            moment
            for moment in moments
            if moment > live.since
            and moment >= watched.since
            and live.rule.hours.cover(moment)
        ]
        name = _get_name(obj, "sub_label")
        plate = _get_name(obj, "recognized_license_plate")

        is_stranger = obj.obj_data["id"] in self.strangers

        if not live.rule.fits(name, plate, obj.unusual is not None, is_stranger):
            return

        # those that aren't told are over, so it takes something new after that
        moments, follow.moments = follow.moments, []

        if live.config.nobody:
            if follower.is_there(last_seen):
                moments.append(last_seen)

            live.seen = max([live.seen, *moments])
        elif not self.teller.is_paused():
            for moment in moments:
                if not follow.is_told:
                    self._ask(watched, follow, moment)

    def _ask(self, watched: _Watched, follow: _Follow, moment: float) -> None:
        """Tell about an object, unless somebody has just been told about others."""
        obj, live = watched.obj, follow.live
        moment = live.rule.when_certain(moment, obj.unusual)
        camera, id = watched.state.name, obj.obj_data["id"]
        label = obj.obj_data["label"]
        more = live.quiets.get(label).ask(camera, id, moment)

        if more is None:
            return

        name = _get_name(obj, "sub_label")
        plate = _get_name(obj, "recognized_license_plate")
        follow.is_told = True
        live.note_told(camera, name, plate, moment, id)
        finding = Finding(
            rule=live.config,
            camera=camera,
            object_id=id,
            label=label,
            name=name,
            plate=plate,
            time=moment,
            zones=tuple(obj.current_zones),
            unusual=obj.unusual,
            more=more,
        )

        if live.config.picture:
            until = time.monotonic() + PICTURE_WAIT
            self.waiting.append(
                _Waiting(finding, watched, until, _get_shot_of_now(watched))
            )
        else:
            self.teller.tell(finding)

    def _tell_late(self, live: _LiveRule, sighting: Sighting) -> None:
        """Apply a rule to somebody who was recognized after they had left."""
        camera = self.get_config().cameras[sighting.camera]
        since = max(live.since, time.time() - LATE_NEWS)
        who = (sighting.camera, sighting.name, sighting.plate)
        moments = [
            moment
            for moment in live.rule.moments_of(sighting, camera)
            # that they were there before isn't news
            if moment > since and not live.was_told(*who, moment, sighting.id)
        ]

        if live.config.nobody:
            live.seen = max([live.seen, *moments])
        elif moments and not self.teller.is_paused():
            quiet = live.quiets.get(sighting.label)
            more = quiet.ask(sighting.camera, sighting.id, moments[0])

            if more is not None:
                live.note_told(*who, moments[0], sighting.id)
                self.teller.tell(
                    Finding(
                        rule=live.config,
                        camera=sighting.camera,
                        object_id=sighting.id,
                        label=sighting.label,
                        name=sighting.name,
                        plate=sighting.plate,
                        time=moments[0],
                        zones=tuple(sighting.zones),
                        unusual=sighting.unusual,
                        looks=sighting.looks,
                        more=more,
                        picture=load_picture(sighting.id)
                        if live.config.picture
                        else None,
                    )
                )

    # Pictures

    def _send_waiting(self, last_chance: _Watched | None = None) -> None:
        """Send the messages that have waited for long enough, and the ones about an
        object that's just leaving."""
        now = time.monotonic()
        waiting, self.waiting = self.waiting, []

        for one in waiting:
            if one.until <= now or one.watched is last_chance:
                self.teller.tell(replace(one.finding, shot=_choose_shot(one)))
            else:
                self.waiting.append(one)

    def _send_heard(self, is_last_chance: bool = False) -> None:
        """Send the messages about sounds that have waited for long enough."""
        now = time.monotonic()
        heard, self.heard = self.heard, []

        for one in heard:
            if one.until <= now or is_last_chance:
                finding = one.finding
                picture = (
                    load_snapshot(finding.camera, finding.object_id)
                    if finding.rule.picture
                    else None
                )
                self.teller.tell(replace(finding, picture=picture))
            else:
                self.heard.append(one)

    # Rules that tell about nobody

    def _check_times(self, rules: list[_LiveRule]) -> None:
        """Find out whether somebody should have come by now."""
        assert self.config is not None
        now = time.time()
        has_ended = False

        for live in rules:
            times = list(live.rule.hours.between(live.checked_until, now))
            live.checked_until = now

            for start, end in times:
                has_ended = True

                if (
                    live.seen < start
                    and not self.teller.is_paused()
                    and not self._was_there_before(live, start, end)
                ):
                    gap = self._get_gap(live, start, end)
                    nameless = find_nameless(self.config, live.rule, start, end)
                    self.teller.tell(Absence(live.config, start, end, gap, nameless))

        if rules and (has_ended or time.monotonic() >= self.next_note):
            self.next_note = time.monotonic() + NOTE_INTERVAL
            self.teller.set_watched(now)

    def _was_there_before(self, live: _LiveRule, start: float, end: float) -> bool:
        """Look for somebody who was there before the rule was followed."""
        assert self.config is not None
        times = [(start, min(end, live.since))]

        if self.watched_until is not None:
            # Nobody can tell what happened in between. After a power cut, objects even
            # have no end until Frigate is running again
            times = [
                (start, min(end, live.since, self.watched_until + NOTE_INTERVAL)),
                (max(start, self.started + MINUTE), min(end, live.since)),
            ]

        return any(
            begin < finish and was_anybody_there(self.config, live.rule, begin, finish)
            for begin, finish in times
        )

    def _get_gap(self, live: _LiveRule, start: float, end: float) -> float:
        """Get for how long one of the cameras didn't work between two times."""
        assert self.config is not None
        longest = 0.0
        before = [(self.watched_until, self.started)] if self.watched_until else []

        for camera in get_cameras(self.config, live.rule):
            if not live.config.cameras and camera not in self.last_pictures:
                # it isn't in use at all
                continue

            last = self.last_pictures.get(camera, self.started)
            gap = sum(
                max(0.0, min(stop, end) - max(begin, start))
                for begin, stop in [*before, *self.gaps[camera], (last, end)]
                if stop - begin > LONG_GAP
            )
            longest = max(longest, gap)

        return longest


def _counts(obj: TrackedObject) -> bool:
    """Whether an object is one that others would hear about."""
    return (
        not obj.false_positive
        and obj.obj_data["position_changes"] > 0
        and bool(obj.path_data)
        and not str(obj.camera_config.name).startswith(REPLAY_CAMERA_PREFIX)
    )


def _get_name(obj: TrackedObject, key: str) -> str | None:
    """Get a name that was recognized. It comes with how certain that is."""
    found = obj.obj_data.get(key)
    return found[0] if found else None


def _get_shot_of_now(watched: _Watched) -> Shot | None:
    """Get the newest picture with an object in it. The object may be somewhere else by
    now."""
    state = watched.state
    frame, place = (
        state.newest_frame,
        state.newest_places.get(watched.obj.obj_data["id"]),
    )
    return None if frame is None or place is None else Shot(frame, place[1])


def _choose_shot(waiting: _Waiting) -> Shot | None:
    """Choose the picture that shows best what has happened."""
    obj = waiting.watched.obj
    best = obj.thumbnail_data

    if best and best["frame_time"] > waiting.finding.time - PICTURE_AGE:
        cached = obj.frame_cache.get(best["frame_time"])

        if cached is not None:
            return Shot(cached["frame"], best["box"])

    is_gone = "end_time" in obj.obj_data
    return waiting.shot if is_gone else _get_shot_of_now(waiting.watched)
