"""Hands out recordings for a second look and takes in what was found in them."""

import logging
import random
import string
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from threading import Lock
from typing import Any

from frigate.browser_detection.models import get_browser_models
from frigate.comms.events_updater import EventEndPublisher
from frigate.config import CameraConfig, FrigateConfig
from frigate.habits.keeper import HabitKeeper
from frigate.review.late import NoPicture
from frigate.second_look import worklist
from frigate.second_look.findings import (
    Finding,
    judge,
    leave_out_filtered,
    lowest_score,
    threshold_for,
)
from frigate.second_look.objects import (
    Detection,
    FoundObject,
    KnownObject,
    Picture,
    Sighting,
    combine_looks,
    compare,
    find_new,
    find_same,
    follow,
    is_convincing,
    is_where,
)
from frigate.second_look.package import Package, pack_stretch
from frigate.second_look.save import (
    FOUND_BY,
    count_found,
    load_known,
    save_finding,
    save_longer,
)
from frigate.second_look.time_shift import TimeShifts

logger = logging.getLogger(__name__)

# Seconds after which a device that has said nothing has probably left. Slow ones that
# only have a little time to spare need some minutes
MAX_LOOK_TIME = 900.0
FORGET_AFTER = 24 * 60 * 60

# how good the models for browsers are
MODELS = {"gpu": worklist.GOOD_MODEL, "cpu": worklist.LIGHT_MODEL}

# A device whose results don't fit to what's known for certain isn't of any use. The
# older a comparison, the less it counts
MIN_COMPARED = 4
MIN_RECOGNIZED = 0.3
FORGETTING = 0.9
# in the beginning, there's nothing to compare with
TESTS_WITHOUT_COMPARISON = 3
MAX_TESTS = 10
# and it's no use either if it can't decode the pictures
MAX_FAILURES = 3

# Without so many recordings, it's rather the whole storage that's missing. Then it's
# time for a break, in seconds
MAX_MISSING = 500
MISSING_PAUSE = 600.0

# counting the recordings takes a while if there are many
PROGRESS_AGE = 30.0

# what was found in each look at each picture, None if it couldn't be decoded
Results = Sequence[Sequence[Sequence[Detection]] | None]


class Reason(StrEnum):
    """Why somebody gets no recordings."""

    OFF = "off"
    DONE = "done"
    # its results don't fit to what's known for certain
    UNFIT = "unfit"
    # it can't decode what's left
    CODEC = "codec"
    # what's left is only of interest to a better model
    GPU = "gpu"
    # the storage is missing
    MISSING = "missing"


@dataclass
class _Worker:
    """What's known about somebody who looks at recordings."""

    seen_at: float
    compared: float = 0
    recognized: float = 0
    tests: int = 0
    failures: int = 0
    # recordings that were of no use to find out whether it can be relied on
    tested: set[str] = field(default_factory=set)
    # recordings that it can't decode
    undecodable: set[str] = field(default_factory=set)

    @property
    def is_proven(self) -> bool:
        if self.compared == 0:
            return self.tests >= TESTS_WITHOUT_COMPARISON

        return self.recognized >= MIN_RECOGNIZED * self.compared

    @property
    def problem(self) -> Reason | None:
        """Why this one can't be of any help."""
        if self.failures >= MAX_FAILURES:
            return Reason.CODEC

        if not self.is_proven and (
            self.compared >= MIN_COMPARED or self.tests >= MAX_TESTS
        ):
            return Reason.UNFIT

        return None


@dataclass
class _Job:
    """Recordings that somebody is looking at."""

    worker: str
    model: int
    package: Package
    until: float


@dataclass
class _Summary:
    """How far the second look has got."""

    made_at: float
    days: int
    cameras: dict[str, worklist.Progress]
    total_found: int


