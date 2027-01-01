"""Lets others listen to recordings, and takes in what they have heard."""

import logging
import random
import string
import threading
import time
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, cast

from frigate.config import CameraConfig, FrigateConfig
from frigate.models import Recordings
from frigate.sounds import worklist
from frigate.sounds.answers import HeardBody
from frigate.sounds.keeper import HeardSound
from frigate.sounds.kinds import KINDS, get_limit, get_score
from frigate.sounds.model import get_sound_model
from frigate.sounds.package import Wanted, pack
from frigate.sounds.report import NamedSound
from frigate.sounds.track import read_sound
from frigate.sounds.worklist import Scope
from frigate.util.mp4 import UnreadableMovie

logger = logging.getLogger(__name__)

# seconds after which a device that has said nothing has probably left
MAX_TIME = 120.0
# it takes a break of so many seconds at most between two packages
MAX_BREAK = 30.0
# so many recordings are in one package
MAX_RECORDINGS = 6
# seconds that somebody waits at most, while there are only recordings that are gone
MAX_SEARCH = 2.0
# counting takes a while if there are many
COUNT_AGE = 20.0


class Reason(StrEnum):
    """Why somebody gets nothing to do."""

    OFF = "off"
    DONE = "done"


@dataclass
class _Job:
    """What a device listens to at the moment."""

    worker: str
    recordings: list[Wanted]
    until: float


Keep = Callable[[list[HeardSound]], None]


class SoundRecognizer:
    """Keeps track of who listens to what."""

    def __init__(self, keep: Keep) -> None:
        """Set up without any work.

        Args:
            keep: Called with everything that was recognized
        """
        self.keep = keep
        self.lock = threading.Lock()
        self.jobs: dict[str, _Job] = {}
        # when each device has got something or has told what it has heard
        self.helpers: dict[str, float] = {}
        # those that are being read at the moment
        self.reserved: set[str] = set()
        # those that are given away for longer
        self.lent: set[str] = set()
        self.waiting = 0
        self.counted_at = 0.0

    def hand_out(
        self, config: FrigateConfig, worker_id: str, is_brief: bool = False
    ) -> bytes | Reason:
        """Give somebody the sound of a few recordings.

        Args:
            config: The whole config
            worker_id: Who wants to listen to them, one package at a time
            is_brief: Whether it has only time for what matters the most

        Returns:
            What frigate.sounds.package makes of them, or why there's nothing to do
        """
        with self.lock:
            # somebody who asks again has given up on the one before
            self._drop_jobs(worker_id)

        cameras = get_cameras(config)

        if not cameras or get_sound_model() is None:
            self.let_go(worker_id)
            return Reason.OFF

        id = "".join(random.choices(string.ascii_lowercase + string.digits, k=12))

        def note(found: list[Wanted]) -> None:
            now = time.time()
            self.helpers[worker_id] = now
            self.jobs[id] = _Job(worker_id, found, now + MAX_TIME)

        found = self._find(
            cameras, MAX_RECORDINGS, note, Scope.URGENT if is_brief else Scope.ALL
        )

        if not found:
            # it asks again soon, so it's still there
            with self.lock:
                self.helpers[worker_id] = time.time()

            return Reason.DONE

        return pack(id, found)

    def let_go(self, worker_id: str) -> None:
        """Let others listen to what a device has got, because it has stopped doing that.

        Args:
            worker_id: The device
        """
        with self.lock:
            self._drop_jobs(worker_id)
            self.helpers.pop(worker_id, None)

    def find_rating(
        self, config: FrigateConfig, without: Collection[str] = ()
    ) -> float:
        """Tell how remarkable the recordings are that could be lent, see ear.py.

        Args:
            config: The whole config
            without: Those that don't come into question

        Returns:
            The highest rating of them, or 0 if there are none
        """
        cameras = get_cameras(config)

        if not cameras or get_sound_model() is None:
            return 0.0

        with self.lock:
            busy = self._get_busy().union(without)

        return worklist.find_rating(cameras.keys(), busy)

    def lend(
        self, config: FrigateConfig, count: int, without: Collection[str] = ()
    ) -> list[Wanted]:
        """Give away recordings that sound unusual, until they are taken back.

        Args:
            config: The whole config
            count: How many at most
            without: Those that don't come into question
        """
        cameras = get_cameras(config)

        if not cameras or get_sound_model() is None:
            return []

        return self._find(
            cameras,
            count,
            lambda found: self.lent.update(wanted.recording for wanted in found),
            Scope.UNUSUAL,
            without,
        )

    def take_back(self, recordings: Collection[str]) -> None:
        """Let others listen to those that were given away."""
        with self.lock:
            self.lent.difference_update(recordings)

    def _find(
        self,
        cameras: dict[str, CameraConfig],
        count: int,
        note: Callable[[list[Wanted]], None],
        scope: Scope,
        without: Collection[str] = (),
    ) -> list[Wanted]:
        """Choose recordings, and read their sound.

        Args:
            cameras: The settings of those that somebody wants to hear
            count: How many recordings to find at most
            note: Remembers who has got them, before anybody else can
            scope: Which ones come into question
            without: Except for these

        Returns:
            Those that can be read, in the order of their time
        """
        until = time.monotonic() + MAX_SEARCH
        found: list[Wanted] = []

        while not found and time.monotonic() < until:
            with self.lock:
                busy = self._get_busy().union(without)
                chosen = worklist.choose(cameras.keys(), count, busy, scope)
                ids = [str(recording.id) for recording in chosen]
                self.reserved.update(ids)

            if not chosen:
                break

            try:
                for recording in chosen:
                    camera = cameras[str(recording.camera)]

                    if (wanted := _read(recording, camera)) is not None:
                        found.append(wanted)

                found.sort(key=lambda wanted: wanted.start)
            finally:
                with self.lock:
                    if found:
                        note(found)

                    self.reserved.difference_update(ids)

        return found

    def _get_busy(self) -> set[str]:
        """Get the recordings that somebody already takes care of."""
        return {
            wanted.recording
            for _, job in self._active_jobs()
            for wanted in job.recordings
        }.union(self.reserved, self.lent)

    def take_in(
        self,
        config: FrigateConfig,
        worker_id: str,
        id: str,
        model: str,
        answers: Sequence[HeardBody | None],
    ) -> bool:
        """Keep what a device has heard.

        Args:
            config: The whole config
            worker_id: Who has listened
            id: The package that it was about
            model: What it has used for that
            answers: What can be heard in each recording, or None for those that
                couldn't be decoded

        Returns:
            Whether it was asked to do that
        """
        current = get_sound_model()

        with self.lock:
            job = dict(self._active_jobs()).get(id)

            if (
                job is None
                or job.worker != worker_id
                or current is None
                or current["id"] != model
                or len(answers) != len(job.recordings)
            ):
                return False

            del self.jobs[id]
            self.helpers[worker_id] = time.time()

        self.save(config, zip(job.recordings, answers, strict=True))
        return True

    def save(
        self, config: FrigateConfig, heard: Iterable[tuple[Wanted, HeardBody | None]]
    ) -> int:
        """Note what can be heard in some recordings.

        Args:
            config: The whole config
            heard: The recordings, and what somebody has heard in each of them, or None
                if it couldn't be decoded

        Returns:
            How many sounds were recognized
        """
        found: list[HeardSound] = []

        for wanted, answer in heard:
            sounds = [] if answer is None else _judge(wanted, answer)
            camera = config.cameras.get(wanted.camera)
            loudness = answer.loudness if answer and sounds else None
            worklist.finish(
                wanted.recording, loudness, camera is not None and camera.audio.enabled
            )

            if loudness is not None:
                found += [HeardSound(wanted.camera, one, loudness) for one in sounds]

        if found:
            self.keep(found)

        return len(found)

    def describe(self, config: FrigateConfig) -> dict[str, Any]:
        """Tell how far it has got.

        Args:
            config: The whole config

        Returns:
            Whether it's on, how many recordings still wait, and who listens to them
            at the moment
        """
        cameras = get_cameras(config)
        now = time.time()

        if now - self.counted_at > COUNT_AGE:
            self.waiting = worklist.count_waiting(cameras.keys())
            self.counted_at = now

        return {
            "enabled": bool(cameras),
            "available": get_sound_model() is not None,
            "waiting": self.waiting,
            "active": self.get_helpers(),
            "lent": len(self.lent),
        }

    def get_helpers(self) -> list[str]:
        """Get the devices that listen to recordings at the moment."""
        now = time.time()

        with self.lock:
            return sorted(
                {job.worker for _, job in self._active_jobs()}
                | {
                    helper
                    for helper, seen_at in self.helpers.items()
                    if now - seen_at < MAX_BREAK
                }
            )

    def _drop_jobs(self, worker_id: str) -> None:
        """Forget what a device has got, and also those that have left without a word."""
        now = time.time()
        self.jobs = {
            id: job for id, job in self._active_jobs() if job.worker != worker_id
        }
        self.helpers = {
            helper: seen_at
            for helper, seen_at in self.helpers.items()
            if now - seen_at < MAX_TIME
        }

    def _active_jobs(self) -> list[tuple[str, _Job]]:
        """Get the work of those who probably haven't left."""
        now = time.time()
        return [(id, job) for id, job in self.jobs.items() if job.until > now]


