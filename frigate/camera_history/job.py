"""Moves the history of a camera to another one, in the background."""

import contextlib
import logging
import os
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from peewee import Expression, Field, Model, Value, chunked, fn

from frigate.const import CLIPS_DIR, SUB_CACHE_TAG, THUMB_DIR
from frigate.jobs.job import Job
from frigate.jobs.manager import get_current_job, job_is_running, set_current_job
from frigate.models import (
    Event,
    Export,
    KnownName,
    Previews,
    Recordings,
    ReviewSegment,
    Timeline,
)
from frigate.second_disk import moving_recordings, out_of_reach
from frigate.second_disk.recordings import column, hour_folder, outside
from frigate.types import JobStatusTypesEnum
from frigate.util.media import remove_empty_directories

from .files import renaming
from .periods import Periods, own_periods

logger = logging.getLogger(__name__)

JOB_TYPE = "camera_history"

# Whoever wants to delete recordings has to wait for this many
BATCH = 200
# The recordings of this many seconds are read at once
WINDOW = 24 * 3600

_starting = threading.Lock()


class _Cancelled(Exception):
    """Somebody has changed their mind, or Frigate stops."""


@dataclass
class HistoryJob(Job):
    job_type: str = JOB_TYPE
    source_camera: str = ""
    target_camera: str = ""
    # how much of it is done, from 0 to 1
    progress: float = 0
    # how many have moved
    moved: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(
            ("recordings", "previews", "reviews", "objects", "exports"), 0
        )
    )
    # how many files were missing or in the way
    skipped: int = 0