class SecondLook:
    """Keeps track of who looks at which recordings."""

    def __init__(self, habits: HabitKeeper, time_shifts: TimeShifts) -> None:
        """Set up without any work.

        Args:
            habits: What's usual in front of the cameras
            time_shifts: How far the time of recordings is from that of detection
        """
        self.habits = habits
        self.time_shifts = time_shifts
        self.lock = Lock()
        self.notice_lock = Lock()
        self.jobs: dict[str, _Job] = {}
        self.workers: dict[str, _Worker] = {}
        # what is being prepared at the moment
        self.reserved: set[str] = set()
        # what somebody keeps for hours
        self.lent: set[str] = set()
        # when somebody has got recordings of each camera
        self.turns: dict[str, float] = {}
        # recordings without a file
        self.missing: set[str] = set()
        self.paused_until = 0.0
        self.publisher: EventEndPublisher | None = None
        self.summary: _Summary | None = None

    def connect(self) -> None:
        """Get ready to let others know what was found, which takes a moment."""
        with self.lock:
            self.publisher = self.publisher or EventEndPublisher()

    def hand_out(
        self, config: FrigateConfig, worker_id: str, kind: str, codecs: Collection[str]
    ) -> bytes | Reason:
        """Give somebody recordings to look at.

        Args:
            config: The whole config
            worker_id: Who wants to do it, for one package at a time
            kind: What it does it with, "gpu" or "cpu"
            codecs: The kinds of video that it can decode, "avc1" and "hvc1"

        Returns:
            A packed Package, or why there's nothing to do
        """
        if not config.second_look.enabled:
            return Reason.OFF

        now = time.time()

        self.connect()

        with self.lock:
            self._clean_up(now)
            worker = self.workers.setdefault(worker_id, _Worker(now))
            worker.seen_at = now

            for id in [id for id, job in self.jobs.items() if job.worker == worker_id]:
                # somebody who asks again has given up on it
                del self.jobs[id]

            if worker.problem:
                return worker.problem

        id = _make_id()

        def note(package: Package) -> None:
            until = time.time() + MAX_LOOK_TIME
            # some never answer, so this only keeps what it takes to understand an answer
            self.jobs[id] = _Job(
                worker_id, MODELS[kind], package.without_pictures(), until
            )

        package = self._prepare(
            config, worker, _cameras_for(config, kind), codecs, MODELS[kind], note
        )

        if isinstance(package, Reason):
            return package

        return package.pack(id, lowest_score(config.cameras[package.camera]))

    def lend(self, config: FrigateConfig, labels: Collection[str]) -> Package | None:
        """Give away recordings for hours, to somebody with the best model.

        Args:
            config: The whole config
            labels: What the model can recognize

        Returns:
            What to look at, or None if nothing's left
        """
        package = self._prepare(
            config,
            # nobody has to find out whether it can be relied on
            _Worker(time.time(), tests=TESTS_WITHOUT_COMPARISON),
            _cameras_with(config, labels),
            worklist.CODEC_NAMES,
            worklist.BEST_MODEL,
            lambda package: self.lent.update(package.recordings),
        )
        return None if isinstance(package, Reason) else package

    def take_back(self, recordings: Collection[str]) -> None:
        """Let others look at recordings that were given away.

        Args:
            recordings: Their ids
        """
        with self.lock:
            self.lent.difference_update(recordings)

    def _prepare(
        self,
        config: FrigateConfig,
        worker: _Worker,
        cameras: Collection[str],
        codecs: Collection[str],
        model: int,
        note: Callable[[Package], None],
    ) -> Package | Reason:
        """Choose recordings and read their pictures.

        Args:
            config: The whole config
            worker: Who wants to look at them
            cameras: The cameras that make sense for this one
            codecs: The kinds of video that it can decode
            model: How good its model is
            note: Remembers who has got them, before anybody else can

        Returns:
            What to look at, or why there's nothing to do
        """
        while True:
            if time.time() < self.paused_until:
                return Reason.MISSING

            with self.lock:
                stretch = self._choose(config, worker, cameras, codecs, model)

                if stretch is None:
                    return self._explain(config, worker, cameras, codecs)

                self.turns[stretch.camera] = time.time()
                ids = {recording.id for recording in stretch.recordings}
                self.reserved |= ids

            try:
                package = self._pack(stretch, codecs)

                if package is not None:
                    with self.lock:
                        note(package)

                    return package
            finally:
                with self.lock:
                    self.reserved -= ids

    def take_in(
        self, config: FrigateConfig, worker_id: str, id: str, results: Results
    ) -> int | None:
        """Save what somebody has found.

        Args:
            config: The whole config
            worker_id: Who has looked
            id: What it has looked at
            results: What it has found, in the order of the package

        Returns:
            The number of new objects, or None if it wasn't asked to look at that
        """
        with self.lock:
            job = self.jobs.get(id)

            if (
                job is None
                or job.worker != worker_id
                or len(results) != len(job.package.pictures)
            ):
                return None

            del self.jobs[id]
            worker = self.workers[worker_id]
            worker.seen_at = time.time()

        package = job.package
        camera_config = config.cameras.get(package.camera)

        if camera_config is None:
            return 0

        pictures = understand(package, results, camera_config)

        if not pictures:
            worker.failures += 1
            worker.undecodable.update(package.recordings)
            return 0

        compared, recognized = compare_with_known(package.camera, pictures)

        with self.lock:
            worker.failures = 0
            worker.tests += 1
            worker.compared = worker.compared * FORGETTING + compared
            worker.recognized = worker.recognized * FORGETTING + recognized

            if not worker.is_proven:
                worker.tested.update(package.recordings)
                logger.info(
                    "Not relying on a device that found %s of %s known objects",
                    recognized,
                    compared,
                )
                return 0

            worker.tested.clear()

        return self.save(config, package, pictures, job.model)

    def save(
        self,
        config: FrigateConfig,
        package: Package,
        pictures: list[Picture],
        model: int,
    ) -> int:
        """Save the objects that nobody knew before.

        Args:
            config: The whole config
            package: What was looked at
            pictures: What was found in it
            model: How good the model is that has found it

        Returns:
            The number of new objects
        """
        found = self._save_new(config, package, pictures)
        worklist.mark_done(package.recordings, model)

        if found:
            self.summary = None

        return found

    def describe(self, config: FrigateConfig) -> dict[str, Any]:
        """Tell how far the second look has got.

        Args:
            config: The whole config

        Returns:
            How much is done for each camera, how much was found and who looks at what
        """
        now = time.time()
        days = config.second_look.days
        summary = self.summary

        if (
            summary is None
            or summary.days != days
            or now - summary.made_at > PROGRESS_AGE
        ):
            summary = self.summary = _Summary(
                now,
                days,
                worklist.get_progress(days),
                count_found(now - days * worklist.DAY),
            )

        with self.lock:
            self._clean_up(now)
            active = [
                {
                    "page": job.worker,
                    "camera": job.package.camera,
                    "start_time": job.package.pictures[0].time,
                    "end_time": job.package.pictures[-1].time,
                }
                for job in self.jobs.values()
                if job.package.pictures
            ]

        return {
            "enabled": config.second_look.enabled,
            "days": days,
            "cameras": {
                camera: {"done": done, "total": total}
                for camera, (done, total) in summary.cameras.items()
                if camera in config.cameras
            },
            "active": active,
            "total_found": summary.total_found,
        }

    def _choose(
        self,
        config: FrigateConfig,
        worker: _Worker,
        cameras: Collection[str],
        codecs: Collection[str],
        model: int,
    ) -> worklist.Stretch | None:
        """Decide what somebody should look at next."""
        wanted = self._want(config, worker, cameras, codecs)
        test = None if worker.is_proven else worklist.choose_known_stretch(wanted)
        # there may be nothing yet that it could be compared with
        return test or worklist.choose_stretch(wanted, model)

    def _want(
        self,
        config: FrigateConfig,
        worker: _Worker,
        cameras: Collection[str],
        codecs: Collection[str],
    ) -> worklist.Wanted:
        """Describe what somebody could look at."""
        busy = self.reserved.union(
            self.lent,
            self.missing,
            worker.tested,
            worker.undecodable,
            *(job.package.recordings for job in self.jobs.values()),
        )
        return worklist.Wanted(
            sorted(cameras, key=lambda camera: self.turns.get(camera, 0)),
            config.second_look.days,
            codecs,
            busy,
        )

    def _explain(
        self,
        config: FrigateConfig,
        worker: _Worker,
        cameras: Collection[str],
        codecs: Collection[str],
    ) -> Reason:
        """Find out why there's nothing left for somebody."""
        if worker.undecodable:
            return Reason.CODEC

        for reason, other_cameras, other_codecs in (
            (Reason.CODEC, cameras, worklist.CODEC_NAMES.keys() - codecs),
            (Reason.GPU, _cameras_for(config, "gpu"), worklist.CODEC_NAMES),
        ):
            wanted = self._want(config, worker, other_cameras, other_codecs)

            # what was looked at by any model doesn't count
            if worklist.choose_stretch(wanted, worklist.LIGHT_MODEL):
                return reason

        return Reason.DONE

    def _pack(
        self, stretch: worklist.Stretch, codecs: Collection[str]
    ) -> Package | None:
        """Read recordings, and note what's wrong with them."""
        package, unusable = pack_stretch(stretch)

        if unusable.damaged:
            worklist.mark_done(unusable.damaged, worklist.GIVEN_UP)

        if unusable.missing:
            with self.lock:
                self.missing.update(unusable.missing)

                if len(self.missing) > MAX_MISSING:
                    logger.warning(
                        "Too many recordings are missing for a second look, is the "
                        "storage available?"
                    )
                    self.missing.clear()
                    self.paused_until = time.time() + MISSING_PAUSE

        if package is None:
            return None

        codec = package.video.codec.partition(".")[0]

        if codec not in codecs:
            # only recordings from before this was noted get here
            worklist.note_codec(package.recordings, codec)
            return None

        return package

    def _save_new(
        self, config: FrigateConfig, package: Package, pictures: list[Picture]
    ) -> int:
        camera_config = config.cameras[package.camera]
        # another device may have found something in the meantime
        known = load_known(package.camera, pictures[0].time, pictures[-1].time)
        aspect = package.video.width / package.video.height
        by_time = {picture.time: picture for picture in package.pictures}
        self.time_shifts.learn(package.camera, follow(pictures, aspect), known, aspect)

        def is_new(obj: FoundObject) -> bool:
            # models may see things in what never changes
            moving = sum(
                by_time[sighting.time].shows_motion_at(sighting.box)
                for sighting in obj.sightings
            )
            return moving * 2 >= len(obj.sightings) and is_convincing(
                obj,
                threshold_for(camera_config, obj.label),
                any(other.is_around(obj) for other in known),
                aspect,
            )

        objects = [obj for obj in find_new(pictures, known, aspect) if is_new(obj)]
        found = 0

        for obj, same in zip(objects, find_same(objects, known, aspect), strict=True):
            finding = judge(obj, camera_config)

            if finding is None:
                continue

            if same is not None:
                self._save_longer(finding, same, camera_config)
                continue

            try:
                id = save_finding(finding, camera_config, config.ffmpeg, self.habits)
            except NoPicture as e:
                logger.warning("Can't save a %s: %s", obj.label, e)
                continue

            found += 1
            self._announce(id, package.camera)

        return found

    def save_noticed(
        self,
        config: FrigateConfig,
        camera: str,
        obj: FoundObject,
        former_id: str | None = None,
    ) -> str:
        """Save an object that somebody has noticed while watching a recording.

        Args:
            config: The whole config
            camera: The name of the camera
            obj: What they want to have saved, wherever and whatever it is. If that's so
                already, it's only noted where it was before and after that
            former_id: The id of the known object that it is, if that's certain

        Returns:
            The object's id

        Raises:
            NoPicture: The recording can't be read anymore
            KeyError: The known object is gone
        """
        camera_config = config.cameras[camera]
        height, width = camera_config.frame_shape
        self.connect()

        def judge_wanted(sightings: list[Sighting]) -> Finding:
            finding = judge(
                FoundObject(obj.label, sightings), camera_config, is_wanted=True
            )
            assert finding is not None
            return finding

        # somebody may ask twice before the first answer
        with self.notice_lock:
            known = {o.id: o for o in load_known(camera, obj.start, obj.end)}

            if former_id is not None:
                former: KnownObject | None = known[former_id]
            else:
                former = next(
                    (
                        other
                        for other in known.values()
                        if other.found_by == FOUND_BY and is_where(obj, other)
                    ),
                    None,
                )

            if former is not None:
                more = [
                    sighting
                    for sighting in obj.sightings
                    if not former.start <= sighting.time <= former.end
                ]

                if more:
                    self._save_longer(judge_wanted(more), former, camera_config)

                return former.id

            finding = judge_wanted(obj.sightings)
            same = find_same([obj], list(known.values()), width / height)[0]

            if same is not None:
                self._save_longer(finding, same, camera_config)
                return same.id

            id = save_finding(finding, camera_config, config.ffmpeg, self.habits)

        self._announce(id, camera)
        return id

    def _save_longer(
        self, finding: Finding, known: KnownObject, camera_config: CameraConfig
    ) -> None:
        """Note that a known object was there for longer than it was seen before."""
        shift = self.time_shifts.get(str(camera_config.name))
        # what others have found in recordings has the time of the recordings
        is_live = known.found_by is None
        save_longer(
            finding,
            known.id,
            camera_config,
            shift.seconds if shift and is_live else 0.0,
        )

    def _announce(self, id: str, camera: str) -> None:
        """Let the search and the descriptions know of a new object."""
        with self.lock:
            if self.publisher is not None:
                self.publisher.publish((id, camera, True))  # type: ignore[arg-type]

    def _clean_up(self, now: float) -> None:
        """Forget those who have left."""
        self.jobs = {id: job for id, job in self.jobs.items() if job.until > now}
        busy = {job.worker for job in self.jobs.values()}
        self.workers = {
            id: worker
            for id, worker in self.workers.items()
            if id in busy or now - worker.seen_at < FORGET_AFTER
        }


