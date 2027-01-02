"""Lets others find out whether somebody has left or taken a package."""

import logging
import threading
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from enum import StrEnum
from typing import Any, NamedTuple, cast

from frigate.config import FrigateConfig
from frigate.models import Event
from frigate.parcels import worklist
from frigate.parcels.answers import PlaceBody
from frigate.parcels.package import Comparison, UnknownCodec, pack_visit
from frigate.parcels.save import Visit, find_changes, save_changes
from frigate.pictures.model import get_picture_model
from frigate.review.late import NoPicture
from frigate.second_look.time_shift import TimeShifts
from frigate.util.desk import Desk

logger = logging.getLogger(__name__)

# seconds after which a device that has said nothing has probably left
MAX_TIME = 180.0
# it takes a break of so many seconds at most between two visits
MAX_BREAK = 30.0
# seconds that somebody waits at most, while there are only visits without pictures
MAX_SEARCH = 2.0
# counting takes a while if there are many
COUNT_AGE = 20.0
# for so many seconds, a camera probably still sends the same kind of video
CODEC_AGE = 600.0

# what decoders call the kinds of video
ANY_CODEC = ("avc1", "hvc1")


class Reason(StrEnum):
    """Why somebody gets nothing to do."""

    OFF = "off"
    DONE = "done"
    # no pictures were found yet, but there are more visits to look at
    LATER = "later"


class _Job(NamedTuple):
    """A visit that somebody looks at."""

    camera: str
    visit: Visit


