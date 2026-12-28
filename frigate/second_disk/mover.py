"""Moves recordings from the first disk to the second one.

They get copied, then the database points to the copies, and a while later the
originals are deleted. If something interrupts this, the database knows which of
the two counts.
"""

import contextlib
import errno
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from multiprocessing.synchronize import Event as MpEvent
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psutil
from peewee import chunked

from frigate.config import FrigateConfig
from frigate.models import Recordings
from frigate.recording_place import recordings_folder
from frigate.util.media import remove_empty_directories

from .copier import MIB, Copier, Unreadable, is_full
from .folder import RECORDINGS, Space, read_marker, space_of
from .gate import Gate
from .recordings import (
    below,
    between,
    column,
    count_and_size,
    ends,
    hour_folder,
    known,
    point_to,
)

if TYPE_CHECKING:
    from frigate.storage import StorageMaintainer

logger = logging.getLogger(__name__)

# How many recordings are copied before the database points to them, unless that
# takes more than a few seconds. Whoever wants to delete some has to wait for it.
BATCH = 50
BATCH_SECONDS = 3

# Other programs want to use the disks as well (MiB/s)
RATE = 25

# somebody may be watching the original right now
KEEP_ORIGINAL = 600
# before that, the database could forget about the copy in a power cut
KEEP_AT_LEAST = 60

# When there's room for less than this many hours of recordings on the first disk,
# the oldest ones move early, until there's enough room again
SHORT = 3
ENOUGH = 6

# What always stays free on the second disk, if that's more than an hour of
# recordings (MiB)
RESERVE = 1024

RECOUNT_AFTER = 300
STUCK_AFTER = 60


class Stopped(Exception):
    """Frigate stops, so there's no time to go on."""


@dataclass
class Run:
    """The recordings that are moving right now, with sizes in MiB."""

    path: str
    # the id of the disk
    marker: str
    # what has to move altogether
    size: float
    # only once a day, so there has to be room for the whole day
    is_daily: bool
    # the first disk is getting full
    is_short: bool = False
    # so some moved before they were old enough
    is_early: bool = False
    # the second one is full, not just at its limit
    is_out_of_space: bool = False
    # both are full, so some recordings were deleted before their time
    has_deleted: bool = False
    moved: int = 0
    moved_size: float = 0
    space: Space | None = None
    # what is on the disks, which only matters if there's a limit
    first_size: float = 0
    second_size: float = 0
    counted_at: float | None = None