def get_cameras(config: FrigateConfig) -> dict[str, CameraConfig]:
    """Get the cameras with sounds that it takes a model to recognize."""
    return {
        name: camera
        for name, camera in config.cameras.items()
        if camera.sounds.enabled
        and any(KINDS[label].classes for label in camera.sounds.listen)
    }


def _read(recording: Recordings, camera: CameraConfig) -> Wanted | None:
    """Read the sound of a recording, which others may have deleted by now."""
    id = str(recording.id)

    try:
        sound = read_sound(str(recording.path))
    except (OSError, UnreadableMovie) as e:
        logger.debug("Nobody can listen to %s: %s", recording.path, e)
        worklist.finish(id, None, camera.audio.enabled)
        return None

    return Wanted(
        id,
        str(recording.camera),
        cast(float, recording.start_time),
        sound,
        {
            label: get_limit(label, sound.rate)
            for label in camera.sounds.listen
            if KINDS[label].classes
        },
    )


def _judge(wanted: Wanted, answer: HeardBody) -> list[NamedSound]:
    """Choose what's likely enough, in the order in which it can be heard."""
    length = wanted.sound.duration
    sounds = [
        NamedSound(
            label,
            get_score(likelihood, wanted.limits[label]),
            wanted.start + min(start, length),
            wanted.start + min(end, length),
        )
        for label, (likelihood, start, end) in answer.sounds.items()
        if label in wanted.limits and likelihood >= wanted.limits[label]
    ]
    return sorted(sounds, key=lambda sound: sound.start)
