"""A short queue between processes that needs nobody in between."""

import fcntl
import mmap
import os
import pickle
import queue
import select
import time
from multiprocessing.connection import Connection
from typing import Any


class SharedQueue:
    """Like multiprocessing.Queue, for a few small messages.

    The original has locks, which a killed process never gives back. The queue of a
    manager has none, but each message has to be taken to yet another process and
    fetched from there.

    This one leaves it all to the system: in a pipe for packets, each write is a
    message, and each page of the pipe has room for one.
    """

    def __init__(self, maxsize: int) -> None:
        """Set up the queue.

        Args:
            maxsize: How many messages can wait at a time, which has to be a power of 2
        """
        reader, writer = os.pipe2(os.O_DIRECT | os.O_NONBLOCK | os.O_CLOEXEC)
        # each process has both ends open, so the pipe never closes under anyone
        self._reader = Connection(reader, writable=False)
        self._writer = Connection(writer, readable=False)
        fcntl.fcntl(writer, fcntl.F_SETPIPE_SZ, maxsize * mmap.PAGESIZE)

    def put(self, item: Any, block: bool = True, timeout: float | None = None) -> None:
        message = pickle.dumps(item)

        if len(message) > select.PIPE_BUF:
            raise ValueError(f"{len(message)} bytes are too many for one packet")

        deadline = None if timeout is None else time.monotonic() + timeout

        while True:
            try:
                os.write(self._writer.fileno(), message)
                return
            except BlockingIOError:
                if not block or not _wait(self._writer, select.POLLOUT, deadline):
                    raise queue.Full from None

    def get(self, block: bool = True, timeout: float | None = None) -> Any:
        deadline = None if timeout is None else time.monotonic() + timeout

        while True:
            try:
                return pickle.loads(os.read(self._reader.fileno(), select.PIPE_BUF))
            except BlockingIOError:
                if not block or not _wait(self._reader, select.POLLIN, deadline):
                    raise queue.Empty from None

    def get_nowait(self) -> Any:
        return self.get(block=False)

    def empty(self) -> bool:
        return not _wait(self._reader, select.POLLIN, time.monotonic())


def _wait(end: Connection, event: int, deadline: float | None) -> bool:
    """Wait until something can be done with one end of the pipe."""
    poll = select.poll()
    poll.register(end.fileno(), event)

    if deadline is None:
        return bool(poll.poll())

    return bool(poll.poll(max(0.0, deadline - time.monotonic()) * 1000))