class HistoryMover(threading.Thread):
    def __init__(self, job: HistoryJob) -> None:
        super().__init__(name="camera_history", daemon=True)
        self.job = job
        self.stopping = threading.Event()
        self._last_break = time.monotonic()
        self._emptied: set[Path] = set()

    def run(self) -> None:
        job = self.job
        job.status = JobStatusTypesEnum.running
        job.start_time = time.time()

        try:
            self._move()
            job.progress = 1
            job.status = JobStatusTypesEnum.success
        except _Cancelled:
            job.status = JobStatusTypesEnum.cancelled
        except Exception as error:
            logger.exception(
                f"The history of {job.source_camera} hasn't moved completely"
            )
            job.status = JobStatusTypesEnum.failed
            job.error_message = str(error)

        job.end_time = time.time()

    def _move(self) -> None:
        source, target = self.job.source_camera, self.job.target_camera
        periods = own_periods(target, source)
        # what people look for comes last, so that its video is already there
        steps: list[tuple[Callable[[Periods], None], float]] = [
            (self._move_recordings, 0.9),
            (self._move_previews, 0.92),
            (self._move_reviews, 0.95),
            (self._move_objects, 1),
        ]

        for move, progress in steps:
            move(periods)
            self.job.progress = progress

        self.job.moved["exports"] += (
            Export.update({Export.camera: target})
            .where(Export.camera == source)
            .execute()
        )
        # it only decides who may see the pictures of people that have a name
        KnownName.update({KnownName.camera: target}).where(
            KnownName.camera == source
        ).execute()
        self._move_plates()
        self._remove_folders()

    def _go_on(self) -> None:
        """Let other programs have the disk as well. Half of the time is theirs."""
        if self.stopping.wait(min(time.monotonic() - self._last_break, 2)):
            raise _Cancelled

        self._last_break = time.monotonic()

    # Everything with a file whose path is in the database

    def _move_recordings(self, periods: Periods) -> None:
        source, target = self.job.source_camera, self.job.target_camera
        mine: Expression = Recordings.camera == source

        # they move once their disk is connected again and somebody asks for it
        if (reachable := outside(out_of_reach())) is not None:
            mine &= reachable

        first, last = (
            Recordings.select(
                fn.MIN(Recordings.start_time), fn.MAX(Recordings.start_time)
            )
            .where(mine)
            .scalar(as_tuple=True)
        )

        if first is None:
            return

        start = first

        while start <= last:
            rows = (
                Recordings.select(
                    Recordings.id,
                    Recordings.path,
                    Recordings.start_time,
                    Recordings.end_time,
                )
                .where(
                    mine,
                    Recordings.start_time >= start,
                    Recordings.start_time < start + WINDOW,
                )
                .order_by(Recordings.path)
                .tuples()
            )
            self._move_rows(
                Recordings,
                [
                    (id, path)
                    for id, path, *span in rows.iterator()
                    if not periods.overlaps(*span)
                ],
                lambda path: _recording_path(path, source, target),
                "recordings",
                {Recordings.moved_from: source},
            )
            start += WINDOW
            self.job.progress = 0.9 * min((start - first) / (last - first + 1), 1)

    def _move_previews(self, _: Periods) -> None:
        source, target = self.job.source_camera, self.job.target_camera
        # they are for a whole hour, and can also be there without recordings
        theirs = Periods(
            Previews.select(Previews.start_time, Previews.end_time)
            .where(Previews.camera == target)
            .order_by(Previews.start_time)
            .tuples()
            .iterator()
        )
        rows = (
            Previews.select(
                Previews.id, Previews.path, Previews.start_time, Previews.end_time
            )
            .where(Previews.camera == source)
            .order_by(Previews.path)
            .tuples()
        )
        self._move_rows(
            Previews,
            [
                (id, path)
                for id, path, *span in rows.iterator()
                if not theirs.overlaps(*span)
            ],
            lambda path: _in_folder_of(path, source, target),
            "previews",
        )

    def _move_reviews(self, periods: Periods) -> None:
        source, target = self.job.source_camera, self.job.target_camera
        rows = (
            ReviewSegment.select(
                ReviewSegment.id, ReviewSegment.thumb_path, ReviewSegment.start_time
            )
            .where(
                ReviewSegment.camera == source, ReviewSegment.end_time.is_null(False)
            )
            .tuples()
        )

        def new_path(path: str) -> str:
            folder, name = os.path.split(path)
            return f"{folder}/thumb-{target}-{name.removeprefix(f'thumb-{source}-')}"

        self._move_rows(
            ReviewSegment,
            [
                (id, path)
                for id, path, start in rows.iterator()
                if not periods.overlaps(start, start)
            ],
            new_path,
            "reviews",
        )

    def _move_rows(
        self,
        table: type[Model],
        rows: list[tuple[str, str]],
        new_path: Callable[[str], str],
        kind: str,
        changes: dict[Field, Any] | None = None,
    ) -> None:
        """Move files, and what the database says about them."""
        path_field = cast(
            Field, getattr(table, "thumb_path" if kind == "reviews" else "path")
        )
        id_field, camera_field = cast(Any, table).id, cast(Any, table).camera

        for batch in chunked(rows, BATCH):
            # what the paths begin with, before and after, with those it's about
            moved: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)

            with moving_recordings(self._check), renaming() as files:
                # the second disk may have taken some of them meanwhile
                still: dict[str, str] = dict(
                    table.select(id_field, path_field)
                    .where(
                        id_field << [id for id, _ in batch],
                        camera_field == self.job.source_camera,
                    )
                    .tuples()
                    .iterator()
                )
                new_paths = {path: new_path(path) for path in still.values()}
                taken = set(
                    column(
                        table.select(path_field).where(
                            path_field << list(new_paths.values())
                        )
                    )
                )

                for id, path in still.items():
                    new = new_paths[path]

                    if new in taken:
                        self.job.skipped += 1
                        continue

                    try:
                        if not files.add(path, new):
                            self.job.skipped += 1
                            continue
                    except FileNotFoundError:
                        # without its file, only a review is still of use
                        if kind != "reviews":
                            self.job.skipped += 1
                            continue

                    moved[_beginnings(path, new)][id] = path

                for (old, new), paths in moved.items():
                    self.job.moved[kind] += (
                        table.update(
                            {
                                camera_field: self.job.target_camera,
                                path_field: Value(new).concat(
                                    fn.SUBSTR(path_field, len(old) + 1)
                                ),
                                **(changes or {}),
                            }
                        )
                        .where(id_field << list(paths))
                        .execute()
                    )
                    files.done(paths.values())

                    if kind == "recordings":
                        self._emptied.update(Path(p).parent for p in paths.values())

            self._go_on()

    def _check(self) -> None:
        if self.stopping.is_set():
            raise _Cancelled

    # Everything else

    def _move_objects(self, periods: Periods) -> None:
        source, target = self.job.source_camera, self.job.target_camera
        rows = (
            Event.select(Event.id, Event.start_time)
            .where(Event.camera == source, Event.end_time.is_null(False))
            .tuples()
        )
        ids = [
            id for id, start in rows.iterator() if not periods.overlaps(start, start)
        ]

        for batch in chunked(ids, BATCH):
            with renaming() as files:
                renamed = []

                for id in batch:
                    names = {
                        f"{THUMB_DIR}/{source}/{id}.webp": f"{THUMB_DIR}/{target}/{id}.webp"
                    } | {
                        f"{CLIPS_DIR}/{source}-{id}{end}": f"{CLIPS_DIR}/{target}-{id}{end}"
                        for end in (".jpg", "-clean.webp", "-clean.png")
                    }

                    for old, new in names.items():
                        # hardly any object has all of them
                        with contextlib.suppress(FileNotFoundError):
                            files.add(old, new)
                            renamed.append(old)

                Timeline.update({Timeline.camera: target}).where(
                    Timeline.source_id << batch, Timeline.camera == source
                ).execute()
                self.job.moved["objects"] += (
                    Event.update({Event.camera: target})
                    .where(Event.id << batch)
                    .execute()
                )
                files.done(renamed)

            self._go_on()

    def _move_plates(self) -> None:
        """The pictures of license plates, which the database doesn't know."""
        source, target = (
            Path(CLIPS_DIR, "lpr", camera)
            for camera in (self.job.source_camera, self.job.target_camera)
        )

        if not source.is_dir():
            return

        target.mkdir(parents=True, exist_ok=True)

        for folder in source.iterdir():
            if not (target / folder.name).exists():
                folder.rename(target / folder.name)

    def _remove_folders(self) -> None:
        """Remove <date>/<hour>/<camera> where that is empty now."""
        now = datetime.now(UTC)
        # a new recording may be about to go there
        in_use = tuple(
            hour_folder("", now - timedelta(hours=hours)) for hours in range(2)
        )

        for folder in self._emptied:
            if not str(folder.parent).endswith(in_use):
                # the hour isn't empty, as the new camera has a folder there now
                remove_empty_directories(folder.parent, [folder])


