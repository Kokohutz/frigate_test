"""Lets others listen to recordings, and takes in what they have heard."""

import logging
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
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
from frigate.util.desk import Desk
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


Keep = Callable[[list[HeardSound]], None]


class SoundRecognizer:
    """Keeps track of who listens to what."""

    def __init__(self, keep: Keep) -> None:
        """Set up without any work.

        Args:
            keep: Called with everything that was recognized
        """
        self.keep = keep
        self.desk: Desk[list[Wanted]] = Desk(MAX_TIME, MAX_BREAK)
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
        # somebody who asks again has given up on the one before
        self.desk.give_up(worker_id)
        cameras = get_cameras(config)

        if not cameras or get_sound_model() is None:
            self.let_go(worker_id)
            return Reason.OFF

        scope = Scope.URGENT if is_brief else Scope.ALL

        with self._find(cameras, MAX_RECORDINGS, scope) as found:
            if not found:
                # it asks again soon, so it's still there
                self.desk.note_helper(worker_id)
                return Reason.DONE

            id = self.desk.give(worker_id, _get_ids(found), found)

        return pack(id, found)

    def let_go(self, worker_id: str) -> None:
        """Let others listen to what a device has got, because it has stopped doing that.

        Args:
            worker_id: The device
        """
        self.desk.let_go(worker_id)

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

        busy = self.desk.get_busy().union(without)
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

        with self._find(cameras, count, Scope.UNUSUAL, without) as found:
            self.desk.lend(_get_ids(found))
            return found

    def take_back(self, recordings: Collection[str]) -> None:
        """Let others listen to those that were given away."""
        self.desk.take_back(recordings)

    @contextmanager
    def _find(
        self,
        cameras: dict[str, CameraConfig],
        count: int,
        scope: Scope,
        without: Collection[str] = (),
    ) -> Iterator[list[Wanted]]:
        """Choose recordings, and read their sound. Others don't get them meanwhile.

        Args:
            cameras: The settings of those that somebody wants to hear
            count: How many recordings to find at most
            scope: Which ones come into question
            without: Except for these

        Yields:
            Those that can be read, in the order of their time
        """
        until = time.monotonic() + MAX_SEARCH

        while time.monotonic() < until:
            with self.desk.choose(
                lambda busy: worklist.choose(
                    cameras.keys(), count, busy.union(without), scope
                )
            ) as chosen:
                read = [
                    _read(recording, cameras[str(recording.camera)])
                    for recording in chosen
                ]
                found = [wanted for wanted in read if wanted is not None]

                if found or not chosen:
                    yield sorted(found, key=lambda wanted: wanted.start)
                    return

        yield []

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

        if current is None or current["id"] != model:
            return False

        recordings = self.desk.take(
            worker_id, id, lambda recordings: len(recordings) == len(answers)
        )

        if recordings is None:
            return False

        self.save(config, zip(recordings, answers, strict=True))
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
            "lent": len(self.desk.lent),
        }

    def get_helpers(self) -> list[str]:
        """Get the devices that listen to recordings at the moment."""
        return self.desk.get_helpers()


def _get_ids(recordings: Iterable[Wanted]) -> list[str]:
    return [wanted.recording for wanted in recordings]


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
