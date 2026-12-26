"""Knows whether the second disk is there, and lets older recordings move to it."""

import contextlib
import logging
import os
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from multiprocessing.synchronize import Event as MpEvent
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, ConfigDict

from frigate.config import FrigateConfig
from frigate.config.second_disk import SecondDiskConfig
from frigate.const import CONFIG_DIR, RECORD_DIR
from frigate.models import Recordings
from frigate.notices import raise_notice, resolve_notice

from .copier import is_full
from .folder import (
    RECORDINGS,
    Look,
    Problem,
    Space,
    find_disks,
    is_same_folder,
    look_at,
    space_of,
    write_marker,
)
from .mover import Mover, Run
from .recordings import below, column, count_and_size, ends, point_to, span

if TYPE_CHECKING:
    from frigate.storage import StorageMaintainer

logger = logging.getLogger(__name__)

T = TypeVar("T")

STATE_FILE = os.path.join(CONFIG_DIR, "second_disk.json")

# it's the right disk, even if it can't take anything
RIGHT_DISK = (None, Problem.read_only, Problem.not_allowed, Problem.failed)

CHECK_INTERVAL = 300
# the cameras' bit rates have to be known first
FIRST_CHECK = 10
# How long the numbers for the web app are good, and how long a disk that was away
# isn't asked again
FRESH = 30

# A disk may have to wake up first, but a network drive that is gone can keep a
# question waiting for hours
ANSWER_WITHIN = 30

# With less room than this many hours of recordings on the first disk, deleting
# some is faster than moving them
TOO_SHORT = 0.25


def last_time(hour: int, now: datetime) -> datetime:
    """When this hour began the last time."""
    today = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return today if today <= now else today - timedelta(days=1)


class NotAnswering(Exception):
    """The disk takes too long."""


class State(BaseModel):
    """What has to be known after a restart."""

    model_config = ConfigDict(frozen=True)

    # the folder that was used last
    path: str | None = None
    # where the disks were on which Frigate has left a marker, by its id
    disks: dict[str, str] = {}
    # when there was nothing left to move
    last_run: float = 0
    # what has moved the last time, with the size in MiB
    moved_at: float = 0
    moved: int = 0
    moved_size: float = 0
    # so the oldest recordings are deleted before their time
    are_both_full: bool = False


@dataclass(frozen=True)
class Stock:
    """What was on both disks at some time, with sizes in MiB."""

    counted_at: float
    folder: str | None
    first: dict[str, Any]
    second: dict[str, Any] | None
    due_count: int
    due_size: float
    # what was moving, and how much of that was already there
    run: Run | None
    moved: int
    moved_size: float


