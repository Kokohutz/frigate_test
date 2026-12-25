"""An event for several processes that copes with processes that get killed."""

import multiprocessing as mp
import os
import select
from multiprocessing.synchronize import Event as MpEvent


class SharedEvent(MpEvent):
    """Like multiprocessing.Event, but a killed process can't block the others.

    The original knows how many are waiting for it, and set() doesn't return before
    all of them have woken up. That never happens for a process that was killed, for
    example because the server ran out of memory: Frigate could no longer be stopped.

    This one is set while there is something to read in a pipe, which the system
    tells everybody without having to know them.
    """

    def __init__(self) -> None:
        # each process has both ends open, so the pipe never closes under anyone
        self._reader, self._writer = mp.Pipe(duplex=False)
        os.set_blocking(self._reader.fileno(), False)

    def is_set(self) -> bool:
        return self.wait(0)

    def set(self) -> None:
        if not self.is_set():
            os.write(self._writer.fileno(), b"\0")

    def clear(self) -> None:
        try:
            while os.read(self._reader.fileno(), 64):
                pass
        except BlockingIOError:
            # nothing left to read
            pass

    def wait(self, timeout: float | None = None) -> bool:
        poll = select.poll()
        poll.register(self._reader.fileno(), select.POLLIN)
        return bool(poll.poll(None if timeout is None else max(timeout, 0) * 1000))
