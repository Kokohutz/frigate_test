"""Finds out what's unusual about the objects in front of the cameras, and remembers
what usually happens there when Frigate is restarted.

What the database knows about the last weeks counts as well. So this works right away
on a server that has been running for a while.
"""

import copy
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterable
from multiprocessing.synchronize import Event as MpEvent
from typing import Any, NamedTuple, cast

import numpy as np
from peewee import PeeweeException, fn

from frigate.config import CameraConfig, FrigateConfig
from frigate.const import CONFIG_DIR, REPLAY_CAMERA_PREFIX
from frigate.habits.habits import (
    CELLS,
    DAYS,
    HOURS,
    MIN_DAYS,
    REASONS,
    STAYS,
    Accepted,
    Day,
    Finding,
    Habit,
    Habits,
    Path,
    Reason,
    day_and_hour,
)
from frigate.models import Event
from frigate.track.tracked_object import TrackedObject

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join(CONFIG_DIR, "habits.npz")
# goes up when an older version can't read the file anymore
VERSION = 1

HOUR = 60 * 60
DAY = HOURS * HOUR
# seconds between two looks for cameras that are new or were switched on
CHECK_INTERVAL = 10.0
SAVE_INTERVAL = 1.0 * HOUR
# After so many objects from the database it takes a break, that long for each second
# it worked. Others need the CPU, too, and this isn't urgent
AT_ONCE = 50
BREAK = 2.0


class Visit(NamedTuple):
    """What an object did in front of a camera."""

    kind: str
    start: float
    end: float
    path: Path