def understand(
    package: Package, results: Results, camera_config: CameraConfig
) -> list[Picture]:
    """Combine what was found in all looks at each picture.

    Args:
        package: What was looked at
        results: What was found, in the order of the package
        camera_config: The settings of its camera

    Returns:
        What matters in each picture, without those that couldn't be decoded
    """
    return [
        Picture(
            picture.time,
            combine_looks(
                (look, leave_out_filtered(detections, camera_config))
                for look, detections in zip(picture.looks, found, strict=False)
            ),
        )
        for picture, found in zip(package.pictures, results, strict=True)
        if found is not None
    ]


def compare_with_known(camera: str, pictures: Sequence[Picture]) -> tuple[int, int]:
    """Find out how much of what live detection has found was found again.

    Args:
        camera: The camera's name
        pictures: What was found in each of them, in their order

    Returns:
        How many objects should have been found, and how many were
    """
    known = load_known(camera, pictures[0].time, pictures[-1].time)
    return compare(pictures, [other for other in known if other.found_by is None])


def _make_id() -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=12))


def _cameras_for(config: FrigateConfig, kind: str) -> list[str]:
    """Find the cameras for which a second look on a device makes sense."""
    models = get_browser_models()

    if models is None or models[kind] is None:
        return []

    return [
        name
        for name in _cameras_with(config, models[kind]["labels"].values())
        # with the same model, there's more to see from close up. With a worse one,
        # there isn't
        if kind == "gpu" or config.model_for_camera(name).elastic
    ]


def _cameras_with(config: FrigateConfig, labels: Collection[str]) -> list[str]:
    """Find the cameras that look for any of these labels."""
    return [
        name
        for name, camera in config.cameras.items()
        if camera.enabled_in_config and not set(labels).isdisjoint(camera.objects.track)
    ]
