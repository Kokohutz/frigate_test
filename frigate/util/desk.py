"""Hands out work to helpers, like viewing devices, so that nobody does anything twice."""

import random
import string
import threading
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar


class _Identified(Protocol):
    id: Any


Item = TypeVar("Item", bound=_Identified)
Work = TypeVar("Work")


@dataclass
class _Job(Generic[Work]):
    """What a helper does at the moment."""

    helper: str
    ids: frozenset[str]
    work: Work
    until: float


class Desk(Generic[Work]):
    """Keeps track of who does what.

    Helpers get one package after the other, and may leave without a word. Others borrow
    something for longer, and always give it back.
    """

    def __init__(self, max_time: float, max_break: float) -> None:
        """Set up without any work.

        Args:
            max_time: Seconds after which a helper that has said nothing has probably left
            max_break: How long it takes at most until a helper asks for the next package
        """
        self.max_time = max_time
        self.max_break = max_break
        self.lock = threading.Lock()
        self.jobs: dict[str, _Job[Work]] = {}
        # when each helper has got or done something
        self.helpers: dict[str, float] = {}
        # what somebody is getting ready at the moment
        self.reserved: set[str] = set()
        self.lent: set[str] = set()
        # with what something unexpected has gone wrong
        self.left_out: set[str] = set()

    @contextmanager
    def choose(self, find: Callable[[set[str]], list[Item]]) -> Iterator[list[Item]]:
        """Choose something to do. Others don't get it until the end of the block.

        Args:
            find: Chooses it. It gets the ids of what somebody takes care of already

        Yields:
            What it has found, which should be given to somebody now
        """
        with self.lock:
            found = find(self._get_busy())
            ids = {str(item.id) for item in found}
            self.reserved |= ids

        try:
            yield found
        finally:
            with self.lock:
                self.reserved -= ids

    def give(self, helper: str, ids: Collection[str], work: Work) -> str:
        """Note what a helper has got.

        Args:
            helper: Who does it
            ids: What it's about
            work: What has to be known about it once it's done

        Returns:
            What the package is called
        """
        id = "".join(random.choices(string.ascii_lowercase + string.digits, k=12))
        now = time.time()

        with self.lock:
            self.helpers[helper] = now
            self.jobs[id] = _Job(helper, frozenset(ids), work, now + self.max_time)

        return id

    def take(
        self, helper: str, id: str, fits: Callable[[Work], bool] = lambda _: True
    ) -> Work | None:
        """Take in what a helper has done.

        Args:
            helper: Who has done it
            id: What the package is called
            fits: Whether the answer is of use. Otherwise, the helper still has to do it

        Returns:
            What was noted about it, or None if nobody has asked for this answer
        """
        with self.lock:
            job = self._active_jobs().get(id)

            if job is None or job.helper != helper or not fits(job.work):
                return None

            del self.jobs[id]
            self.helpers[helper] = time.time()
            return job.work

    def note_helper(self, helper: str) -> None:
        """Note that somebody is there to help, even if there's nothing to do."""
        with self.lock:
            self.helpers[helper] = time.time()

    def give_up(self, helper: str) -> None:
        """Let others do what a helper has got. If it asks for more, it won't do that."""
        now = time.time()

        with self.lock:
            self.jobs = {
                id: job
                for id, job in self._active_jobs().items()
                if job.helper != helper
            }
            # some have left without a word
            self.helpers = {
                other: seen_at
                for other, seen_at in self.helpers.items()
                if now - seen_at < self.max_time
            }

    def let_go(self, helper: str) -> None:
        """Let others do what a helper has got, because it has stopped helping."""
        self.give_up(helper)

        with self.lock:
            self.helpers.pop(helper, None)

    def lend(self, ids: Collection[str]) -> None:
        """Note that somebody has borrowed something, until it's given back."""
        with self.lock:
            self.lent.update(ids)

    def take_back(self, ids: Collection[str]) -> None:
        """Let others do what somebody has borrowed."""
        with self.lock:
            self.lent.difference_update(ids)

    def leave_out(self, id: str) -> None:
        """Don't let anybody do this until the next start, as it only makes trouble."""
        with self.lock:
            self.left_out.add(id)

    def get_busy(self) -> set[str]:
        """Get the ids of everything that somebody takes care of already."""
        with self.lock:
            return self._get_busy()

    def get_helpers(self) -> list[str]:
        """Get those who help at the moment."""
        now = time.time()

        with self.lock:
            return sorted(
                {job.helper for job in self._active_jobs().values()}
                | {
                    helper
                    for helper, seen_at in self.helpers.items()
                    if now - seen_at < self.max_break
                }
            )

    def _get_busy(self) -> set[str]:
        busy = {id for job in self._active_jobs().values() for id in job.ids}
        return busy | self.reserved | self.lent | self.left_out

    def _active_jobs(self) -> dict[str, _Job[Work]]:
        """Get the work of those who probably haven't left."""
        now = time.time()
        return {id: job for id, job in self.jobs.items() if job.until > now}