class HabitKeeper(threading.Thread):
    """Knows what's usual in front of each camera."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        stop_event: MpEvent | threading.Event,
        path: str | None = None,
    ) -> None:
        """Prepare it.

        Args:
            get_config: Gets the current configuration
            stop_event: Is set when Frigate stops
            path: The file that it remembers everything in
        """
        super().__init__(name="habit_keeper")
        self.get_config = get_config
        self.stop_event = stop_event
        self.path = path or STATE_FILE
        self.saving = threading.Lock()
        # guards everything below, as the objects, the API and this thread all need it
        self.lock = threading.Lock()
        self.habits = Habits()
        # the cameras that it knows all about, so that it can judge
        self.ready: set[str] = set()
        # until when it knows about the others
        self.known_until: dict[str, float] = {}
        # who left while it was still reading about a camera
        self.waiting: dict[str, list[Visit]] = {}
        # the last hour in which each camera was watched
        self.watched: dict[str, int] = {}

    def run(self) -> None:
        self._load()
        saved_at = time.monotonic()

        while not self.stop_event.is_set():
            self.catch_up()

            if time.monotonic() - saved_at > SAVE_INTERVAL:
                self.save()
                saved_at = time.monotonic()

            self.stop_event.wait(CHECK_INTERVAL)

    def finish(self) -> None:
        """Remember everything, once nothing new comes in anymore."""
        self.join()
        self.save()

    def watch(self, camera: str, time: float) -> None:
        """Note that objects would be seen in front of a camera at that time."""
        hour = int(time // HOUR)

        if self.watched.get(camera) == hour:
            return

        config = self.get_config().cameras.get(camera)

        if config is None or not config.detect.enabled:
            return

        with self.lock:
            if camera in self.ready:
                self.habits.watch(camera, config.objects.track, time)
                self.watched[camera] = hour

    def check(self, obj: TrackedObject, now: float) -> None:
        """Find out whether something's unusual about an object that is there, and note
        that with the object. Who was recognized isn't unusual.

        Args:
            obj: The object
            now: When it was seen last
        """
        camera = obj.camera_config

        if not is_on(camera) or self._has_name(obj):
            obj.unusual = None
        elif obj.unusual is None and _counts(obj):
            obj.unusual = self._judge(camera, _get_visit(obj, now))

    def learn(self, obj: TrackedObject) -> None:
        """Learn from an object that has left."""
        camera = obj.camera_config

        if is_on(camera) and not self._has_name(obj) and _counts(obj):
            self._learn(camera, _get_visit(obj, obj.obj_data["end_time"]))

    def look_back(self, camera: CameraConfig, visit: Visit) -> dict[str, Any] | None:
        """Find out what was unusual about an object that nobody had noticed until now,
        and learn from it.

        Args:
            camera: The camera's settings
            visit: What the object did

        Returns:
            What was unusual, None if nothing was or if that can't be told
        """
        if not is_on(camera):
            return None

        unusual = self._judge(camera, visit)
        self._learn(camera, visit)
        return unusual

    def _judge(self, camera: CameraConfig, visit: Visit) -> dict[str, Any] | None:
        name = str(camera.name)

        with self.lock:
            if name not in self.ready:
                return None

            finding = self.habits.judge(name, *visit, _is_fixed(camera))

        return describe(finding) if finding else None

    def _learn(self, camera: CameraConfig, visit: Visit) -> None:
        name = str(camera.name)

        with self.lock:
            if name in self.ready:
                self.habits.learn(name, *visit, _is_fixed(camera))
            else:
                self.waiting.setdefault(name, []).append(visit)

    def _has_name(self, obj: TrackedObject) -> bool:
        name, *_ = obj.obj_data.get("sub_label") or (None,)
        return self.is_name(name)

    def is_name(self, sub_label: str | None) -> bool:
        """Whether that tells who it is, and not just what it wears or carries."""
        return bool(sub_label) and sub_label not in self.get_config().all_attributes

    def can_tell(self, camera: str, kind: str, now: float) -> bool:
        """Whether it has seen enough to know what's usual at that time."""
        day, hour = day_and_hour(now)

        with self.lock:
            habit = self.habits.habits.get((camera, kind))
            return (
                camera in self.ready
                and habit is not None
                and int(habit.before(day).watched[hour]) >= MIN_DAYS
            )

    def describe(self, camera: CameraConfig) -> dict[str, Any]:
        """Tell what's usual in front of a camera.

        Returns:
            For each kind of objects, on how many days they would have been and were
            seen at each hour in UTC, and what users have called normal until when
        """
        name = str(camera.name)
        day, _ = day_and_hour(time.time())
        kinds = {}

        with self.lock:
            for kind in camera.objects.track:
                habit = self.habits.habits.get((name, kind)) or Habit()
                usual = habit.before(day)
                kinds[kind] = {
                    "watched": usual.watched.tolist(),
                    "seen": usual.hours.tolist(),
                    "accepted": [
                        {
                            "id": one.id,
                            "reason": one.reason.value,
                            "until": one.time + DAYS * DAY,
                        }
                        for one in habit.accepted.values()
                    ],
                }

            return {
                "enabled": is_on(camera),
                "ready": name in self.ready,
                "days_needed": MIN_DAYS,
                "objects": kinds,
            }

    def accept(self, camera: str, kind: str, accepted: Accepted) -> None:
        """Take an object for normal, because a user said so."""
        with self.lock:
            self.habits.of(camera, kind).accept(accepted)

        self.save()

    def take_back(self, id: str) -> bool:
        """Don't take an object for normal anymore. Returns whether it was."""
        with self.lock:
            is_known = any(
                # it's only in one of them
                habit.take_back(id)
                for habit in self.habits.habits.values()
            )

        self.save()
        return is_known

    def accepted_ids(self) -> set[str]:
        """Get the objects that users have called normal."""
        with self.lock:
            return {
                id for habit in self.habits.habits.values() for id in habit.accepted
            }

    def start_anew(self, camera: str) -> None:
        """Forget what's usual in front of a camera, and learn it again from now on."""
        with self.lock:
            self._forget(camera)
            self.known_until[camera] = time.time()

        self.save()

    def remove(self, camera: str) -> None:
        """Forget a camera that was deleted."""
        with self.lock:
            self._forget(camera)
            self.known_until.pop(camera, None)
            self.ready.discard(camera)

        self.save()

    def _forget(self, camera: str) -> None:
        for name, kind in list(self.habits.habits):
            if name == camera:
                del self.habits.habits[name, kind]

        self.watched.pop(camera, None)
        self.waiting.pop(camera, None)

    def catch_up(self) -> None:
        """Read about the cameras that aren't known yet."""
        cameras = {
            name: camera
            for name, camera in self.get_config().cameras.items()
            if is_on(camera)
        }

        with self.lock:
            now = time.time()
            self.known_until.update(dict.fromkeys(self.ready, now))
            # some were switched off
            self.ready.intersection_update(cameras)
            new = [name for name in cameras if name not in self.ready]

        for name in new:
            if self.stop_event.is_set():
                return

            self._get_to_know(cameras[name])

    def _get_to_know(self, camera: CameraConfig) -> None:
        name = str(camera.name)

        with self.lock:
            known_until = self.known_until.get(name, 0.0)
            habits = Habits()
            habits.habits = {
                (one, kind): copy.deepcopy(habit)
                for (one, kind), habit in self.habits.habits.items()
                if one == name
            }

        try:
            if not self._read(camera, habits, known_until):
                return
        except PeeweeException as e:
            # then it learns from now on
            logger.error("Can't read what usually happens at %s: %s", name, e)

        with self.lock:
            if self.known_until.get(name, 0.0) == known_until:
                for key, habit in habits.habits.items():
                    # users may have changed that in the meantime
                    habit.accepted = self.habits.of(*key).accepted
                    self.habits.habits[key] = habit

            for visit in self.waiting.pop(name, []):
                self.habits.learn(name, *visit, _is_fixed(camera))

            self.ready.add(name)

    def _read(self, camera: CameraConfig, habits: Habits, known_until: float) -> bool:
        """Learn from what the database has about a camera.

        Args:
            camera: The camera's settings
            habits: What's known already
            known_until: Until when

        Returns:
            Whether it has read everything, as Frigate may stop before that
        """
        name = str(camera.name)
        now = time.time()
        # From before that, some objects are missing
        since = {
            kind: max(known_until, now - DAY * min(DAYS, days_kept(camera, kind)))
            for kind in camera.objects.track
        }
        start = min(since.values(), default=now)

        # What happened during a restart doesn't matter. Otherwise, the database has to
        # tell when Frigate was running
        if now - known_until > DAY:
            _note_times(name, habits, since, now)

        ids = _find_objects(name, start)

        for index in range(0, len(ids), AT_ONCE):
            began = time.monotonic()

            for event in _load_objects(ids[index : index + AT_ONCE]):
                path = event["data"].get("path_data")

                if (
                    path
                    and event["data"].get("type") == "object"
                    and event["end_time"] > since.get(event["label"], now)
                    and not self.is_name(event["sub_label"])
                ):
                    habits.learn(
                        name,
                        event["label"],
                        event["start_time"],
                        event["end_time"],
                        path,
                        _is_fixed(camera),
                    )

            if self.stop_event.wait(BREAK * (time.monotonic() - began)):
                return False

        if ids:
            logger.info(
                f"Learned what usually happens at {name} from {len(ids)} objects"
            )

        return True

    def save(self) -> None:
        """Remember everything in the file."""
        with self.saving:
            with self.lock:
                now = time.time()
                known_until = self.known_until | dict.fromkeys(self.ready, now)
                arrays = _pack(self.habits, known_until)

            new_file = f"{self.path}.new"

            try:
                # it tells when people are at home, so nobody else has to read it
                handle = os.open(new_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)

                with open(handle, "wb") as file:
                    np.savez_compressed(file, **arrays)  # type: ignore[arg-type]

                os.replace(new_file, self.path)
            except OSError as e:
                logger.error("Can't remember what usually happens: %s", e)

    def _load(self) -> None:
        try:
            with np.load(self.path, allow_pickle=False) as arrays:
                habits, known_until = _unpack(arrays)
        except FileNotFoundError:
            return
        except Exception as e:
            # A damaged file can lead to all kinds of errors, and none of them may keep
            # it from learning. The database has most of it, too
            logger.warning("Can't read what usually happens: %s", type(e).__name__)
            return

        cameras = self.get_config().cameras

        with self.lock:
            self.known_until = {
                name: time for name, time in known_until.items() if name in cameras
            }
            self.habits.habits = {
                (name, kind): habit
                for (name, kind), habit in habits.habits.items()
                if name in cameras
            }