def _recording_path(path: str, source: str, target: str) -> str:
    """<folder>/<date>/<hour>/<camera>/<minute>.<second>.mp4, where both streams have a
    folder of their own."""
    folder, name = os.path.split(path)
    hour, camera = os.path.split(folder)
    tag = SUB_CACHE_TAG if camera == f"{source}{SUB_CACHE_TAG}" else ""
    return f"{hour}/{target}{tag}/{name}"


def _in_folder_of(path: str, source: str, target: str) -> str:
    folder, name = os.path.split(path)
    return f"{os.path.dirname(folder)}/{target}/{name}"


def _beginnings(old: str, new: str) -> tuple[str, str]:
    """Take away what two paths have in common at their end."""
    common = len(os.path.commonprefix([old[::-1], new[::-1]]))
    return old[: len(old) - common], new[: len(new) - common]


_mover: HistoryMover | None = None


def start_job(source: str, target: str) -> HistoryJob | None:
    """Move the history of a camera. None if another one is still moving."""
    global _mover

    with _starting:
        if job_is_running(JOB_TYPE):
            return None

        job = HistoryJob(source_camera=source, target_camera=target)
        set_current_job(job)
        _mover = HistoryMover(job)
        _mover.start()
        return job


def current_job() -> HistoryJob | None:
    """The one that runs, or the last one."""
    return cast(HistoryJob | None, get_current_job(JOB_TYPE))


def cancel_job() -> bool:
    """Stop moving. What has moved stays with the new camera."""
    if not _mover or not job_is_running(JOB_TYPE):
        return False

    _mover.stopping.set()
    return True


def is_moving_history_of(camera: str) -> bool:
    """Whether it's from or to this camera."""
    job = current_job()
    return (
        job is not None
        and job_is_running(JOB_TYPE)
        and camera in (job.source_camera, job.target_camera)
    )