class Mover:
    """Moves recordings to the second disk, the oldest first."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        storage: "StorageMaintainer",
        stop_event: MpEvent,
    ) -> None:
        self._get_config = get_config
        self._storage = storage
        self._stop_event = stop_event
        self._copier = Copier(stop_event)
        self._thread: threading.Thread | None = None

        self.gate = Gate()
        self.run: Run | None = None
        # the id of the disk that takes no more, or only after something else was
        # deleted there
        self.full_disk: str | None = None
        # and that didn't help yet, so it mustn't go on like this
        self._has_made_room = False

        # recordings that have to stay on the first disk
        self._skipped: set[str] = set()
        # originals that are still there, with the time and their size
        self._originals: deque[tuple[float, str, float]] = deque()
        self._emptied: set[Path] = set()

    def start(
        self,
        path: str,
        marker: str,
        may_go_on: Callable[[Run], bool],
        on_end: Callable[[Run, bool, OSError | None], None],
    ) -> None:
        """Move what has to move now.

        Args:
            path: The second disk
            marker: Its id
            may_go_on: Asked before every few recordings
            on_end: Hears if nothing is left to do, and what's wrong with the disk
        """
        self._copier.alive = time.monotonic()
        self.run = Run(
            path,
            marker,
            size=self.due()[1],
            is_daily=self._get_config().second_disk.hour is not None,
        )
        self._thread = threading.Thread(
            target=self._work,
            args=(self.run, may_go_on, on_end),
            name="second_disk_mover",
            # a disk that hangs must not keep Frigate from stopping
            daemon=True,
        )
        self._thread.start()

    def is_busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def is_stuck(self) -> bool:
        """Whether the disk hangs."""
        return (
            self.run is not None and time.monotonic() - self._copier.alive > STUCK_AFTER
        )

    def finish(self) -> None:
        """Give the recording that is being copied a moment."""
        if self._thread:
            self._thread.join(timeout=5)

    # What has to move?

    def has_hours(self, hours: float) -> bool:
        """Whether the first disk has room for so many hours of recordings."""
        needed = hours * self._storage.expected_hourly_bandwidth()
        return space_of(recordings_folder()).free >= needed

    def is_short(self) -> bool:
        """Whether recordings have to move before they are old enough."""
        return self._excess() > 0

    def is_needed(self, path: str) -> bool:
        """Whether there's anything to do."""
        limit = self._get_config().second_disk.max_gb
        return (
            self.is_short()
            or bool(self._next(f"{recordings_folder()}/", self._until()))
            or (limit is not None and count_and_size(below(path))[1] > limit * 1024)
        )

    def due(self) -> tuple[int, float]:
        """How many recordings are old enough, but still on the first disk, and their size."""
        count, size = count_and_size(between(f"{recordings_folder()}/", self._until()))
        return max(0, count - len(self._skipped)), size

    def has_plenty(self) -> bool:
        """Whether the first disk is far from getting full."""
        hourly = self._storage.expected_hourly_bandwidth()
        hours = 2 * ENOUGH - SHORT

        if self._get_config().second_disk.hour is not None:
            hours += 24

        return self._excess() < -hours * hourly

    def size_of_originals(self) -> float:
        """How much of what has moved is still on the first disk, too, in MiB."""
        return sum(size for *_, size in list(self._originals))

    def _until(self) -> str:
        """Recordings with a smaller path are old enough.

        What isn't kept any longer is deleted first, so it doesn't move in vain.
        """
        config = self._get_config()
        return hour_folder(
            recordings_folder(),
            datetime.now(UTC)
            - timedelta(
                days=config.second_disk.after_days,
                minutes=config.record.expire_interval + 5,
            ),
        )

    def _excess(self, run: Run | None = None) -> float:
        """How much has to leave the first disk before it's old enough, in MiB."""
        hourly = self._storage.expected_hourly_bandwidth()
        today = 24 * hourly if run and run.is_daily else 0
        free = space_of(recordings_folder()).free + self.size_of_originals()
        excess = hourly * (ENOUGH if run else SHORT) + today - free

        if limit := self._get_config().second_disk.first_max_gb:
            size = (
                run.first_size if run else count_and_size(below(recordings_folder()))[1]
            )
            excess = max(excess, size + today - limit * 1024 * (0.95 if run else 1))

        return excess

    def _next(self, last: str, until: str) -> list[Any]:
        """The oldest recordings with a path between these two."""
        while rows := list(
            Recordings.select(Recordings.id, Recordings.path, Recordings.segment_size)
            .where(between(last, until))
            .order_by(Recordings.path)
            .limit(BATCH)
            .namedtuples()
        ):
            if batch := [row for row in rows if row.path not in self._skipped]:
                return batch

            last = rows[-1].path

        return []

    # Is there room for it?

    def _missing_room(self, run: Run, size: float) -> float:
        """How much has to go from the second disk before this fits, in MiB."""
        run.space = space_of(run.path)
        reserve = max(RESERVE, self._storage.expected_hourly_bandwidth())
        missing = size + reserve - run.space.free
        run.is_out_of_space = missing > 0

        if limit := self._get_config().second_disk.max_gb:
            missing = max(missing, size + run.second_size - limit * 1024)

        return missing

    def _delete_oldest(self, run: Run, size: float) -> bool:
        """Delete the oldest recordings of all. False if that wasn't possible."""
        freed = self._storage.delete_oldest(run.path, size)
        run.second_size -= freed
        self._copier.alive = time.monotonic()

        if freed and run.is_out_of_space:
            run.has_deleted = True

        return freed > 0

    def _mind_limits(self, run: Run) -> None:
        """Count what is on the disks. Others add and delete recordings as well."""
        settings = self._get_config().second_disk
        now = time.monotonic()

        if not (settings.first_max_gb or settings.max_gb) or (
            run.counted_at is not None and now - run.counted_at < RECOUNT_AFTER
        ):
            return

        run.first_size = count_and_size(below(recordings_folder()))[1]
        run.second_size = count_and_size(below(run.path))[1]
        run.counted_at = now

        if settings.max_gb and run.second_size > settings.max_gb * 1024:
            self._delete_oldest(run, run.second_size - settings.max_gb * 1024)

    # Moving

    def _work(
        self,
        run: Run,
        may_go_on: Callable[[Run], bool],
        on_end: Callable[[Run, bool, OSError | None], None],
    ) -> None:
        with contextlib.suppress(Exception):
            # recording comes first
            psutil.Process(threading.get_native_id()).ionice(psutil.IOPRIO_CLASS_IDLE)

        is_done, failure = False, None

        try:
            is_done = self._move_all(run, may_go_on)
        except Stopped:
            pass
        except OSError as error:
            failure = error
        except Exception:
            logger.exception("Unable to move recordings to the second disk")

        if run.moved:
            logger.info(
                f"Moved {run.moved} recordings ({run.moved_size / 1024:.1f} GB) to the second disk"
            )

        self.run = None
        on_end(run, is_done, failure)

    def _move_all(self, run: Run, may_go_on: Callable[[Run], bool]) -> bool:
        """Whether nothing is left to do for now."""
        last = f"{recordings_folder()}/"

        while not self._stop_event.is_set() and may_go_on(run):
            self._mind_limits(run)
            excess = self._excess(run)
            run.is_short = excess > 0
            until = self._until()
            batch = self._next(
                last, f"{recordings_folder()}0" if run.is_short else until
            )

            if not batch:
                return True

            size = sum(recording.segment_size for recording in batch)
            missing = self._missing_room(run, size)
            self.full_disk = run.marker if missing > 0 else None

            # what's old enough only moves as long as there's room for it
            needed = max(size, excess)
            run.size = run.moved_size + min(
                max(needed, run.size - run.moved_size), max(needed, size - missing)
            )

            # nothing is deleted as long as there's room on the first disk
            if missing > 0 and not (run.is_short and self._delete_oldest(run, missing)):
                return True

            run.is_early = run.is_early or batch[-1].path >= until

            hourly = self._storage.expected_hourly_bandwidth()
            rate = max(RATE, 4 * hourly / 3600)
            self._copier.rate = rate if self.has_hours(SHORT) else 4 * rate

            try:
                with self.gate.moving(self._wait):
                    last = self._move(run, batch)
            except OSError as error:
                if not is_full(error):
                    raise

                # there's a limit that couldn't be seen before, such as a quota
                self.full_disk = run.marker
                run.is_out_of_space = True

                if self._has_made_room or not (
                    run.is_short and self._delete_oldest(run, size)
                ):
                    return True

                self._has_made_room = True
            else:
                self._has_made_room = False

            self.tidy_up()

        return False

    def _wait(self) -> None:
        """It's others who take their time, not the disk."""
        self._copier.alive = time.monotonic()

        if self._stop_event.is_set():
            raise Stopped

    def _move(self, run: Run, batch: list[Any]) -> str:
        """Copy recordings, and point the database to the copies.

        Returns the path of the last one that it has dealt with.
        """
        there = os.path.join(run.path, RECORDINGS)
        targets = {
            recording.path: there + recording.path[len(recordings_folder()) :]
            for recording in batch
        }
        taken = known(list(targets.values()))
        copied: list[tuple[Any, float]] = []
        started = time.monotonic()
        last: str = batch[0].path

        try:
            for recording in batch:
                last = recording.path

                if targets[last] in taken:
                    # the clock was set back
                    self._skip(last, "there's already one of the same time")
                    continue

                try:
                    size = self._copier.copy(last, targets[last])
                except Unreadable as error:
                    self._skip(last, str(error))
                    continue

                if size is None:
                    self._skipped.add(last)
                    continue

                copied.append((recording, size / MIB))

                if (
                    self._stop_event.is_set()
                    or time.monotonic() - started > BATCH_SECONDS
                ):
                    break
        finally:
            if copied:
                self._point_to_copies(run, copied, there, targets)

        return last

    def _skip(self, path: str, reason: str) -> None:
        logger.warning(f"{path} stays on the first disk: {reason}")
        self._skipped.add(path)

    def _point_to_copies(
        self,
        run: Run,
        copied: list[tuple[Any, float]],
        there: str,
        targets: dict[str, str],
    ) -> None:
        if read_marker(there) != run.marker:
            # somebody has just unmounted the disk, so this went to the folder
            # where it was mounted
            for recording, _ in copied:
                _delete(targets[recording.path])

            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT))

        ids = [recording.id for recording, _ in copied]
        point_to(recordings_folder(), there, ids)

        now = time.monotonic()
        exist = column(Recordings.select(Recordings.id).where(Recordings.id << ids))

        for recording, size in copied:
            if recording.id not in exist:
                # somebody has deleted it without waiting
                _delete(targets[recording.path])
                continue

            self._originals.append((now, recording.path, size))
            run.moved += 1
            run.moved_size += size
            run.first_size -= recording.segment_size
            run.second_size += recording.segment_size

    # Tidying up

    def tidy_up(self) -> None:
        """Delete originals that nobody watches any more."""
        now = time.monotonic()

        if not self._originals or now - self._originals[0][0] < KEEP_AT_LEAST:
            return

        keep = KEEP_ORIGINAL if self.has_hours(SHORT) else KEEP_AT_LEAST
        old: list[str] = []

        while self._originals and now - self._originals[0][0] >= keep:
            old.append(self._originals.popleft()[1])

        for paths in chunked(old, 500):
            # if the clock was set back, there may be a new one of the same time
            used = known(paths)

            for path in paths:
                if path not in used:
                    _delete(path)
                    self._emptied.add(Path(path).parent)

        self._remove_folders()

    def finish_last_time(self, path: str, size_of: Callable[[str], int]) -> None:
        """Delete originals that were left when Frigate stopped.

        They are in the folders of the hours that have moved. If there's no good copy
        after all, for example after a power cut, the original counts again.

        Args:
            path: The second disk
            size_of: Tells the size of a file there
        """
        there = os.path.join(path, RECORDINGS)
        _, newest = ends(there)

        if not newest:
            return

        last = os.path.dirname(os.path.dirname(newest[0].path))[len(there) :]

        for folder in Path(recordings_folder()).glob("*/*/*"):
            # such as /2026-12-26/05/front_door
            place = str(folder)[len(recordings_folder()) :]

            if os.path.dirname(place) > last or not folder.is_dir():
                continue

            copies = {
                os.path.basename(copy): id
                for copy, id in Recordings.select(Recordings.path, Recordings.id)
                .where(below(there + place))
                .tuples()
                .iterator()
            }

            for original in folder.iterdir():
                if original.name not in copies or known([str(original)]):
                    continue

                with contextlib.suppress(OSError):
                    size = original.stat().st_size

                    try:
                        copied = size_of(f"{there}{place}/{original.name}")
                    except OSError:
                        copied = -1

                    if copied == size:
                        original.unlink()
                    elif copied < size:
                        logger.warning(f"{original} moves again, the copy is damaged")
                        point_to(there, recordings_folder(), [copies[original.name]])

            self._emptied.add(folder)

        self._remove_folders()

    def _remove_folders(self) -> None:
        """Remove empty folders, but none that a new recording may be about to go to."""
        now = datetime.now(UTC)
        days = {
            os.path.dirname(
                hour_folder(recordings_folder(), now - timedelta(hours=hours))
            )
            for hours in range(2)
        }

        for folder in list(self._emptied):
            if str(folder.parents[1]) in days:
                continue

            with contextlib.suppress(OSError):
                remove_empty_directories(Path(recordings_folder()), [folder])

            self._emptied.remove(folder)


def _delete(path: str) -> None:
    with contextlib.suppress(OSError):
        os.unlink(path)