def is_on(camera: CameraConfig) -> bool:
    """Whether to point out what's unusual in front of a camera."""
    return camera.review.unusual.enabled and not str(camera.name).startswith(
        REPLAY_CAMERA_PREFIX
    )


def describe(finding: Finding) -> dict[str, Any]:
    """Get what's unusual about an object the way it's published and saved."""
    return {**finding._asdict(), "reason": finding.reason.value}


def tell(unusual: dict[str, Any]) -> str:
    """Say in a sentence what's unusual about something in a review item."""
    name = unusual["label"].replace("_", " ")
    something = f"{'an' if name[0] in 'aeiou' else 'a'} {name}"

    match Reason(unusual["reason"]):
        case Reason.kind:
            return f"There's hardly ever {something} here"
        case Reason.time:
            return f"There's hardly ever {something} here at this time"
        case Reason.place:
            return f"There's hardly ever {something} at this spot"
        case Reason.stay:
            return f"{something.capitalize()} was there for much longer than usual"


def days_kept(camera: CameraConfig, kind: str) -> float:
    """Get for how many days all objects of a kind are kept in the database."""
    days = 0.0

    if camera.snapshots.enabled:
        retain = camera.snapshots.retain
        days = float(retain.objects.get(kind, retain.default))

    if camera.record.enabled:
        record = camera.record
        clips = min(record.effective_alert_days, record.effective_detection_days)
        days = max(days, float(clips))

    return days