class PackageRecognizer:
    """Keeps track of who compares which pictures, and saves what comes out of it."""

    def __init__(
        self, time_shifts: TimeShifts, announce: Callable[[Sequence[str]], None]
    ) -> None:
        """Set up without any work.

        Args:
            time_shifts: How far the time of recordings is from that of detection
            announce: Called with the ids of what was found
        """
        self.time_shifts = time_shifts
        self.announce = announce
        # two people who were there together may have been looked at by two devices
        self.lock = threading.Lock()
        self.desk: Desk[_Job] = Desk(MAX_TIME, MAX_BREAK)
        # those that were given away for longer
        self.lent: dict[str, _Job] = {}
        # the kind of video that cameras send, and when that was found out
        self.codecs: dict[str, tuple[str, float]] = {}
        self.waiting = 0
        self.counted_at = 0.0

    # Handing out work

    def hand_out(
        self, config: FrigateConfig, worker_id: str, codecs: Collection[str]
    ) -> bytes | Reason:
        """Give somebody pictures from before and after a visit.

        Args:
            config: The whole config
            worker_id: Who wants to compare them, for one visit at a time
            codecs: The kinds of video that it can decode, "avc1" and "hvc1"

        Returns:
            A packed Comparison, or why there's nothing to do
        """
        # somebody who asks again has given up on the one before
        self.desk.give_up(worker_id)
        model = get_picture_model()

        if not get_cameras(config) or model is None:
            self.let_go(worker_id)
            return Reason.OFF

        with self._find(config, model["kind"], codecs) as found:
            if isinstance(found, Reason):
                # it asks again soon, so it's still there
                self.desk.note_helper(worker_id)
                return found

            job, pictures = found
            id = self.desk.give(worker_id, [job.visit.id], job)

        return pictures.pack(id)

    def let_go(self, worker_id: str) -> None:
        """Let others do what a device has got, because it has stopped doing that."""
        self.desk.let_go(worker_id)

    def lend(
        self, config: FrigateConfig, max_search: float | None = None
    ) -> tuple[str, Comparison] | None:
        """Give away a visit until it's taken back.

        Args:
            config: The whole config
            max_search: How many seconds it may take to find one

        Returns:
            The id of the tracked person and the pictures, or None if there's none
        """
        model = get_picture_model()

        if not get_cameras(config) or model is None:
            return None

        with self._find(config, model["kind"], ANY_CODEC, max_search) as found:
            if isinstance(found, Reason):
                return None

            job, pictures = found
            self.desk.lend([job.visit.id])
            self.lent[job.visit.id] = job
            return job.visit.id, pictures

    def take_back(self, visits: Collection[str]) -> None:
        """Let others look at those that were given away."""
        self.desk.take_back(visits)

        for id in visits:
            self.lent.pop(id, None)

    @contextmanager
    def _find(
        self,
        config: FrigateConfig,
        models: str,
        codecs: Collection[str],
        max_search: float | None = None,
    ) -> Iterator[tuple[_Job, Comparison] | Reason]:
        """Choose a visit, and read its pictures. Others don't get it meanwhile."""
        until = time.monotonic() + (max_search or MAX_SEARCH)

        while time.monotonic() < until:
            cameras = [
                name for name in get_cameras(config) if self._can_decode(name, codecs)
            ]

            with self.desk.choose(
                lambda busy: worklist.choose(cameras, models, busy)
            ) as chosen:
                if not chosen:
                    yield Reason.DONE
                    return

                [event] = chosen

                if pictures := self._read(config, event, codecs, models):
                    visit = Visit(
                        str(event.id),
                        max(pictures.before.times),
                        min(pictures.after.times),
                    )
                    yield _Job(str(event.camera), visit), pictures
                    return

        yield Reason.LATER

    def _can_decode(self, camera: str, codecs: Collection[str]) -> bool:
        codec, found_at = self.codecs.get(camera, ("", 0.0))
        return not codec or codec in codecs or time.monotonic() - found_at > CODEC_AGE

    def _read(
        self, config: FrigateConfig, event: Event, codecs: Collection[str], models: str
    ) -> Comparison | None:
        """Read the pictures of a visit, or note that there aren't enough."""
        id, name = str(event.id), str(event.camera)

        try:
            # what others have found in recordings has the time of the recordings
            is_late = (event.data or {}).get("found_by") is not None
            shift = None if is_late else self.time_shifts.get(name)
            gone = 0 if is_late else config.cameras[name].detect.time_until_gone
            pictures = pack_visit(
                event,
                _find_others(event),
                shift.seconds if shift else 0,
                codecs,
                gone,
            )

            if pictures is None:
                self._finish(id, models)
                return None
        except UnknownCodec as e:
            self.codecs[name] = (str(e).partition(".")[0], time.monotonic())
            return None
        except Exception:
            # otherwise, it would be the next one again, and no other ever is
            logger.exception("Leaving out visit %s until the next start", id)
            self.desk.leave_out(id)
            return None

        return pictures

    # Taking in what somebody has found

    def take_in(
        self,
        config: FrigateConfig,
        worker_id: str,
        id: str,
        models: str,
        places: Sequence[PlaceBody] | None,
    ) -> bool:
        """Save what a device has found.

        Args:
            config: The whole config
            worker_id: Who has found it
            id: The package that it was about
            models: What has looked at it
            places: The places that have changed, or None if nothing could be decoded

        Returns:
            Whether it was asked to do that
        """
        model = get_picture_model()

        if model is None or model["kind"] != models:
            return False

        job = self.desk.take(worker_id, id)

        if job is None:
            return False

        self._save(config, job, models, places)
        return True

    def save(
        self, config: FrigateConfig, id: str, places: Sequence[PlaceBody] | None
    ) -> None:
        """Save what somebody has found who has borrowed a visit.

        Args:
            config: The whole config
            id: The tracked person
            places: The places that have changed, or None if nothing could be decoded
        """
        model, job = get_picture_model(), self.lent.get(id)

        if model is not None and job is not None:
            self._save(config, job, model["kind"], places)

    def _save(
        self,
        config: FrigateConfig,
        job: _Job,
        models: str,
        places: Sequence[PlaceBody] | None,
    ) -> None:
        camera = config.cameras.get(job.camera)
        event: Event | None = Event.get_or_none(Event.id == job.visit.id)

        if camera is None or event is None:
            return

        if places is None:
            worklist.note_failure(event)
            self.counted_at = 0.0
            return

        # others could get it while this takes a picture out of the recordings
        self._finish(job.visit.id, models)
        found: list[str] = []

        try:
            with self.lock:
                found = save_changes(
                    job.visit, find_changes(places), camera, config.ffmpeg
                )
        except NoPicture as e:
            logger.warning("A package can't be saved: %s", e)

        if found:
            self.announce(found)

    def _finish(self, id: str, models: str) -> None:
        worklist.finish(id, models)
        self.counted_at = 0.0

    def describe(self, config: FrigateConfig) -> dict[str, Any]:
        """Tell how far it has got.

        Returns:
            Whether it's on at a camera, how many visits still wait, and who looks at them
            at the moment
        """
        model = get_picture_model()
        cameras = get_cameras(config)
        now = time.time()

        if now - self.counted_at > COUNT_AGE:
            self.waiting = (
                worklist.count_waiting(cameras, model["kind"])
                if model and cameras
                else 0
            )
            self.counted_at = now

        return {
            "enabled": bool(cameras),
            "available": model is not None,
            "waiting": self.waiting,
            "active": self.desk.get_helpers(),
            "lent": len(self.desk.lent),
        }

    def get_helpers(self) -> list[str]:
        """Get the devices that compare pictures at the moment."""
        return self.desk.get_helpers()


def get_cameras(config: FrigateConfig) -> list[str]:
    """Get the cameras at which packages are wanted."""
    return [name for name, camera in config.cameras.items() if camera.packages.enabled]


def _find_others(event: Event) -> list[Event]:
    """Find everybody else who was there at the same time."""
    others = Event.select().where(
        Event.camera == event.camera,
        Event.label == worklist.PERSON,
        Event.id != event.id,
        Event.start_time <= cast(float, event.end_time),
        Event.end_time.is_null() | (Event.end_time >= event.start_time),
    )
    return [other for other in others if (other.data or {}).get("box")]