class SecondDisk(threading.Thread):
    """Where older recordings go."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        storage: "StorageMaintainer",
        stop_event: MpEvent,
    ) -> None:
        # a disk that hangs must not keep Frigate from stopping
        super().__init__(name="second_disk", daemon=True)
        self._get_config = get_config
        self._storage = storage
        self.stop_event = stop_event
        self._mover = Mover(get_config, storage, stop_event)

        # what the last look at the disk has shown
        self.problem: Problem | None = None
        self.detail: str | None = None
        self.space: Space | None = None
        self._marker: str | None = None
        self._is_reachable = False
        # the folder itself would do, even if it's not the disk from before
        self._is_usable = False
        self._seen: str | None = None
        self._seen_at = 0.0
        self._trouble_since: float | None = None
        # those that were raised, or may be left from before
        self._notices = {"second_disk_problem", "second_disk_full"}

        self._looking = threading.Lock()
        self._hanging: list[threading.Thread] = []
        # why the last recording couldn't be copied to which folder
        self._failure: tuple[str, str | None] | None = None

        self._state = self._load()
        self._state_lock = threading.Lock()
        self._woken = threading.Event()
        self._is_asked_to_move = False
        self._is_tidy = False

        self._stock: Stock | None = None

    # What others need to know

    @property
    def settings(self) -> SecondDiskConfig:
        return self._get_config().second_disk

    @property
    def folder(self) -> str | None:
        """Where the recordings on the second disk are, also if it isn't used any more."""
        return self.settings.path or self._state.path

    @property
    def recordings(self) -> str | None:
        return os.path.join(self.folder, RECORDINGS) if self.folder else None

    def is_in_use(self) -> bool:
        """Whether recordings are on it, or are supposed to be."""
        folder = self.folder
        return self.settings.enabled or bool(folder and ends(folder)[0])

    def deleting(self) -> contextlib.AbstractContextManager[None]:
        """Recordings stay where they are while somebody deletes some."""
        return self._mover.gate.deleting()

    def is_in_reach(self, may_wake: bool) -> bool:
        """Whether recordings on the second disk can be deleted now.

        Args:
            may_wake: Whether it can't wait until recordings move the next time, if
                that's only once a day
        """
        if not may_wake and self._is_asleep():
            return False

        # somebody may have unplugged it a second ago. If it was already away, asking
        # it again and again would take a while.
        if (
            self._is_reachable
            or self._seen != self.folder
            or time.time() - self._seen_at > FRESH
        ):
            self.look()

        return self._is_reachable and not self._mover.is_stuck()

    def is_making_room(self) -> bool:
        """Whether nothing has to be deleted on the first disk, because recordings move."""
        if (
            not self.settings.enabled
            or self.problem
            or not self._is_reachable
            or self._mover.is_stuck()
            or not self._mover.has_hours(TOO_SHORT)
        ):
            return False

        self.wake()
        return True

    def wake(self) -> None:
        """Look at the disk now, for example because the settings have changed."""
        self._woken.set()

    def move_now(self) -> None:
        """Move what's old enough without waiting for the hour in the settings."""
        self._is_asked_to_move = True
        self.wake()

    def finish(self) -> None:
        """Give the recording that is being copied a moment."""
        if self.is_alive():
            self.join(timeout=5)

        self._mover.finish()

    # The thread

    def run(self) -> None:
        if self._get_config().safe_mode:
            logger.info("Safe mode enabled, recordings stay where they are")
            return

        next_check = time.monotonic() + FIRST_CHECK

        while not self.stop_event.wait(1):
            try:
                if not self._mover.is_busy():
                    self._mover.tidy_up()

                if time.monotonic() >= next_check or self._woken.is_set():
                    self._woken.clear()
                    next_check = time.monotonic() + CHECK_INTERVAL
                    self.check()
            except Exception:
                logger.exception("Unable to check the second disk")

    def check(self) -> None:
        """Look at the disk, and start to move recordings if it's time."""
        folder = self.folder
        is_time = self._is_time()

        # don't wake up the disk just to see that it's there
        if folder and folder == self._seen and self._is_asleep() and not is_time:
            return

        self.look()

        if (
            not self._state.are_both_full
            or not self.settings.enabled
            or self._mover.has_plenty()
        ):
            self._set_both_full(False)

        # after a failure, only trying again shows whether it works
        if (
            not folder
            or not self._marker
            or self.problem not in (None, Problem.failed)
            or self._mover.is_busy()
        ):
            return

        if is_time or not self._is_tidy:
            if problem := self._prepare(folder):
                self._found(folder, problem)
                return

        if is_time:
            self._mover.start(folder, self._marker, self._may_go_on, self._on_end)
        else:
            self._is_asked_to_move = False

    def _prepare(self, folder: str) -> Look | None:
        """Make sure that nothing gets lost, or say what speaks against it."""
        try:
            if self._ask(lambda: is_same_folder(folder)):
                return Look(Problem.same_disk, space=self.space)

            if not self._is_tidy:
                with self._mover.gate.moving(lambda: None):
                    self._mover.finish_last_time(
                        folder, lambda file: self._ask(lambda: os.path.getsize(file))
                    )

                self._is_tidy = True
        except NotAnswering:
            return Look(Problem.not_answering)
        except OSError as error:
            # if there's no room at all, the oldest recordings have to go first
            if not is_full(error):
                return Look(Problem.failed, error.strerror, self.space)

        return None

    def _is_time(self) -> bool:
        """Whether recordings have to move now."""
        settings = self.settings

        if not settings.enabled or not settings.path:
            return False
        if settings.hour is None or self._is_asked_to_move:
            return self._mover.is_needed(settings.path)

        # this also makes up for a night when Frigate was off, or for a wrong clock
        now = datetime.now()
        planned = last_time(settings.hour, now).timestamp()
        is_done = planned <= self._state.last_run <= now.timestamp()
        return not is_done or self._mover.is_short()

    def _is_asleep(self) -> bool:
        """Whether the disk is left alone, because recordings only move once a day.

        After that, there's time to delete what isn't kept any longer.
        """
        if (
            not self.settings.enabled
            or self.settings.hour is None
            or self._mover.is_busy()
        ):
            return False

        awake = max(90, self._get_config().record.expire_interval + 30) * 60
        return time.time() - self._state.last_run > awake

    def _may_go_on(self, run: Run) -> bool:
        return (
            self.settings.enabled
            and self.settings.path == run.path
            and self.problem in (None, Problem.failed)
        )

    def _on_end(self, run: Run, is_done: bool, error: OSError | None) -> None:
        self._stock = None
        now = time.time()

        if error:
            self._failure = (run.path, error.strerror)
        elif is_done or run.moved:
            self._failure = None

        if run.has_deleted:
            self._set_both_full(True)
        elif is_done and (not run.is_out_of_space or self._mover.has_plenty()):
            self._set_both_full(False)

        if is_done:
            self._is_asked_to_move = False

            if run.is_daily:
                self._remember(last_run=now)

        if run.moved:
            self._remember(
                moved_at=now, moved=run.moved, moved_size=round(run.moved_size, 1)
            )

        if self.settings.path != run.path:
            self.wake()
        elif error or self.problem == Problem.failed:
            self.look()
        elif run.space and self.space:
            self.space = replace(run.space, kind=self.space.kind)

    # Is it there?

    def _ask(self, question: Callable[[], T]) -> T:
        """What the file system says, if it says something in time."""
        self._hanging = [thread for thread in self._hanging if thread.is_alive()]

        if len(self._hanging) > 2:
            raise NotAnswering

        answers: queue.SimpleQueue[Callable[[], T]] = queue.SimpleQueue()

        def ask() -> None:
            try:
                answer = question()
                answers.put(lambda: answer)
            except Exception as error:
                answers.put(_raise(error))

        thread = threading.Thread(target=ask, name="second_disk_look", daemon=True)
        thread.start()

        try:
            answer = answers.get(timeout=ANSWER_WITHIN)
        except queue.Empty:
            self._hanging.append(thread)
            raise NotAnswering from None

        return answer()

    def _inspect(self, path: str) -> Look:
        oldest, newest = ends(path, count=3)
        some = [recording.path for recording in oldest + newest]

        try:
            return self._ask(lambda: look_at(path, some))
        except NotAnswering:
            return Look(Problem.not_answering)

    def look(self) -> None:
        """Find out whether the disk is there, and if it's the right one."""
        with self._looking:
            path = self.folder

            if not path:
                is_unset = self.settings.enabled
                self._found(None, Look(Problem.unset if is_unset else None))
                return

            look = self._inspect(path)

            try:
                # the same folder can have two names, which only the marker shows
                if self._settle(path, look):
                    look = self._inspect(path)
            except NotAnswering:
                look = Look(Problem.not_answering)
            except OSError as error:
                look = replace(look, problem=Problem.failed, detail=error.strerror)

            self._is_usable = look.problem is None
            look = self._judge(path, look)

            if not look.problem and self._failure and self._failure[0] == path:
                look = replace(look, problem=Problem.failed, detail=self._failure[1])

            self._found(path, look)

    def _is_ours(self, look: Look) -> bool:
        return look.has_recordings or look.marker in self._state.disks

    def _judge(self, path: str, look: Look) -> Look:
        """Whether it's the disk that Frigate has used here before, or a new one."""
        is_known = look.space is not None or look.problem == Problem.not_found

        if self._is_ours(look) or not is_known:
            return look
        if look.marker and not look.problem:
            return replace(look, problem=Problem.foreign)
        if self._is_used(path):
            return replace(look, problem=Problem.missing)

        return look

    def _is_used(self, path: str) -> bool:
        return path in self._state.disks.values() or bool(ends(path)[0])

    def _settle(self, path: str, look: Look) -> bool:
        """Remember the disk. True if that has changed something on it."""
        state = self._state
        former = state.disks.get(look.marker or "")

        if look.marker and former:
            if former == path:
                if state.path != path:
                    self._remember(path=path)
            # what moves at the moment still goes to the former place
            elif not self._mover.is_busy():
                self._relocate(former, path)
                self._remember(path=path, disks=state.disks | {look.marker: path})

            return False

        if self._judge(path, look).problem:
            return False

        if look.marker:
            # it's only the file with the state that got lost
            self._remember(path=path, disks=state.disks | {look.marker: path})
            return False

        if not look.has_recordings and not self.settings.enabled:
            return False

        marker = self._ask(lambda: write_marker(path))
        # the hour in the settings is still to come
        self._remember(
            path=path, disks=state.disks | {marker: path}, last_run=time.time()
        )
        logger.info(f"Older recordings move to {path}")
        return True

    def _found(self, path: str | None, look: Look) -> None:
        problem = look.problem

        if problem and problem != self.problem:
            detail = f" ({look.detail})" if look.detail else ""
            logger.warning(f"Unable to use the second disk: {problem.value}{detail}")
        elif not problem and self.problem not in (None, Problem.unset):
            logger.info("The second disk works again")

        now = time.time()
        self.problem, self.detail = problem, look.detail
        # otherwise it's about a disk that takes the place of the right one
        self.space = look.space if problem in RIGHT_DISK else None
        self._marker = look.marker
        self._is_reachable = look.is_writable and self._is_ours(look)
        self._seen, self._seen_at = path, now

        if not problem or not self.is_in_use():
            self._trouble_since = None
            self._all_right("second_disk_problem")
            return

        self._trouble_since = self._trouble_since or now

        # a network drive may just have been restarted
        if now - self._trouble_since > CHECK_INTERVAL / 2:
            self._tell("second_disk_problem", problem=problem.value)

    def _set_both_full(self, are_full: bool) -> None:
        if are_full != self._state.are_both_full:
            self._remember(are_both_full=are_full)

        if are_full:
            self._tell("second_disk_full")
        else:
            self._all_right("second_disk_full")

    def _tell(self, kind: str, **params: Any) -> None:
        raise_notice(kind, params=params)
        self._notices.add(kind)

    def _all_right(self, kind: str) -> None:
        if kind in self._notices:
            resolve_notice(kind)
            self._notices.remove(kind)

    def _relocate(self, old: str, new: str) -> None:
        """The same disk is somewhere else now."""
        logger.info(f"The recordings in {old} are in {new} now")

        while ids := column(
            Recordings.select(Recordings.id).where(below(old)).limit(5000)
        ):
            point_to(old, new, ids)

    def examine(self, path: str) -> Look:
        """What speaks against a folder that may become the second disk."""
        return self._judge(path, self._inspect(path))

    def forget(self) -> bool:
        """Give up what was on the disk, because that's gone for good.

        If there's a new disk now, recordings move to that one. False if the former
        one is there after all.
        """
        with self._looking:
            path = self.folder

            if not path or self._inspect(path).has_recordings:
                return False

            self._storage.forget_recordings(path)
            disks = {id: at for id, at in self._state.disks.items() if at != path}
            self._remember(path=None, disks=disks)

        self._stock = None
        self.look()
        self.wake()
        return True

    def take_over(self) -> bool:
        """Use a disk with a marker of another Frigate, such as a former installation.

        False if there's no such disk.
        """
        with self._looking:
            path = self.settings.path
            look = self._inspect(path)

            if self._judge(path, look).problem != Problem.foreign or not look.marker:
                return False

            # those were on another disk
            self._storage.forget_recordings(path)
            self._remember(
                path=path,
                disks=self._state.disks | {look.marker: path},
                last_run=time.time(),
            )

        self._stock = None
        self.look()
        self.wake()
        return True

    # What to remember

    def _load(self) -> State:
        try:
            with open(STATE_FILE) as file:
                return State.model_validate_json(file.read())
        except FileNotFoundError:
            pass
        except Exception:
            # the marker and the database know the disk, too
            logger.exception(f"Unable to read {STATE_FILE}")

        return State()

    def _remember(self, **changes: Any) -> None:
        with self._state_lock:
            self._state = self._state.model_copy(update=changes)
            temporary = f"{STATE_FILE}.new"

            try:
                with open(
                    os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
                    "w",
                ) as file:
                    file.write(self._state.model_dump_json())

                os.replace(temporary, STATE_FILE)
            except OSError as error:
                logger.error(f"Unable to write {STATE_FILE}: {error.strerror}")

    # For the web app

    def status(self) -> dict[str, Any]:
        """Everything there is to say about both disks."""
        settings, state, run = self.settings, self._state, self._mover.run
        folder = self.folder
        space = run.space if run and run.space else self.space
        stock = self._get_stock(folder)
        first, second = stock.first, stock.second
        is_reachable = self._is_reachable and not self._mover.is_stuck()

        # what has moved since that was counted
        moved, moved_size = (run.moved, run.moved_size) if run else (0, 0.0)

        if run and run is stock.run:
            moved, moved_size = moved - stock.moved, moved_size - stock.moved_size

        # as long as the originals are there, they take up room, too
        moved_away = moved_size - self._mover.size_of_originals()

        return {
            "enabled": settings.enabled,
            "path": folder or "",
            # False for a moment after the path has changed
            "is_checked": self._seen == folder,
            "problem": Problem.not_answering
            if self._mover.is_stuck()
            else self.problem,
            "detail": self.detail,
            "is_usable": self._is_usable,
            # what was there can be given up if it's gone for good
            "is_lost": bool(folder)
            and not is_reachable
            and self._is_used(folder or ""),
            # another one may have taken its place
            "is_full": self._marker is not None
            and self._mover.full_disk == self._marker,
            "are_both_full": state.are_both_full or bool(run and run.has_deleted),
            "first": first
            | {
                "space": asdict(space_of(RECORD_DIR)),
                "count": max(0, first["count"] - moved),
                "size": round(max(0, first["size"] - moved_away), 1),
            },
            "second": second
            | {
                "space": asdict(space) if space else None,
                "count": second["count"] + moved,
                "size": round(second["size"] + moved_size, 1),
            }
            if second
            else None,
            "due": {
                "count": max(0, stock.due_count - moved),
                "size": round(max(0, stock.due_size - moved_size), 1),
            },
            "run": {
                "is_early": run.is_early,
                "size": round(run.size, 1),
                "moved": run.moved,
                "moved_size": round(run.moved_size, 1),
            }
            if run
            else None,
            "last": {
                "time": state.moved_at,
                "moved": state.moved,
                "moved_size": state.moved_size,
            }
            if state.moved_at
            else None,
            "next": (
                last_time(settings.hour, datetime.now()) + timedelta(days=1)
            ).timestamp()
            if settings.enabled and settings.hour is not None
            else None,
        }

    def _get_stock(self, folder: str | None) -> Stock:
        """What is on both disks. With many recordings, counting them takes a while."""
        stock, now = self._stock, time.time()

        if (
            stock is None
            or stock.folder != folder
            or not 0 <= now - stock.counted_at <= FRESH
        ):
            run = self._mover.run
            moved, moved_size = (run.moved, run.moved_size) if run else (0, 0.0)
            due_count, due_size = self._mover.due()
            self._stock = stock = Stock(
                counted_at=now,
                folder=folder,
                first=_describe(RECORD_DIR),
                second=_describe(folder) if folder else None,
                due_count=due_count,
                due_size=due_size,
                run=run,
                moved=moved,
                moved_size=moved_size,
            )

        return stock

    def find_disks(self) -> list[dict[str, Any]]:
        """Folders that could be the second disk."""
        database = self._get_config().database.path

        try:
            return self._ask(
                lambda: [
                    {"path": path, "space": asdict(space)}
                    for path, space in find_disks(database)
                ]
            )
        except (NotAnswering, OSError):
            return []


def _describe(folder: str) -> dict[str, Any]:
    """How many recordings are there, how much they take, and from when they are."""
    count, size = count_and_size(below(folder))
    oldest, newest = span(folder)
    return {"count": count, "size": size, "oldest": oldest, "newest": newest}


def _raise(error: Exception) -> Callable[[], Any]:
    def answer() -> Any:
        raise error

    return answer