def _note_times(
    camera: str, habits: Habits, since: dict[str, float], now: float
) -> None:
    """Note when objects would have been seen in front of a camera.

    That's on all days with objects in front of any camera, as it might have been quiet
    at this one. A kind may have been added to the settings lately, so it counts from
    the first one on.
    """
    start = min(since.values(), default=now)
    days = {
        int(row["time"] // DAY)
        for row in _rows(
            Event.select(fn.MIN(Event.start_time).alias("time"))
            .where(Event.start_time > start)
            .group_by((Event.start_time / DAY).cast("INTEGER"))
        )
    }
    first = _rows(
        Event.select(Event.label, fn.MIN(Event.start_time).alias("time"))
        .where(Event.camera == camera, Event.start_time > start)
        .group_by(Event.label)
    )

    for row in first:
        if row["label"] in since:
            begin = max(since[row["label"]], row["time"])

            for hour in range(int(begin // HOUR), int(now // HOUR) + 1):
                if hour // HOURS in days:
                    habits.watch(camera, [row["label"]], hour * HOUR)


def _find_objects(camera: str, start: float) -> list[str]:
    """Find the objects that have left since some time, in the order they came."""
    return [
        row["id"]
        for row in _rows(
            Event.select(Event.id)
            .where(
                Event.camera == camera,
                # hardly any stays longer than a day
                Event.start_time > start - DAY,
                Event.end_time > start,
            )
            .order_by(Event.start_time)
        )
    ]


def _load_objects(ids: list[str]) -> Iterable[dict[str, Any]]:
    return _rows(
        Event.select(
            Event.label, Event.sub_label, Event.start_time, Event.end_time, Event.data
        )
        .where(Event.id << ids)
        .order_by(Event.start_time)
    )


def _rows(query: Any) -> Iterable[dict[str, Any]]:
    return cast(Iterable[dict[str, Any]], query.dicts())


def _is_fixed(camera: CameraConfig) -> bool:
    autotracking = camera.onvif.autotracking
    return not (autotracking.enabled or autotracking.enabled_in_config)


def _counts(obj: TrackedObject) -> bool:
    """Whether an object is one that others would hear about."""
    return (
        not obj.false_positive
        and obj.obj_data["position_changes"] > 0
        and (obj.max_severity is not None or obj.has_snapshot)
        and bool(obj.path_data)
    )


def _get_visit(obj: TrackedObject, end: float) -> Visit:
    return Visit(obj.obj_data["label"], obj.obj_data["start_time"], end, obj.path_data)


def _pack(habits: Habits, known_until: dict[str, float]) -> dict[str, np.ndarray]:
    days = [
        (number, day)
        for habit in habits.habits.values()
        for number, day in habit.days.items()
    ]
    cells = [day.cells for _, day in days if day.cells is not None]
    names = {
        "version": VERSION,
        "known_until": known_until,
        "habits": [
            {
                "camera": camera,
                "kind": kind,
                "days": len(habit.days),
                "accepted": list(habit.accepted.values()),
            }
            for (camera, kind), habit in habits.habits.items()
        ],
    }
    return {
        "names": np.frombuffer(json.dumps(names).encode(), np.uint8),
        "days": np.array([number for number, _ in days], np.int64),
        "watched": _stack([day.watched for _, day in days], HOURS, np.bool_),
        "has_cells": np.array([day.cells is not None for _, day in days], np.bool_),
        "cells": _stack(cells, CELLS // 8, np.uint8),
        "stays": _stack([day.stays for _, day in days], STAYS, np.uint16),
        "tried": np.array([day.tried for _, day in days], np.int64),
        "odd": _stack([day.odd for _, day in days], len(REASONS), np.uint16),
    }


def _stack(rows: list[np.ndarray], width: int, kind: Any) -> np.ndarray:
    return np.stack(rows) if rows else np.zeros((0, width), kind)


def _unpack(arrays: Any) -> tuple[Habits, dict[str, float]]:
    names = json.loads(arrays["names"].tobytes())

    if names["version"] != VERSION:
        raise ValueError("From another version")

    cells = iter(arrays["cells"].reshape(-1, CELLS // 8))
    days = iter(
        [
            (
                number,
                Day(watched, next(cells) if has_cells else None, stays, tried, odd),
            )
            for number, watched, has_cells, stays, tried, odd in zip(
                arrays["days"].tolist(),
                arrays["watched"].reshape(-1, HOURS),
                arrays["has_cells"],
                arrays["stays"].reshape(-1, STAYS),
                arrays["tried"].tolist(),
                arrays["odd"].reshape(-1, len(REASONS)),
                strict=True,
            )
        ]
    )
    habits = Habits()

    for one in names["habits"]:
        habit = habits.of(one["camera"], one["kind"])
        habit.days = dict(next(days) for _ in range(one["days"]))
        habit.accepted = {
            id: Accepted(id, Reason(reason), time, stay, path)
            for id, reason, time, stay, path in one["accepted"]
        }

    return habits, names["known_until"]
