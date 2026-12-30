"""Keeps those apart who move recordings and who delete them."""

import contextlib
import threading
from collections.abc import Callable, Iterator

# a disk that hangs isn't waited for
WAIT_AT_MOST = 60


class Gate:
    """Lets many delete recordings at the same time, but nobody while some move.

    Whoever deletes a recording first asks the database where it is. If it moved
    before its file is deleted, the file would stay on the second disk for good.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._deleting = 0
        self._is_moving = False

    @contextlib.contextmanager
    def deleting(self) -> Iterator[None]:
        with self._changed:
            self._deleting += 1
            self._changed.wait_for(lambda: not self._is_moving, WAIT_AT_MOST)

        try:
            yield
        finally:
            with self._changed:
                self._deleting -= 1
                self._changed.notify_all()

    @contextlib.contextmanager
    def moving(self, wait: Callable[[], None]) -> Iterator[None]:
        """Calls wait about once a second until nobody deletes or moves anything."""
        with self._changed:
            while self._deleting or self._is_moving:
                wait()
                self._changed.wait(1)

            self._is_moving = True

        try:
            yield
        finally:
            with self._changed:
                self._is_moving = False
                self._changed.notify_all()
